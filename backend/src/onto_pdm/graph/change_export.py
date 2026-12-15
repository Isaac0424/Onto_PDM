"""승인된 변경 지시를 Neo4j 발행용 데이터(`change_contract.ChangePublication`)로 내보낸다 — 저장소 쪽 절반.

- **읽기만 한다.** `PdmStore.export_publication` 과 `ChangeStore` 의 공개 메서드만 쓰고, 둘 다 고치지 않는다.
- 승인(approved · implemented)된 지시만 나간다. 승인 전이면 `ValueError` — 그래프에는 승인된 변경만 있다(neo4j/changes-schema.cypher).
- 품목 · 개정은 `pdm_revision_id` 같은 정수 id 로 가리킨다. (품목 번호, 개정 라벨) → id 는 base(`export_publication`) 의 품목 · 개정 행에서 찾는다.
  승인으로 발행된 새 개정은 변경 메모가 `<지시 코드>:` 로 시작한다(service `_issue_revisions`) — 그것으로 이 지시가 만든 개정을 가른다.
- 영향 발견은 승인된 분석(approved_run_id)의 것 + 그것이 대체하는 이전 실행의 같은 (kind, subject_type, subject_ref) 발견(SUPERSEDES)이다.
  처분은 이 발견들에 걸린 유효한 것만 나간다.
- 외부(ERP · MES) 사본은 발견이 AFFECTS 로 가리키는 것만 나간다. `source_system` · `as_of` 는 그대로 둔다(`fixture` 도 그대로).
- 체결부의 `source` · `confirmed` 는 모델에 없어 `manual` · `True` 로 둔다. 개정 수치의 `confirmed` 는 출처가 CAD 추정이 아닐 때 True, `approximate` 는 그 반대다.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any, cast

from onto_pdm.changes.models import (
    ApplicabilityScope,
    ChangeOrder,
    ChangeTarget,
    FasteningJoint,
    ImpactFinding,
    ImpactRun,
)
from onto_pdm.changes.store import ChangeStore
from onto_pdm.graph.change_contract import (
    ChangePublication,
    DispositionRow,
    FindingRow,
    JointRow,
    PurchaseOrderLineRow,
    RevisionAttrRow,
    ReviewRow,
    ScopeRow,
    StockLotRow,
    TargetRow,
    WorkOrderRow,
)
from onto_pdm.store.base import PdmStore


def _iso(v: datetime | date | None) -> str | None:
    return None if v is None else v.isoformat()


def _json(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, sort_keys=True, default=str)


class _Index:
    """base(`export_publication`) 의 품목 · 개정 · 줄을 이름으로 찾는 색인."""

    def __init__(self, base: Mapping[str, Any]) -> None:
        self.items: dict[int, dict[str, Any]] = {i["id"]: i for i in base["items"]}
        self.revs: dict[int, dict[str, Any]] = {r["id"]: r for r in base["revisions"]}
        self.item_id: dict[str, int] = {i["item_no"]: i["id"] for i in base["items"]}
        self.by_label: dict[tuple[int, str], int] = {(r["item_id"], r["rev"]): r["id"] for r in base["revisions"]}
        self.lines: list[dict[str, Any]] = list(base["lines"])
        parents: dict[int, set[int]] = defaultdict(set)        # 자식 품목 → 부모 품목
        for ln in self.lines:
            parents[ln["child_item_id"]].add(self.revs[ln["revision_id"]]["item_id"])
        self.parents = parents

    def item(self, item_no: str) -> int | None:
        return self.item_id.get(item_no)

    def rev(self, item_no: str, label: str | None) -> int | None:
        iid = self.item_id.get(item_no)
        return None if iid is None or label is None else self.by_label.get((iid, label))

    def revisions_of(self, item_id: int) -> list[dict[str, Any]]:
        return sorted((r for r in self.revs.values() if r["item_id"] == item_id), key=lambda r: r["rev_seq"])

    def latest_released(self, item_id: int) -> int | None:
        rel = [r for r in self.revisions_of(item_id) if r["status"] == "released"]
        return rel[-1]["id"] if rel else None


def _scope_row(key: str, sc: ApplicabilityScope) -> ScopeRow:
    return ScopeRow(
        scope_key=key, effective_from=_iso(sc.effective_from), effective_to=_iso(sc.effective_to), site=sc.site,
        lot_nos=list(sc.lot_nos) if sc.lot_nos is not None else None, serial_from=sc.serial_from, serial_to=sc.serial_to,
        applies=sc.applies, note=sc.note)


def _require_id(value: int | None, what: str) -> int:
    if value is None:
        raise ValueError(f"{what} 의 id 가 없습니다(저장소가 id 를 붙인 뒤에 내보낼 수 있어요)")
    return value


def export_change_publication(
    pdm: PdmStore, changes: ChangeStore, order_code: str, *, ontology_version: str | None = None,
) -> ChangePublication:
    """승인된 변경 지시 하나를 발행 데이터로 만든다. 승인 전 · 없는 지시 · 제품 코드 없는 지시는 `ValueError`."""
    order = changes.get_order(order_code)
    if order is None:
        raise ValueError(f"변경 지시 {order_code} 을(를) 찾을 수 없습니다")
    if order.status not in ("approved", "implemented") or order.approved_run_id is None:
        raise ValueError(f"승인된 지시만 발행할 수 있습니다: {order.code} 는 {order.status}")
    run = changes.get_run(order.code, order.approved_run_id)
    if run is None:
        raise ValueError(f"{order.code}: 승인 때 본 영향 분석(run {order.approved_run_id})이 없습니다")
    request = changes.get_request(order.request_code)
    if request is None:
        raise ValueError(f"{order.code}: 변경 요청 {order.request_code} 이(가) 없습니다")

    product_code = order.product_code or request.product_code
    if not product_code:
        raise ValueError(f"{order.code}: product_code 가 없어 승인 BOM 을 내보낼 수 없습니다")
    base = pdm.export_publication(product_code)
    ix = _Index(base)
    issued = {r["id"]: r for r in base["revisions"] if str(r.get("change_note") or "").startswith(f"{order.code}:")}
    issued_by_item: dict[int, dict[str, Any]] = {}
    for r in issued.values():
        if r["item_id"] not in issued_by_item or r["rev_seq"] > issued_by_item[r["item_id"]]["rev_seq"]:
            issued_by_item[r["item_id"]] = r

    def before_rev(item_no: str, label: str | None) -> int | None:
        """바뀌기 전 개정: 라벨이 있으면 그것, 없으면 이 지시가 만든 개정 바로 앞(없으면 최신 승인본)."""
        iid = ix.item(item_no)
        if iid is None:
            return None
        if label is not None:
            return ix.rev(item_no, label)
        new = issued_by_item.get(iid)
        older = [r for r in ix.revisions_of(iid) if new is None or r["rev_seq"] < new["rev_seq"]]
        return older[-1]["id"] if older else None

    def issued_rev(item_id: int | None) -> int | None:
        return None if item_id is None or item_id not in issued_by_item else issued_by_item[item_id]["id"]

    def parent_of(child_item_id: int, label: str | None) -> int | None:
        """child 를 줄로 가진 조립품 개정(라벨이 있으면 그 라벨). 여럿이면 id 가 작은 것."""
        hits = [ln["revision_id"] for ln in ix.lines if ln["child_item_id"] == child_item_id
                and (label is None or ix.revs[ln["revision_id"]]["rev"] == label)]
        return min(hits) if hits else None

    def cascade_of(result_item_id: int | None) -> int | None:
        """결과 개정의 품목에서 위로 올라가며(가까운 조상부터) 이 지시가 새 개정을 만든 조립품."""
        if result_item_id is None:
            return None
        seen, level = {result_item_id}, {result_item_id}
        while level:
            nxt: set[int] = set()
            for iid in level:
                nxt |= ix.parents.get(iid, set()) - seen
            seen |= nxt
            hit = sorted(i for i in nxt if i in issued_by_item)
            if hit:
                return issued_by_item[hit[0]]["id"]
            level = nxt
        return None

    targets = sorted(changes.list_targets(order.code), key=lambda t: _require_id(t.id, "변경 대상"))
    target_rows = [_target_row(order, t, ix, before_rev, issued_rev, parent_of, cascade_of) for t in targets]
    target_key_of = {t.id: f"{order.code}#{t.id}" for t in targets}

    joints_all = _joints(changes, ix)
    findings, ext_wanted = _findings(order, run, changes, ix, targets, target_key_of, issued_by_item, joints_all)
    external = _external(changes, ix, ext_wanted)
    # 외부 사본이 실제로 나가지 않는 것(품목 · BOM 개정을 못 찾음)은 AFFECTS 를 걸지 않는다
    have_wo = {r["wo_no"] for r in external["work_orders"]}
    have_po = {r["po_line_key"] for r in external["purchase_order_lines"]}
    have_lot = {r["lot_key"] for r in external["stock_lots"]}
    for f in findings:
        if (f["affects_kind"] == "work_order" and f["affects_ref"] not in have_wo) or \
           (f["affects_kind"] == "po" and f["affects_ref"] not in have_po) or \
           (f["affects_kind"] == "stock" and f["affects_ref"] not in have_lot):
            f["affects_kind"], f["affects_ref"] = "none", None

    finding_keys = {f["finding_key"] for f in findings}
    finding_key_by_id = {f["finding_id"]: f["finding_key"] for f in findings}
    return {
        "base": base,
        "request": {
            "code": request.code, "title": request.title, "reason": request.reason, "origin": request.origin,
            "status": request.status, "requested_by": request.requested_by, "requested_at": request.requested_at.isoformat(),
            "product_code": request.product_code},
        "order": {
            "code": order.code, "status": order.status, "product_code": product_code,
            "approved_by": order.approved_by or "", "approved_at": order.approved_at.isoformat() if order.approved_at else "",
            "approved_run_id": order.approved_run_id, "ontology_version": ontology_version or run.ontology_version},
        "targets": target_rows,
        "findings": findings,
        "dispositions": _dispositions(order, changes, targets, finding_keys, finding_key_by_id, findings),
        "reviews": [
            ReviewRow(review_key=f"{order.code}#{_require_id(r.id, '검토')}", function=r.function, verdict=r.verdict, reviewer=r.reviewer,
                      comment=r.comment, run_id=r.run_id, reviewed_at=r.reviewed_at.isoformat())
            for r in sorted(changes.list_reviews(order.code), key=lambda r: r.id or 0)],
        "revision_attrs": _revision_attrs(changes, ix),
        "joints": joints_all[0],
        "external": external,
    }


# ---------------------------------------------------------------- 변경 대상 · 범위


def _target_row(order: ChangeOrder, t: ChangeTarget, ix: _Index, before_rev: Any, issued_rev: Any, parent_of: Any, cascade_of: Any) -> TargetRow:
    tid = _require_id(t.id, "변경 대상")
    key = f"{order.code}#{tid}"
    item_id = ix.item(t.item_no)
    if item_id is None:
        raise ValueError(f"{key}: 품목 {t.item_no} 이(가) 승인 BOM 에 없습니다")
    in_parent: int | None = None
    result: int | None
    if t.change_kind in ("revise", "attribute_edit"):
        changes_rev = before_rev(t.item_no, t.from_revision)
        result = issued_rev(item_id)
        result_item: int | None = item_id
    elif t.change_kind == "bom_edit" and any(r["item_id"] == item_id for r in ix.revs.values()) and any(
            ix.revs[ln["revision_id"]]["item_id"] == item_id for ln in ix.lines):
        # service 의 bom_edit: item_no 가 줄을 고치는 조립품이다 → 바뀌는 개정 = 줄이 들어 있는 개정
        changes_rev = in_parent = before_rev(t.item_no, t.parent_revision or t.from_revision)
        result = issued_rev(item_id)
        result_item = item_id
    else:                                                          # replace · (자식 품목 기준) bom_edit: 줄이 들어 있는 조립품이 새 개정을 가진다
        changes_rev = before_rev(t.item_no, t.from_revision)
        in_parent = parent_of(item_id, t.parent_revision)
        result_item = ix.revs[in_parent]["item_id"] if in_parent is not None else None
        result = issued_rev(result_item)
    replaces: int | None = None
    if t.change_kind == "replace":
        replaces = ix.item(t.replacement_item_no or "")
        if replaces is None:
            raise ValueError(f"{key}: 교체할 품목 {t.replacement_item_no} 이(가) 승인 BOM 에 없습니다")
    n_scopes = len(t.scopes)
    scopes = [_scope_row(key if n_scopes == 1 else f"{key}#{sc.id if sc.id is not None else i}", sc) for i, sc in enumerate(t.scopes, 1)]
    return TargetRow(
        target_key=key, target_id=tid, change_kind=t.change_kind, item_no=t.item_no, from_revision=t.from_revision,
        to_revision=t.to_revision, parent_revision=t.parent_revision, replacement_item_no=t.replacement_item_no,
        before_json=_json(t.before), after_json=_json(t.after), note=t.note, changes_revision_id=changes_rev,
        in_parent_revision_id=in_parent, replaces_item_id=replaces, result_revision_id=result,
        cascade_revision_id=cascade_of(result_item) if result is not None else None, scopes=scopes)


# ---------------------------------------------------------------- 체결부 · 개정 수치


def _joints(changes: ChangeStore, ix: _Index) -> tuple[list[JointRow], dict[tuple[str, str], list[tuple[FasteningJoint, int]]]]:
    """모든 체결부 행 + (조립품 품번, 체결부 이름) → [(체결부, 조립품 개정 id)] (영향 발견의 AFFECTS 를 찾는 데 쓴다)."""
    rows: list[JointRow] = []
    by_name: dict[tuple[str, str], list[tuple[FasteningJoint, int]]] = defaultdict(list)
    for item_no in sorted(ix.item_id):
        for j in changes.list_joints(item_no):
            rev_id = ix.rev(j.assembly_item_no, j.assembly_revision)
            if rev_id is None:
                continue                                           # 승인 BOM 에 없는 개정(작업중 개정의 체결부)은 나가지 않는다
            ids = {n: ix.item(n) for n in (j.bolt_item_no, j.nut_item_no, j.washer_item_no, *(c.item_no for c in j.clamped)) if n}
            missing = sorted(n for n, i in ids.items() if i is None)
            if missing:
                raise ValueError(f"체결부 {j.assembly_item_no}@{j.assembly_revision} {j.name}: 승인 BOM 에 없는 품목 {', '.join(missing)}")
            rows.append(JointRow(
                joint_key=f"{rev_id}|{j.name}", assembly_revision_id=rev_id, name=j.name, bolt_count=j.bolt_count,
                washers_per_bolt=j.washers_per_bolt, source="manual", confirmed=True, bolt_item_id=cast(int, ids[j.bolt_item_no]),
                nut_item_id=cast(int, ids[j.nut_item_no]), washer_item_id=ids[j.washer_item_no] if j.washer_item_no else None,
                clamped=[{"item_id": ids[c.item_no], "stack_order": n} for n, c in enumerate(j.clamped, 1)]))
            by_name[(j.assembly_item_no, j.name)].append((j, rev_id))
    return rows, by_name


def _revision_attrs(changes: ChangeStore, ix: _Index) -> list[RevisionAttrRow]:
    rows: list[RevisionAttrRow] = []
    for item_no in sorted(ix.item_id):
        for sp in changes.list_revision_specs(item_no):
            rev_id = ix.rev(item_no, sp.revision)
            if rev_id is None:
                continue
            rows.append(RevisionAttrRow(
                attr_key=f"{rev_id}|{sp.key}", revision_id=rev_id, key=sp.key, value=sp.value, unit=sp.unit, source=sp.source,
                confirmed=not sp.inferred, approximate=sp.inferred))
    return rows


# ---------------------------------------------------------------- 영향 발견 · 처분


def _findings(
    order: ChangeOrder, run: ImpactRun, changes: ChangeStore, ix: _Index, targets: Sequence[ChangeTarget],
    target_key_of: Mapping[int | None, str], issued_by_item: Mapping[int, dict[str, Any]],
    joints_all: tuple[list[JointRow], dict[tuple[str, str], list[tuple[FasteningJoint, int]]]],
) -> tuple[list[FindingRow], dict[str, set[str]]]:
    runs = {r.id: r for r in changes.list_runs(order.code)}
    approved = run
    earlier = sorted((r for r in runs.values() if r.id is not None and r.id < _require_id(approved.id, "분석 실행")), key=lambda r: r.id or 0)
    approved_keys = {(f.kind, f.subject_type, f.subject_ref): f for f in approved.findings}

    # 같은 (kind, subject_type, subject_ref) 의 이전 실행 발견 중 가장 가까운 것이 대체당한다
    superseded: dict[tuple[str, str, str], ImpactFinding] = {}
    for r in earlier:
        for f in r.findings:
            k = (f.kind, f.subject_type, f.subject_ref)
            if k in approved_keys:
                superseded[k] = f
    wanted = [*approved.findings, *superseded.values()]

    def fkey(f: ImpactFinding) -> str:
        return f"{order.code}#{_require_id(f.run_id, '분석 실행')}#{_require_id(f.id, '영향 발견')}"

    ext: dict[str, set[str]] = {"work_order": set(), "po": set(), "stock": set()}
    rows: list[FindingRow] = []
    for f in sorted(wanted, key=lambda x: (x.run_id or 0, x.id or 0)):
        in_approved = f.run_id == approved.id
        kind, ref, rev_id = _affects(f, ix, issued_by_item, joints_all[1], after=in_approved)
        if kind in ext:
            ext[kind].add(cast(str, ref))
        old = None if not in_approved else superseded.get((f.kind, f.subject_type, f.subject_ref))
        rows.append(FindingRow(
            finding_key=fkey(f), finding_id=_require_id(f.id, "영향 발견"), run_id=_require_id(f.run_id, "분석 실행"), kind=f.kind,
            subject_type=f.subject_type, subject_ref=f.subject_ref, severity=f.severity, verdict=f.verdict, reason_code=f.reason_code,
            summary=f.message, basis_ontology_version=f.basis.ontology_version, basis_rule_id=f.basis.rule_id,
            basis_as_of=f.basis.as_of.isoformat(), computed_at=runs[f.run_id].computed_at.isoformat(), temporary=f.temporary,
            approximate=f.approximate, inputs_json=_json(f.inputs), required=f.required, actual=f.actual, gap=f.gap,
            scope_class=f.scope_class, suggested_disposition=f.suggested_disposition, affects_kind=kind, affects_ref=ref,
            affects_revision_id=rev_id, caused_by_target_key=_caused_by(f, targets, target_key_of, changes),
            supersedes_key=fkey(old) if old is not None else None))
    return rows, ext


def _affects(
    f: ImpactFinding, ix: _Index, issued_by_item: Mapping[int, dict[str, Any]],
    joints: Mapping[tuple[str, str], list[tuple[FasteningJoint, int]]], *, after: bool,
) -> tuple[Any, str | None, int | None]:
    """발견이 가리키는 것. 값 규칙은 neo4j/changes-sample.cypher 와 같다."""
    if f.kind == "bom_usage":
        item_no, _, label = f.subject_ref.rpartition("@")
        rev_id = ix.rev(item_no, None if label == "-" else label)
        return ("revision", None, rev_id) if rev_id is not None else ("none", None, None)
    if f.kind == "work_order":
        return "work_order", f.subject_ref, None
    if f.kind == "purchase_order_line":
        return "po", f.subject_ref, None
    if f.kind == "stock_lot":
        item_no = f.inputs.get("item_no")
        return ("stock", f"{f.subject_ref}|{item_no}", None) if item_no else ("none", None, None)
    if f.subject_type == "joint":
        asm_no, _, rest = f.subject_ref.partition("#")
        name = rest.rsplit(":", 1)[0]
        cands = sorted(joints.get((asm_no, name), []), key=lambda c: ix.revs[c[1]]["rev_seq"])
        if not cands:
            return "none", None, None
        new_ids = {r["id"] for r in issued_by_item.values()}
        pick = next((c for c in cands if c[1] in new_ids), None) if after else None
        if pick is None:                                            # 승인 전 상태를 본 이력 발견(또는 새 개정이 없을 때): 새 개정 앞의 것
            older = [c for c in cands if c[1] not in new_ids]
            pick = (older or cands)[-1]
        return "joint", f"{pick[1]}|{name}", None
    return "none", None, None


def _caused_by(f: ImpactFinding, targets: Sequence[ChangeTarget], target_key_of: Mapping[int | None, str], changes: ChangeStore) -> str | None:
    """어느 변경 대상 때문에 생긴 영향인가. 짝 · 그립 · 대체 · 발주 · 재고만 이어 준다(나머지는 지시 전체의 영향이다)."""
    def key(t: ChangeTarget) -> str:
        return target_key_of[t.id]

    if f.kind == "substitute" and f.subject_type == "item":
        old, _, rest = f.subject_ref.partition("->")
        new = rest.rsplit(":", 1)[0]                                # '<구>-><신>:substitute' 의 꼬리표를 뗀다
        hit = next((t for t in targets if t.item_no == old and t.replacement_item_no == new), None)
        return key(hit) if hit else None
    if f.kind in ("purchase_order_line", "stock_lot"):
        item_no = f.inputs.get("item_no")
        hit = next((t for t in targets if t.item_no == item_no), None)
        return key(hit) if hit else None
    if f.kind in ("fit_pair", "fit_grip", "strength_grade") and f.subject_type == "joint":
        asm_no, _, rest = f.subject_ref.partition("#")
        name, _, suffix = rest.rpartition(":")
        parts: set[str] = set()
        for j in changes.list_joints(asm_no):
            if j.name == name:
                roles = {"bolt": j.bolt_item_no, "nut": j.nut_item_no, "washer": j.washer_item_no}
                pair = {r for r in suffix.split("-") if r in roles}              # 'bolt-nut' 이면 볼트 · 너트를 바꾸는 대상만
                parts |= {n for r, n in roles.items() if n and (not pair or r in pair)}
                if not pair:                                                       # 그립 등 짝이 아닌 판정은 판 · 볼트 · 너트 · 와셔 모두
                    parts |= {c.item_no for c in j.clamped}
        hit = next((t for t in targets if t.item_no in parts or (t.replacement_item_no or "") in parts), None)
        return key(hit) if hit else None
    return None


def _dispositions(
    order: ChangeOrder, changes: ChangeStore, targets: Sequence[ChangeTarget], finding_keys: set[str],
    finding_key_by_id: Mapping[int, str], findings: Sequence[FindingRow],
) -> list[DispositionRow]:
    finding_by_key = {f["finding_key"]: f for f in findings}
    scope_by_id = {sc.id: sc for t in targets for sc in t.scopes if sc.id is not None}
    rows: list[DispositionRow] = []
    for d in sorted(changes.list_dispositions(order.code), key=lambda x: x.id or 0):
        fk = finding_key_by_id.get(d.finding_id)
        if fk is None or fk not in finding_keys:
            continue                                                # 내보내지 않는 발견(대체되지 않은 이전 실행)의 처분
        did = _require_id(d.id, "처분")
        dkey = f"{order.code}#{did}"
        f = finding_by_key[fk]
        sc = scope_by_id.get(d.scope_id) if d.scope_id is not None else None
        rows.append(DispositionRow(
            disposition_key=dkey, disposition_id=did, finding_key=fk, finding_kind=d.finding_kind, action=d.action, reason=d.reason,
            decided_by=d.decided_by, decided_at=d.decided_at.isoformat(), finding_severity=f["severity"],
            finding_reason_code=f["reason_code"], scope=_scope_row(f"{order.code}#d{did}", sc) if sc is not None else None))
    return rows


# ---------------------------------------------------------------- 외부(ERP · MES) 사본


def _external(changes: ChangeStore, ix: _Index, wanted: Mapping[str, set[str]]) -> Any:
    wos: list[WorkOrderRow] = []
    for wo in sorted(changes.list_work_orders(), key=lambda w: w.wo_no):
        if wo.wo_no not in wanted["work_order"]:
            continue
        item_id = ix.item(wo.product_item_no)
        if item_id is None:
            continue
        rev_id = ix.rev(wo.product_item_no, wo.bom_revision) if wo.bom_revision else ix.latest_released(item_id)
        wos.append(WorkOrderRow(
            wo_no=wo.wo_no, status=wo.status, lot_no=wo.lot_no, serial_from=wo.serial_from, serial_to=wo.serial_to, site=wo.site,
            qty_planned=wo.qty_planned, qty_done=wo.qty_done, start_date=_iso(wo.start_date), due_date=_iso(wo.due_date),
            process_rev=wo.process_rev, source_system=wo.source_system, as_of=wo.as_of.isoformat(), uses_bom_revision_id=rev_id))
    pos: list[PurchaseOrderLineRow] = []
    for p in sorted(changes.list_purchase_order_lines(), key=lambda p: (p.po_no, p.line_no)):
        key = f"{p.po_no}/{p.line_no}"
        item_id = ix.item(p.item_no)
        if key not in wanted["po"] or item_id is None:
            continue
        pos.append(PurchaseOrderLineRow(
            po_line_key=key, po_no=p.po_no, line_no=p.line_no, ordered_rev=p.item_rev, qty_ordered=p.qty_ordered,
            qty_received=p.qty_received, qty_open=p.qty_open, site=p.site, status=p.status, source_system=p.source_system,
            as_of=p.as_of.isoformat(), item_id=item_id))
    lots: list[StockLotRow] = []
    for s in sorted(changes.list_stock_lots(), key=lambda s: (s.lot_no, s.item_no)):
        key = f"{s.lot_no}|{s.item_no}"
        item_id = ix.item(s.item_no)
        if key not in wanted["stock"] or item_id is None:
            continue
        lots.append(StockLotRow(
            lot_key=key, lot_no=s.lot_no, qty_on_hand=s.qty_on_hand, qty_allocated=s.qty_allocated, site=s.site, status=s.status,
            source_system=s.source_system, as_of=s.as_of.isoformat(), item_id=item_id))
    return {"work_orders": wos, "purchase_order_lines": pos, "stock_lots": lots}


__all__ = ["export_change_publication"]
