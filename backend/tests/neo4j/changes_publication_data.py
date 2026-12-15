"""변경 지시 발행기 시험용 데이터: neo4j/changes-sample.cypher 의 BRK-M8(CO-2026-0002 · 0003)를 `ChangePublication` 으로 옮겼다.

저장소(`PdmStore` · `ChangeStore`)와 `change_export` 에 기대지 않는다. 발행기가 dict 계약만 보고 일하는지 시험하려는 것이다.
앱 화면의 데이터가 아니다: 외부 사본은 모두 source_system = 'fixture'.
"""

from __future__ import annotations

import copy
from typing import Any

from onto_pdm.graph.change_contract import ChangePublication

AS_OF = "2026-11-12T09:00:00+09:00"
RUN_AT = "2026-11-18T09:00:00+09:00"
ONTOLOGY = "0.19.0"

# (id, item_no, item_type, name, name_ko)
_ITEMS: list[tuple[int, str, str, str, str]] = [
    (2000, "BRK-M8", "assembly", "M8 Bracket Module", "M8 체결 브래킷 모듈"),
    (2001, "BRK-M8-P01", "part", "Top Bracket", "상판 브래킷"),
    (2002, "BRK-M8-P02", "part", "Bottom Bracket", "하판 브래킷"),
    (2003, "BRK-M8-SET", "assembly", "Fastener Set", "체결 세트"),
    (2101, "P-00000000001", "standard", "Hex Bolt M8x30", "육각볼트 M8x30"),
    (2102, "P-00000000022", "standard", "Hex Nut M8", "육각너트 M8"),
    (2103, "P-00000000025", "standard", "Flat Washer M8", "평와셔 M8"),
    (2104, "P-00000000023", "standard", "Hex Nut M8 Fine Thread", "육각너트 M8 가는나사"),
    (2105, "P-00000000015", "standard", "Hex Flange Bolt M8x40", "육각플랜지볼트 M8x40"),
]

# (id, item, rev, seq, status@sc2, status@all, current@sc2, current@all, stage(처음 나오는 단계), released_at, note)
_REVS: list[tuple[int, int, str, int, str, str, bool, bool, str, str, str]] = [
    (3000, 2000, "R00", 0, "released", "released", False, False, "sc2", "2026-11-01T09:00:00+09:00", "최초 승인"),
    (3001, 2001, "R00", 0, "released", "released", False, False, "sc2", "2026-11-01T09:00:00+09:00", "최초 승인"),
    (3002, 2002, "R00", 0, "released", "released", True, True, "sc2", "2026-11-01T09:00:00+09:00", "최초 승인"),
    (3003, 2003, "R00", 0, "released", "released", False, False, "sc2", "2026-11-01T09:00:00+09:00", "최초 승인"),
    (3101, 2101, "R00", 0, "released", "obsolete", True, False, "sc2", "2026-11-01T09:00:00+09:00", "최초 승인"),
    (3102, 2102, "R00", 0, "released", "released", True, True, "sc2", "2026-11-01T09:00:00+09:00", "최초 승인"),
    (3103, 2103, "R00", 0, "released", "released", True, True, "sc2", "2026-11-01T09:00:00+09:00", "최초 승인"),
    (3104, 2104, "R00", 0, "released", "released", True, True, "sc2", "2026-11-01T09:00:00+09:00", "최초 승인"),
    (3105, 2105, "R00", 0, "released", "released", True, True, "sc2", "2026-11-01T09:00:00+09:00", "최초 승인"),
    (3111, 2101, "R01", 1, "released", "released", True, True, "all", "2026-11-25T10:00:00+09:00", "도면에 검사 조건 추가(규격 값 그대로)"),
    (3200, 2000, "R01", 1, "released", "released", True, True, "sc2", "2026-11-20T10:00:00+09:00", "상판 두께 · 체결 세트 변경에 따른 모듈 개정"),
    (3201, 2001, "R01", 1, "released", "released", True, True, "sc2", "2026-11-20T10:00:00+09:00", "상판 두께 8 → 12 mm"),
    (3203, 2003, "R01", 1, "released", "released", True, True, "sc2", "2026-11-20T10:00:00+09:00", "볼트를 플랜지 M8x40 으로 교체, 와셔 8 → 4"),
]

# (부모 개정, 자식 품목, 수량, 도면 번호)
_LINES: list[tuple[int, int, float, int]] = [
    (3000, 2001, 1.0, 1), (3000, 2002, 1.0, 2), (3000, 2003, 1.0, 3),
    (3200, 2001, 1.0, 1), (3200, 2002, 1.0, 2), (3200, 2003, 1.0, 3),
    (3003, 2101, 4.0, 1), (3003, 2102, 4.0, 2), (3003, 2103, 8.0, 3),
    (3203, 2105, 4.0, 1), (3203, 2102, 4.0, 2), (3203, 2103, 4.0, 3),
]

JOINT_R00 = "3003|상·하판 체결"
JOINT_R01 = "3203|상·하판 체결"


def base(stage: str = "all") -> dict[str, Any]:
    """제품 승인 BOM(`export_publication` 모양). stage='sc2' 는 CO-2026-0002 승인 직후, 'all' 은 CO-2026-0003 까지 반영한 뒤."""
    sc2 = stage == "sc2"
    revs = [r for r in _REVS if not (sc2 and r[8] == "all")]
    ids = {r[0] for r in revs}
    revisions = [{"id": r[0], "item_id": r[1], "rev": r[2], "rev_seq": r[3], "status": r[4] if sc2 else r[5],
                  "released_at": r[9], "change_note": r[10]} for r in revs]
    return {
        "product": {"id": 2, "code": "BRK-M8", "name": "M8 체결 브래킷 모듈", "root_item_id": 2000},
        "items": [{"id": i[0], "item_no": i[1], "item_type": i[2], "name": i[3], "name_ko": i[4], "unit": "EA",
                   "mass_kg": None, "mass_source": None} for i in _ITEMS],
        "revisions": revisions,
        "lines": [{"revision_id": l[0], "child_item_id": l[1], "quantity": l[2], "find_no": l[3]} for l in _LINES if l[0] in ids],
        "current": [{"item_id": r[1], "revision_id": r[0]} for r in revs if (r[6] if sc2 else r[7])],
        "identifiers": [],
        "materials": [],
    }


def _scope(key: str, **kw: Any) -> dict[str, Any]:
    return {"scope_key": key, "effective_from": None, "effective_to": None, "site": None, "lot_nos": None,
            "serial_from": None, "serial_to": None, "applies": "new", "note": None, **kw}


def _target(co: str, id_: int, kind: str, item_no: str, **kw: Any) -> dict[str, Any]:
    return {"target_key": f"{co}#{id_}", "target_id": id_, "change_kind": kind, "item_no": item_no, "from_revision": "R00", "to_revision": "R01",
            "parent_revision": None, "replacement_item_no": None, "before_json": "{}", "after_json": "{}", "note": "",
            "changes_revision_id": None, "in_parent_revision_id": None, "replaces_item_id": None, "result_revision_id": None,
            "cascade_revision_id": None, "scopes": [], **kw}


def _finding(co: str, run: int, id_: int, kind: str, subj_type: str, subj: str, sev: str, reason: str, msg: str, *,
             affects: tuple[str, Any] = ("none", None), verdict: str | None = None, rule: str | None = None,
             scope_class: str | None = None, suggest: str | None = None, req: float | None = None, act: float | None = None,
             gap: float | None = None, caused_by: str | None = None, supersedes: str | None = None) -> dict[str, Any]:
    kind_a, ref = affects
    return {
        "finding_key": f"{co}#{run}#{id_}", "finding_id": id_, "run_id": run, "kind": kind, "subject_type": subj_type, "subject_ref": subj,
        "severity": sev, "verdict": verdict, "reason_code": reason, "summary": msg, "basis_ontology_version": ONTOLOGY, "basis_rule_id": rule,
        "basis_as_of": RUN_AT, "computed_at": RUN_AT, "temporary": kind in ("fit_pair", "fit_grip", "strength_grade", "substitute"),
        "approximate": False, "inputs_json": "{}", "required": req, "actual": act, "gap": gap, "scope_class": scope_class,
        "suggested_disposition": suggest, "affects_kind": kind_a, "affects_ref": ref if kind_a != "revision" else None,
        "affects_revision_id": ref if kind_a == "revision" else None, "caused_by_target_key": caused_by, "supersedes_key": supersedes,
    }


def _disp(co: str, id_: int, finding_key: str, kind: str, action: str, reason: str, by: str, sev: str, reason_code: str,
          scope: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"disposition_key": f"{co}#{id_}", "disposition_id": id_, "finding_key": finding_key, "finding_kind": kind, "action": action,
            "reason": reason, "decided_by": by, "decided_at": "2026-11-19T15:00:00+09:00", "finding_severity": sev,
            "finding_reason_code": reason_code, "scope": scope}


def _review(co: str, id_: int, fn: str, run: int, by: str, comment: str) -> dict[str, Any]:
    return {"review_key": f"{co}#{id_}", "function": fn, "verdict": "approve", "reviewer": by, "comment": comment, "run_id": run,
            "reviewed_at": "2026-11-19T16:00:00+09:00"}


def _ext(**kw: Any) -> dict[str, Any]:
    return {"source_system": "fixture", "as_of": AS_OF, **kw}


def order_0002(stage: str = "sc2") -> ChangePublication:
    """SC-2: 상판 두께 8 → 12 mm + 볼트를 플랜지 M8x40 으로 교체 + 와셔 8 → 4. 일련번호 71 이후 일부 범위로만 적용.

    `stage` 는 함께 내보낸 제품 BOM 의 시점이다. 나중 지시(CO-2026-0003)가 이미 반영된 뒤에 다시 올릴 때는 'all' 이어야 한다(저장소의 현재 상태).
    """
    co = "CO-2026-0002"
    part_scope = {"effective_from": "2026-12-01", "serial_from": 71, "note": "일련번호 71 이후"}
    targets = [
        _target(co, 1, "attribute_edit", "BRK-M8-P01", before_json='{"thickness": 8}', after_json='{"thickness": 12}', note="상판 두께",
                changes_revision_id=3001, result_revision_id=3201, cascade_revision_id=3200, scopes=[_scope(f"{co}#1", **part_scope)]),
        _target(co, 2, "replace", "P-00000000001", parent_revision="R00", replacement_item_no="P-00000000015",
                before_json='{"item": "P-00000000001"}', after_json='{"item": "P-00000000015"}', note="육각볼트 M8x30 → 육각플랜지볼트 M8x40",
                changes_revision_id=3101, in_parent_revision_id=3003, replaces_item_id=2105, result_revision_id=3203, cascade_revision_id=3200,
                scopes=[_scope(f"{co}#2", **part_scope)]),
        _target(co, 3, "bom_edit", "P-00000000025", parent_revision="R00", before_json='{"quantity": 8}', after_json='{"quantity": 4}',
                note="플랜지볼트라 머리 쪽 와셔가 필요 없다", changes_revision_id=3103, in_parent_revision_id=3003, result_revision_id=3203,
                cascade_revision_id=3200, scopes=[_scope(f"{co}#3", **part_scope)]),
    ]
    f = lambda run, id_: f"{co}#{run}#{id_}"  # noqa: E731
    findings = [
        _finding(co, 1, 1, "fit_grip", "joint", JOINT_R00, "blocked", "shortfall", "필요 길이 32.5 mm, 볼트 30 mm — 2.5 mm 부족",
                 affects=("joint", JOINT_R00), verdict="no", rule="pdm:grip_length", req=32.5, act=30.0, gap=2.5, suggest="block_change",
                 caused_by=f"{co}#1"),
        _finding(co, 2, 1, "fit_grip", "joint", JOINT_R01, "none", "grip_ok", "필요 길이 30.9 mm, 볼트 40 mm", affects=("joint", JOINT_R01),
                 verdict="ok", rule="pdm:grip_length", req=30.9, act=40.0, supersedes=f(1, 1)),
        _finding(co, 2, 2, "fit_pair", "joint", JOINT_R01, "none", "pair_fits", "볼트 P-…15 ↔ 너트 P-…22: 나사 호칭 · 피치 일치",
                 affects=("joint", JOINT_R01), verdict="ok", rule="bolt_nut"),
        _finding(co, 2, 3, "substitute", "joint", JOINT_R01, "review", "substitute_conditional", "플랜지볼트가 육각볼트 + 평와셔를 대신한다",
                 affects=("joint", JOINT_R01), verdict="conditional", rule="flange_bolt_for_bolt_washer", suggest="review_with_design",
                 caused_by=f"{co}#2"),
        _finding(co, 2, 4, "bom_usage", "revision", "BRK-M8-SET R00", "none", "where_used", "체결 세트 R00 이 모듈 R00 에 들어 있다",
                 affects=("revision", 3000), suggest="acknowledge"),
        _finding(co, 2, 5, "work_order", "work_order", "WO-FX-0001", "none", "used_in_completed", "생산 완료: 범위 밖",
                 affects=("work_order", "WO-FX-0001"), scope_class="outside", suggest="use_as_is"),
        _finding(co, 2, 6, "work_order", "work_order", "WO-FX-0002", "affected", "used_in_progress", "진행 중: 71~80 만 범위에 걸린다",
                 affects=("work_order", "WO-FX-0002"), scope_class="partial", suggest="change_in_progress"),
        _finding(co, 2, 7, "work_order", "work_order", "WO-FX-0003", "affected", "used_in_progress", "미착수: 범위 안",
                 affects=("work_order", "WO-FX-0003"), scope_class="inside", suggest="apply_new"),
        _finding(co, 2, 8, "purchase_order_line", "purchase_order", "PO-FX-100/20", "affected", "open_po_line", "구 볼트 미입고 100",
                 affects=("po", "PO-FX-100/20"), suggest="amend"),
        _finding(co, 2, 9, "stock_lot", "stock_lot", "LT-B-01|P-00000000001", "affected", "stock_on_hand", "구 볼트 재고 500",
                 affects=("stock", "LT-B-01|P-00000000001"), suggest="use_up", caused_by=f"{co}#2"),
    ]
    dispositions = [
        _disp(co, 1, f(2, 3), "substitute", "review_with_design", "체결 구성(볼트 교체 · 와셔 4) 승인", "lee", "review", "substitute_conditional"),
        _disp(co, 2, f(2, 6), "work_order", "change_in_progress", "71~80 은 별도 변경 검토", "choi", "affected", "used_in_progress",
              scope=_scope(f"{co}#d2", serial_from=71, serial_to=80, note="WO-FX-0002 의 71~80")),
        _disp(co, 3, f(2, 7), "work_order", "apply_new", "시작 전이라 새 개정을 쓴다", "choi", "affected", "used_in_progress"),
        _disp(co, 4, f(2, 8), "purchase_order_line", "amend", "남은 100 개는 플랜지볼트로 변경 요청", "park", "affected", "open_po_line"),
        _disp(co, 5, f(2, 9), "stock_lot", "use_up", "구 볼트 재고는 소진 후 전환", "park", "affected", "stock_on_hand"),
    ]
    reviews = [_review(co, 1, "design", 2, "lee", "체결 구성 확인"), _review(co, 2, "purchasing", 2, "park", "발주 변경 가능"),
               _review(co, 3, "production", 2, "choi", "일련번호 71 이후 적용")]
    joint = lambda rev, bolt, per: {  # noqa: E731
        "joint_key": f"{rev}|상·하판 체결", "assembly_revision_id": rev, "name": "상·하판 체결", "bolt_count": 4, "washers_per_bolt": per,
        "source": "manual", "confirmed": True, "bolt_item_id": bolt, "nut_item_id": 2102, "washer_item_id": 2103,
        "clamped": [{"item_id": 2001, "stack_order": 1}, {"item_id": 2002, "stack_order": 2}]}
    attr = lambda rev, v: {"attr_key": f"{rev}|thickness", "revision_id": rev, "key": "thickness", "value": v, "unit": "mm",
                           "source": "drawing", "confirmed": True, "approximate": False}
    return {  # type: ignore[return-value]
        "base": base(stage),
        "request": {"code": "CR-2026-0002", "title": "상판 두께 8 → 12 mm", "reason": "상판 강성 보강", "origin": "design", "status": "accepted",
                    "requested_by": "lee", "requested_at": "2026-11-13T09:00:00+09:00", "product_code": "BRK-M8"},
        "order": {"code": co, "status": "implemented", "product_code": "BRK-M8", "approved_by": "choi", "approved_at": "2026-11-20T10:00:00+09:00",
                  "approved_run_id": 2, "ontology_version": ONTOLOGY},
        "targets": targets, "findings": findings, "dispositions": dispositions, "reviews": reviews,
        "revision_attrs": [attr(3001, 8.0), attr(3002, 8.0), attr(3201, 12.0)],
        "joints": [joint(3003, 2101, 2), joint(3203, 2105, 1)],
        "external": {
            "work_orders": [
                _ext(wo_no="WO-FX-0001", status="completed", lot_no="LOT-2610", serial_from=1, serial_to=50, site="S1", qty_planned=50.0,
                     qty_done=50.0, start_date="2026-11-03", due_date=None, process_rev="P01", uses_bom_revision_id=3000),
                _ext(wo_no="WO-FX-0002", status="in_progress", lot_no="LOT-2611", serial_from=51, serial_to=80, site="S1", qty_planned=30.0,
                     qty_done=12.0, start_date="2026-11-10", due_date=None, process_rev="P01", uses_bom_revision_id=3000),
                _ext(wo_no="WO-FX-0003", status="released", lot_no="LOT-2612", serial_from=81, serial_to=120, site="S2", qty_planned=40.0,
                     qty_done=0.0, start_date="2026-12-02", due_date=None, process_rev="P01", uses_bom_revision_id=3000),
            ],
            "purchase_order_lines": [
                _ext(po_line_key="PO-FX-100/20", po_no="PO-FX-100", line_no=20, ordered_rev="R00", qty_ordered=100.0, qty_received=0.0,
                     qty_open=100.0, site="S2", status="open", item_id=2101)],
            "stock_lots": [
                _ext(lot_key="LT-B-01|P-00000000001", lot_no="LT-B-01", qty_on_hand=500.0, qty_allocated=0.0, site="S1", status="available",
                     item_id=2101)],
        },
    }


def order_0003() -> ChangePublication:
    """SC-3: 볼트 P-…01 도면에 검사 조건 추가(규격 값 그대로) = 같은 품번의 새 개정. 전체 범위."""
    co = "CO-2026-0003"
    return {  # type: ignore[return-value]
        "base": base("all"),
        "request": {"code": "CR-2026-0003", "title": "볼트 도면에 검사 조건 추가", "reason": "수입 검사 항목 보강", "origin": "design",
                    "status": "accepted", "requested_by": "lee", "requested_at": "2026-11-22T09:00:00+09:00", "product_code": "BRK-M8"},
        "order": {"code": co, "status": "implemented", "product_code": "BRK-M8", "approved_by": "choi", "approved_at": "2026-11-25T10:00:00+09:00",
                  "approved_run_id": 1, "ontology_version": ONTOLOGY},
        "targets": [_target(co, 1, "revise", "P-00000000001", before_json="{}", after_json='{"note": "수입 검사 조건 추가"}',
                            note="규격 값은 그대로, 같은 품번의 새 개정", changes_revision_id=3101, result_revision_id=3111,
                            scopes=[_scope(f"{co}#1", note="전체 범위")])],
        "findings": [_finding(co, 1, 1, "bom_usage", "revision", "BRK-M8-SET R00", "none", "where_used",
                              "볼트 P-…01 이 체결 세트에 들어 있다. 규격이 같아 체결 판정은 하지 않는다", affects=("revision", 3003), suggest="acknowledge")],
        "dispositions": [],
        "reviews": [_review(co, 1, "design", 1, "lee", "도면 개정")],
        "revision_attrs": [], "joints": [],
        "external": {"work_orders": [], "purchase_order_lines": [], "stock_lots": []},
    }


def clone(data: ChangePublication) -> dict[str, Any]:
    return copy.deepcopy(dict(data))
