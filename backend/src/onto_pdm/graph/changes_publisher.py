"""승인된 변경 지시를 Neo4j 에 올린다 (docs/change-impact-ontology.md · neo4j/changes-sample.cypher 와 같은 모양).

입력은 `change_contract.ChangePublication` 하나다(저장소를 모른다). 한 트랜잭션에서:
  1) 제품 승인 BOM(`base`)을 쓴다 — 기존 `publisher.write_base`. 변경 대상 · 결과 개정이 가리킬 품목 · 개정이 먼저 있어야 한다.
  2) 요청 · 지시 · 대상 · 적용 범위 · 영향 발견 · 처분 · 검토 · 개정 수치 · 체결부 · 외부 읽기 사본을 쓴다.
  3) neo4j/checks.cypher + neo4j/changes-checks.cypher 를 돌린다. 위반이 하나라도 있으면 `GraphPublishError("check_failed")` → 롤백.

규칙
- **MERGE 멱등**: 같은 지시를 다시 올려도 노드 · 관계 수가 같다.
- **자기 지시의 자식만 지운다(PRUNE)**: 다시 올릴 때 PDM 쪽이 정답이다. 이 지시가 가진 대상 · 범위 · 발견 · 처분 · 검토에서 빠진 것을 지운다.
  다른 지시의 노드 · OPMS 노드 · 외부 사본 · 개정 수치 · 체결부(여러 지시가 공유)는 지우지 않는다.
- **OPMS 라벨에는 쓰지 않는다**: :Part · :Class · :Concept … 은 MATCH 로 읽기만 한다. :Part 에는 라벨도 속성도 달지 않는다.
- 관계의 끝점이 그래프에 없으면(예: 개정 id 가 base 에 없다) 조용히 건너뛰지 않고 `reference_missing` 으로 멈춘다.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from neo4j import Driver, ManagedTransaction

from onto_pdm.graph.change_contract import ChangePublication
from onto_pdm.graph.cypher import changes_check_statements, check_statements
from onto_pdm.graph.publisher import GraphPublishError, run_checks, write_base

# ---------------------------------------------------------------- Cypher (고정 문자열, 값은 모두 파라미터)

UPSERT_REQUEST = """
MERGE (cr:ChangeRequest {code: $r.code})
  SET cr.title = $r.title, cr.reason = $r.reason, cr.origin = $r.origin, cr.status = $r.status,
      cr.requested_by = $r.requested_by, cr.requested_at = datetime($r.requested_at), cr.product_code = $r.product_code
RETURN count(cr) AS n
"""

UPSERT_ORDER = """
MATCH (cr:ChangeRequest {code: $request_code})
MERGE (co:ChangeOrder {code: $o.code})
  SET co.status = $o.status, co.product_code = $o.product_code, co.approved_by = $o.approved_by,
      co.approved_at = datetime($o.approved_at), co.approved_run_id = $o.approved_run_id, co.ontology_version = $o.ontology_version
WITH co, cr
OPTIONAL MATCH (co)-[old:ISSUED_FROM]->(x) WHERE x <> cr
DELETE old
WITH DISTINCT co, cr
MERGE (co)-[:ISSUED_FROM]->(cr)
RETURN count(co) AS n
"""

# ---- PRUNE: 이 지시가 가진 자식 중 이번 데이터에 없는 것 (처분 → 영향 발견 → 검토 → 대상 순서)
PRUNE_DISPOSITIONS = """
MATCH (:ChangeOrder {code: $code})-[:HAS_DISPOSITION]->(d:Disposition)
WHERE NOT d.disposition_key IN $keep
OPTIONAL MATCH (d)-[:SCOPED_BY]->(s:ApplicabilityScope)
DETACH DELETE s, d
"""

PRUNE_FINDINGS = """
MATCH (:ChangeOrder {code: $code})-[:HAS_FINDING]->(f:ImpactFinding)
WHERE NOT f.finding_key IN $keep
DETACH DELETE f
"""

PRUNE_REVIEWS = """
MATCH (:ChangeOrder {code: $code})-[:HAS_REVIEW]->(r:ReviewSignoff)
WHERE NOT r.review_key IN $keep
DETACH DELETE r
"""

PRUNE_TARGETS = """
MATCH (:ChangeOrder {code: $code})-[:HAS_TARGET]->(t:ChangeTarget)
WHERE NOT t.target_key IN $keep
OPTIONAL MATCH (t)-[:SCOPED_BY]->(s:ApplicabilityScope)
DETACH DELETE s, t
"""

# 남은 대상 · 처분이 가진 범위 중 빠진 것 (owners: [{key, scope_keys}])
PRUNE_TARGET_SCOPES = """
UNWIND $owners AS row
MATCH (:ChangeTarget {target_key: row.key})-[:SCOPED_BY]->(s:ApplicabilityScope)
WHERE NOT s.scope_key IN row.scope_keys
DETACH DELETE s
"""

PRUNE_DISPOSITION_SCOPES = """
UNWIND $owners AS row
MATCH (:Disposition {disposition_key: row.key})-[:SCOPED_BY]->(s:ApplicabilityScope)
WHERE NOT s.scope_key IN row.scope_keys
DETACH DELETE s
"""

# ---- 변경 대상 · 적용 범위
# 다시 올릴 때 대상의 연결(CHANGES …)은 데이터가 정답이라 지우고 다시 잇는다.
UPSERT_TARGETS = """
UNWIND $targets AS row
MATCH (co:ChangeOrder {code: $code})
MERGE (t:ChangeTarget {target_key: row.target_key})
  SET t.target_id = row.target_id, t.change_kind = row.change_kind, t.item_no = row.item_no,
      t.from_revision = row.from_revision, t.to_revision = row.to_revision, t.parent_revision = row.parent_revision,
      t.replacement_item_no = row.replacement_item_no, t.before_json = row.before_json, t.after_json = row.after_json, t.note = row.note
MERGE (co)-[:HAS_TARGET]->(t)
WITH DISTINCT t
OPTIONAL MATCH (t)-[old:CHANGES|IN_PARENT|REPLACES|RESULTED_IN|CASCADES_TO]->()
DELETE old
WITH DISTINCT t
RETURN count(t) AS n
"""

# (관계, 행의 필드, 끝점 라벨, 끝점 id 속성)
_TARGET_LINKS: tuple[tuple[str, str, str, str], ...] = (
    ("CHANGES", "changes_revision_id", "ItemRevision", "pdm_revision_id"),
    ("IN_PARENT", "in_parent_revision_id", "ItemRevision", "pdm_revision_id"),
    ("REPLACES", "replaces_item_id", "PdmItem", "pdm_item_id"),
    ("RESULTED_IN", "result_revision_id", "ItemRevision", "pdm_revision_id"),
    ("CASCADES_TO", "cascade_revision_id", "ItemRevision", "pdm_revision_id"),
)


def _target_link_query(rel: str, label: str, id_prop: str) -> str:
    return (f"UNWIND $rows AS row MATCH (t:ChangeTarget {{target_key: row.target_key}}), (x:{label} {{{id_prop}: row.id}}) "
            f"MERGE (t)-[:{rel}]->(x) RETURN count(*) AS n")


TARGET_LINK_QUERIES: dict[str, str] = {rel: _target_link_query(rel, label, prop) for rel, _, label, prop in _TARGET_LINKS}

UPSERT_SCOPES = """
UNWIND $scopes AS row
MATCH (owner:ChangeTarget {target_key: row.owner_key})
MERGE (s:ApplicabilityScope {scope_key: row.scope_key})
  SET s.effective_from = date(row.effective_from), s.effective_to = date(row.effective_to), s.site = row.site,
      s.lot_nos = row.lot_nos, s.serial_from = row.serial_from, s.serial_to = row.serial_to, s.applies = row.applies, s.note = row.note
MERGE (owner)-[:SCOPED_BY]->(s)
RETURN count(s) AS n
"""

UPSERT_DISPOSITION_SCOPES = """
UNWIND $scopes AS row
MATCH (owner:Disposition {disposition_key: row.owner_key})
MERGE (s:ApplicabilityScope {scope_key: row.scope_key})
  SET s.effective_from = date(row.effective_from), s.effective_to = date(row.effective_to), s.site = row.site,
      s.lot_nos = row.lot_nos, s.serial_from = row.serial_from, s.serial_to = row.serial_to, s.applies = row.applies, s.note = row.note
MERGE (owner)-[:SCOPED_BY]->(s)
RETURN count(s) AS n
"""

# ---- PDM 소유 수치 · 체결부 (개정이 가진다. 여러 지시가 같은 개정을 가리킬 수 있어 지우지 않는다)
UPSERT_REVISION_ATTRS = """
UNWIND $attrs AS row
MATCH (r:ItemRevision {pdm_revision_id: row.revision_id})
MERGE (a:RevisionAttribute {attr_key: row.attr_key})
  SET a.key = row.key, a.value = row.value, a.unit = row.unit, a.source = row.source, a.confirmed = row.confirmed, a.approximate = row.approximate
MERGE (r)-[:HAS_ATTR]->(a)
RETURN count(a) AS n
"""

UPSERT_JOINTS = """
UNWIND $joints AS row
MATCH (r:ItemRevision {pdm_revision_id: row.assembly_revision_id})
MERGE (j:FastenedJoint {joint_key: row.joint_key})
  SET j.name = row.name, j.bolt_count = row.bolt_count, j.washers_per_bolt = row.washers_per_bolt,
      j.source = row.source, j.confirmed = row.confirmed
MERGE (r)-[:HAS_JOINT]->(j)
WITH DISTINCT j
OPTIONAL MATCH (j)-[old:CLAMPS|USES_BOLT|USES_NUT|USES_WASHER]->()
DELETE old
WITH DISTINCT j
RETURN count(j) AS n
"""

JOINT_CLAMPS = """
UNWIND $rows AS row
MATCH (j:FastenedJoint {joint_key: row.joint_key}), (i:PdmItem {pdm_item_id: row.item_id})
MERGE (j)-[:CLAMPS {stack_order: row.stack_order}]->(i)
RETURN count(*) AS n
"""

JOINT_USES = {
    rel: f"UNWIND $rows AS row MATCH (j:FastenedJoint {{joint_key: row.joint_key}}), (i:PdmItem {{pdm_item_id: row.item_id}}) "
         f"MERGE (j)-[:{rel}]->(i) RETURN count(*) AS n"
    for rel in ("USES_BOLT", "USES_NUT", "USES_WASHER")
}

# ---- 외부(ERP · MES) 읽기 사본: 출처와 기준 시각을 그대로 둔다
UPSERT_WORK_ORDERS = """
UNWIND $rows AS row
MATCH (r:ItemRevision {pdm_revision_id: row.uses_bom_revision_id})
MERGE (w:WorkOrder {wo_no: row.wo_no})
  SET w.status = row.status, w.lot_no = row.lot_no, w.serial_from = row.serial_from, w.serial_to = row.serial_to, w.site = row.site,
      w.qty_planned = row.qty_planned, w.qty_done = row.qty_done, w.start_date = date(row.start_date), w.due_date = date(row.due_date),
      w.process_rev = row.process_rev, w.source_system = row.source_system, w.as_of = datetime(row.as_of)
WITH DISTINCT w, r
OPTIONAL MATCH (w)-[old:USES_BOM]->(o:ItemRevision) WHERE o <> r
DELETE old
WITH DISTINCT w, r
MERGE (w)-[:USES_BOM]->(r)
RETURN count(w) AS n
"""

UPSERT_PO_LINES = """
UNWIND $rows AS row
MATCH (i:PdmItem {pdm_item_id: row.item_id})
MERGE (p:PurchaseOrderLine {po_line_key: row.po_line_key})
  SET p.po_no = row.po_no, p.line_no = row.line_no, p.ordered_rev = row.ordered_rev, p.qty_ordered = row.qty_ordered,
      p.qty_received = row.qty_received, p.qty_open = row.qty_open, p.site = row.site, p.status = row.status,
      p.source_system = row.source_system, p.as_of = datetime(row.as_of)
WITH DISTINCT p, i
OPTIONAL MATCH (p)-[old:ORDERS]->(o:PdmItem) WHERE o <> i
DELETE old
WITH DISTINCT p, i
MERGE (p)-[:ORDERS]->(i)
RETURN count(p) AS n
"""

UPSERT_STOCK_LOTS = """
UNWIND $rows AS row
MATCH (i:PdmItem {pdm_item_id: row.item_id})
MERGE (s:StockLot {lot_key: row.lot_key})
  SET s.lot_no = row.lot_no, s.qty_on_hand = row.qty_on_hand, s.qty_allocated = row.qty_allocated, s.site = row.site,
      s.status = row.status, s.source_system = row.source_system, s.as_of = datetime(row.as_of)
WITH DISTINCT s, i
OPTIONAL MATCH (s)-[old:STOCK_OF]->(o:PdmItem) WHERE o <> i
DELETE old
WITH DISTINCT s, i
MERGE (s)-[:STOCK_OF]->(i)
RETURN count(s) AS n
"""

# ---- 영향 발견 · 처분 · 검토
UPSERT_FINDINGS = """
UNWIND $findings AS row
MATCH (co:ChangeOrder {code: $code})
MERGE (f:ImpactFinding {finding_key: row.finding_key})
  SET f.finding_id = row.finding_id, f.run_id = row.run_id, f.kind = row.kind, f.subject_type = row.subject_type,
      f.subject_ref = row.subject_ref, f.severity = row.severity, f.verdict = row.verdict, f.reason_code = row.reason_code,
      f.summary = row.summary, f.basis_ontology_version = row.basis_ontology_version, f.basis_rule_id = row.basis_rule_id,
      f.basis_as_of = datetime(row.basis_as_of), f.computed_at = datetime(row.computed_at), f.temporary = row.temporary,
      f.approximate = row.approximate, f.inputs_json = row.inputs_json, f.required = row.required, f.actual = row.actual,
      f.gap = row.gap, f.scope_class = row.scope_class, f.suggested_disposition = row.suggested_disposition
MERGE (co)-[:HAS_FINDING]->(f)
WITH DISTINCT f
OPTIONAL MATCH (f)-[old:AFFECTS|CAUSED_BY|SUPERSEDES]->()
DELETE old
WITH DISTINCT f
RETURN count(f) AS n
"""

_AFFECTS: tuple[tuple[str, str, str, str], ...] = (     # (affects_kind, 끝점 라벨, 끝점 키 속성, 행의 필드)
    ("joint", "FastenedJoint", "joint_key", "affects_ref"),
    ("work_order", "WorkOrder", "wo_no", "affects_ref"),
    ("po", "PurchaseOrderLine", "po_line_key", "affects_ref"),
    ("stock", "StockLot", "lot_key", "affects_ref"),
    ("revision", "ItemRevision", "pdm_revision_id", "affects_revision_id"),
)

AFFECTS_QUERIES: dict[str, str] = {
    kind: (f"UNWIND $rows AS row MATCH (f:ImpactFinding {{finding_key: row.finding_key}}), (x:{label} {{{prop}: row.ref}}) "
           f"MERGE (f)-[:AFFECTS]->(x) RETURN count(*) AS n")
    for kind, label, prop, _ in _AFFECTS
}

FINDING_CAUSED_BY = """
UNWIND $rows AS row
MATCH (f:ImpactFinding {finding_key: row.finding_key}), (t:ChangeTarget {target_key: row.ref})
MERGE (f)-[:CAUSED_BY]->(t)
RETURN count(*) AS n
"""

FINDING_SUPERSEDES = """
UNWIND $rows AS row
MATCH (f:ImpactFinding {finding_key: row.finding_key}), (o:ImpactFinding {finding_key: row.ref})
MERGE (f)-[:SUPERSEDES]->(o)
RETURN count(*) AS n
"""

UPSERT_DISPOSITIONS = """
UNWIND $dispositions AS row
MATCH (co:ChangeOrder {code: $code})
MATCH (f:ImpactFinding {finding_key: row.finding_key})
MERGE (d:Disposition {disposition_key: row.disposition_key})
  SET d.disposition_id = row.disposition_id, d.finding_kind = row.finding_kind, d.action = row.action, d.reason = row.reason,
      d.decided_by = row.decided_by, d.decided_at = datetime(row.decided_at),
      d.finding_severity = row.finding_severity, d.finding_reason_code = row.finding_reason_code, d.superseded_by = row.superseded_by
WITH DISTINCT d, f, co
OPTIONAL MATCH (d)-[old:DECIDES]->(x) WHERE x <> f
DELETE old
WITH DISTINCT d, f, co
MERGE (d)-[:DECIDES]->(f)
MERGE (co)-[:HAS_DISPOSITION]->(d)
RETURN count(d) AS n
"""

UPSERT_REVIEWS = """
UNWIND $reviews AS row
MATCH (co:ChangeOrder {code: $code})
MERGE (r:ReviewSignoff {review_key: row.review_key})
  SET r.function = row.function, r.verdict = row.verdict, r.reviewer = row.reviewer, r.comment = row.comment,
      r.run_id = row.run_id, r.reviewed_at = datetime(row.reviewed_at)
MERGE (co)-[:HAS_REVIEW]->(r)
RETURN count(r) AS n
"""


# ---------------------------------------------------------------- 쓰기

def _run(tx: ManagedTransaction, query: str, expect: int | None = None, what: str = "", **params: Any) -> int:
    """문장을 돌려 `n` 을 돌려준다. `expect` 가 있으면 끝점을 다 찾았는지(행 수와 같은지) 확인한다 — 못 찾으면 멈춘다."""
    record = tx.run(query, **params).single()
    n = int(record["n"]) if record else 0
    if expect is not None and n != expect:
        raise GraphPublishError("reference_missing", f"{what}: 그래프에서 끝점을 찾지 못한 행이 있다 ({n}/{expect})", [what])
    return n


def _scope_params(owner_key: str, sc: dict[str, Any]) -> dict[str, Any]:
    return {"owner_key": owner_key, "scope_key": sc["scope_key"], "effective_from": sc.get("effective_from"),
            "effective_to": sc.get("effective_to"), "site": sc.get("site"), "lot_nos": sc.get("lot_nos"),
            "serial_from": sc.get("serial_from"), "serial_to": sc.get("serial_to"), "applies": sc["applies"], "note": sc.get("note")}


def _link_rows(rows: Sequence[dict[str, Any]], field: str) -> list[dict[str, Any]]:
    return [{"target_key": r["target_key"], "id": r[field]} for r in rows if r.get(field) is not None]


def write_changes(tx: ManagedTransaction, data: ChangePublication) -> dict[str, int]:
    """base 를 뺀 변경 지시의 몫을 쓴다. 검사는 호출한 쪽이 한다."""
    order, request = data["order"], data["request"]
    code = order["code"]
    targets, findings = data["targets"], data["findings"]
    dispositions, reviews = data["dispositions"], data["reviews"]
    counts: dict[str, int] = {}

    # 자기 지시에서 빠진 자식 지우기(처분 → 영향 발견 → 검토 → 대상). 다른 지시 · OPMS 노드는 건드리지 않는다.
    tx.run(PRUNE_DISPOSITIONS, code=code, keep=[d["disposition_key"] for d in dispositions]).consume()
    tx.run(PRUNE_FINDINGS, code=code, keep=[f["finding_key"] for f in findings]).consume()
    tx.run(PRUNE_REVIEWS, code=code, keep=[r["review_key"] for r in reviews]).consume()
    tx.run(PRUNE_TARGETS, code=code, keep=[t["target_key"] for t in targets]).consume()
    tx.run(PRUNE_TARGET_SCOPES, owners=[{"key": t["target_key"], "scope_keys": [s["scope_key"] for s in t["scopes"]]} for t in targets]).consume()
    tx.run(PRUNE_DISPOSITION_SCOPES, owners=[
        {"key": d["disposition_key"], "scope_keys": [d["scope"]["scope_key"]] if d["scope"] else []} for d in dispositions]).consume()

    counts["requests"] = _run(tx, UPSERT_REQUEST, 1, "요청", r=dict(request))
    counts["orders"] = _run(tx, UPSERT_ORDER, 1, "지시", o=dict(order), request_code=request["code"])

    # 대상과 연결
    counts["targets"] = _run(tx, UPSERT_TARGETS, len(targets), "변경 대상", code=code, targets=[dict(t) for t in targets])
    for rel, field, _, _ in _TARGET_LINKS:
        rows = _link_rows(targets, field)
        if rows:
            _run(tx, TARGET_LINK_QUERIES[rel], len(rows), f"변경 대상 {rel}", rows=rows)
    scopes = [_scope_params(t["target_key"], s) for t in targets for s in t["scopes"]]
    counts["scopes"] = _run(tx, UPSERT_SCOPES, len(scopes), "적용 범위", scopes=scopes) if scopes else 0

    # 개정 수치 · 체결부
    attrs = [dict(a) for a in data["revision_attrs"]]
    counts["revision_attrs"] = _run(tx, UPSERT_REVISION_ATTRS, len(attrs), "개정 수치", attrs=attrs) if attrs else 0
    joints = data["joints"]
    counts["joints"] = _run(tx, UPSERT_JOINTS, len(joints), "체결부", joints=[{k: v for k, v in j.items() if k != "clamped"} for j in joints]) if joints else 0
    clamps = [{"joint_key": j["joint_key"], "item_id": c["item_id"], "stack_order": c["stack_order"]} for j in joints for c in j["clamped"]]
    if clamps:
        _run(tx, JOINT_CLAMPS, len(clamps), "체결부 CLAMPS", rows=clamps)
    for rel, field in (("USES_BOLT", "bolt_item_id"), ("USES_NUT", "nut_item_id"), ("USES_WASHER", "washer_item_id")):
        rows = [{"joint_key": j["joint_key"], "item_id": j[field]} for j in joints if j.get(field) is not None]  # type: ignore[literal-required]
        if rows:
            _run(tx, JOINT_USES[rel], len(rows), f"체결부 {rel}", rows=rows)

    # 외부 읽기 사본(영향 발견이 AFFECTS 로 가리키는 것만 들어 있다)
    ext = data["external"]
    counts["work_orders"] = _run(tx, UPSERT_WORK_ORDERS, len(ext["work_orders"]), "작업지시", rows=[dict(r) for r in ext["work_orders"]]) if ext["work_orders"] else 0
    counts["purchase_order_lines"] = (
        _run(tx, UPSERT_PO_LINES, len(ext["purchase_order_lines"]), "발주 항목", rows=[dict(r) for r in ext["purchase_order_lines"]])
        if ext["purchase_order_lines"] else 0)
    counts["stock_lots"] = _run(tx, UPSERT_STOCK_LOTS, len(ext["stock_lots"]), "재고 로트", rows=[dict(r) for r in ext["stock_lots"]]) if ext["stock_lots"] else 0

    # 영향 발견 · 처분 · 검토
    counts["findings"] = _run(tx, UPSERT_FINDINGS, len(findings), "영향 발견", code=code, findings=[dict(f) for f in findings]) if findings else 0
    for kind, _, _, field in _AFFECTS:
        rows = [{"finding_key": f["finding_key"], "ref": f[field]} for f in findings   # type: ignore[literal-required]
                if f["affects_kind"] == kind and f.get(field) is not None]
        if rows:
            _run(tx, AFFECTS_QUERIES[kind], len(rows), f"영향 발견 AFFECTS({kind})", rows=rows)
    for query, field, what in ((FINDING_CAUSED_BY, "caused_by_target_key", "CAUSED_BY"), (FINDING_SUPERSEDES, "supersedes_key", "SUPERSEDES")):
        rows = [{"finding_key": f["finding_key"], "ref": f[field]} for f in findings if f.get(field) is not None]  # type: ignore[literal-required]
        if rows:
            _run(tx, query, len(rows), f"영향 발견 {what}", rows=rows)

    counts["dispositions"] = (
        _run(tx, UPSERT_DISPOSITIONS, len(dispositions), "처분", code=code,
             dispositions=[{**{k: v for k, v in d.items() if k != "scope"}, "superseded_by": d.get("superseded_by")} for d in dispositions])  # type: ignore[arg-type]
        if dispositions else 0)
    d_scopes = [_scope_params(d["disposition_key"], d["scope"]) for d in dispositions if d["scope"]]
    if d_scopes:
        counts["scopes"] += _run(tx, UPSERT_DISPOSITION_SCOPES, len(d_scopes), "처분 범위", scopes=d_scopes)
    counts["reviews"] = _run(tx, UPSERT_REVIEWS, len(reviews), "검토", code=code, reviews=[dict(r) for r in reviews]) if reviews else 0
    return counts


def _publish_changes(tx: ManagedTransaction, data: ChangePublication) -> dict[str, int]:
    counts = write_base(tx, data["base"])
    counts.update(write_changes(tx, data))
    run_checks(tx, {**check_statements(), **changes_check_statements()})
    return counts


def publish_change_data(driver: Driver, data: ChangePublication) -> dict[str, int]:
    """승인된 변경 지시 하나(+ 제품 승인 BOM)를 한 트랜잭션으로 올린다. 실패하면 아무것도 남지 않는다. 쓴 개수를 돌려준다."""
    with driver.session() as session:
        return session.execute_write(_publish_changes, data)


__all__ = ["publish_change_data", "write_changes", "GraphPublishError"]
