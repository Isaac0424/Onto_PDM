"""변경 지시 발행기 — 일회용 Neo4j 컨테이너에서 돈다 (pytest -m neo4j tests/neo4j/test_changes_publisher.py).

컨테이너는 conftest.py 의 fixture 다(127.0.0.1 무작위 포트, 시험이 끝나면 지운다). 사용자의 실제 Neo4j 에는 닿지 않는다.
OPMS 가 소유하는 것(:Part · :Class · :Concept)은 neo4j/test/opms-standin.cypher · changes-opms-standin.cypher 가 흉내 낸다.
입력은 changes_publication_data.py 의 손으로 만든 `ChangePublication`(neo4j/changes-sample.cypher 의 CO-2026-0002 · 0003)이다.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest
from neo4j import Driver

from changes_publication_data import JOINT_R01, base, clone, order_0002, order_0003
from onto_pdm.graph import GraphPublishError, apply_schema, publish_data
from onto_pdm.graph.changes_publisher import publish_change_data
from onto_pdm.graph.cypher import changes_check_statements, changes_schema_statements, neo4j_dir, split_statements

pytestmark = pytest.mark.neo4j

OPMS_LABELS = ["Class", "Property", "Scheme", "Concept", "Term", "Rule", "OntologyVersion", "Part",
               "Supplier", "SupplierPart", "SourceDoc", "Sequence", "PartReservation", "DedupeLock"]


def run_script(driver: Driver, text: str) -> None:
    with driver.session() as session:
        for stmt in split_statements(text):
            session.run(stmt).consume()


@pytest.fixture
def graph(driver: Driver) -> Driver:
    """시험마다 비운 DB + 스키마 + OPMS 쪽 흉내."""
    with driver.session() as session:
        session.run("MATCH (n) DETACH DELETE n").consume()
        for row in session.run("SHOW CONSTRAINTS YIELD name"):
            session.run(f"DROP CONSTRAINT {row['name']} IF EXISTS").consume()
        for row in session.run("SHOW INDEXES YIELD name, type WHERE type <> 'LOOKUP'"):
            session.run(f"DROP INDEX {row['name']} IF EXISTS").consume()
    apply_schema(driver)
    for name in ("opms-standin.cypher", "changes-opms-standin.cypher"):
        run_script(driver, (neo4j_dir() / "test" / name).read_text(encoding="utf-8"))
    return driver


def count(driver: Driver, query: str, **params: Any) -> int:
    with driver.session() as session:
        return int(session.run(query, **params).single()["n"])  # type: ignore[index]


def rows(driver: Driver, query: str, **params: Any) -> list[dict[str, Any]]:
    with driver.session() as session:
        return [dict(r) for r in session.run(query, **params)]


def totals(driver: Driver) -> tuple[int, int]:
    return count(driver, "MATCH (n) RETURN count(n) AS n"), count(driver, "MATCH ()-[r]->() RETURN count(r) AS n")


def opms_snapshot(driver: Driver) -> list[str]:
    """OPMS 라벨 노드 전부의 (라벨, 속성). PDM 이 하나라도 건드리면 달라진다."""
    out = rows(driver, "MATCH (n) WHERE any(l IN labels(n) WHERE l IN $labels) RETURN labels(n) AS l, properties(n) AS p", labels=OPMS_LABELS)
    return sorted(repr((sorted(r["l"]), sorted((k, str(v)) for k, v in r["p"].items()))) for r in out)


def order_counts(driver: Driver, code: str) -> dict[str, int]:
    out = {}
    for name, rel in (("targets", "HAS_TARGET"), ("findings", "HAS_FINDING"), ("dispositions", "HAS_DISPOSITION"), ("reviews", "HAS_REVIEW")):
        out[name] = count(driver, f"MATCH (:ChangeOrder {{code: $c}})-[:{rel}]->(x) RETURN count(x) AS n", c=code)
    return out


# ---------------------------------------------------------------- 시험


def test_schema_includes_change_constraints(graph: Driver) -> None:
    assert apply_schema(graph) == apply_schema(graph)
    names = {r["name"] for r in rows(graph, "SHOW CONSTRAINTS YIELD name")}
    assert {"change_order_code", "impact_finding_key", "fastened_joint_key", "pdm_item_id"} <= names
    assert len(changes_schema_statements()) >= 14 and "change_has_target" in changes_check_statements()


def test_publish_writes_the_approved_change_order(graph: Driver) -> None:
    data = order_0002()
    counts = publish_change_data(graph, data)

    assert counts["items"] == 9 and counts["targets"] == 3 and counts["findings"] == 10 and counts["dispositions"] == 5
    assert counts["reviews"] == 3 and counts["revision_attrs"] == 3 and counts["joints"] == 2
    assert counts["work_orders"] == 3 and counts["purchase_order_lines"] == 1 and counts["stock_lots"] == 1
    assert counts["scopes"] == 4                                    # 대상 3 + 진행 중 작업 처분의 71~80
    assert order_counts(graph, "CO-2026-0002") == {"targets": 3, "findings": 10, "dispositions": 5, "reviews": 3}

    co = rows(graph, "MATCH (co:ChangeOrder {code: 'CO-2026-0002'})-[:ISSUED_FROM]->(cr:ChangeRequest) "
                     "RETURN co.status AS status, co.approved_run_id AS run, co.ontology_version AS v, cr.code AS cr")
    assert co == [{"status": "implemented", "run": 2, "v": "0.19.0", "cr": "CR-2026-0002"}]

    # 대상 2(교체): 이전 개정 · 조립품 개정 · 새 품목 · 결과 개정 · 연쇄 개정이 모두 이어진다
    t2 = rows(graph, "MATCH (t:ChangeTarget {target_key: 'CO-2026-0002#2'}) "
                     "RETURN [(t)-[:CHANGES]->(x) | x.pdm_revision_id] AS changes, [(t)-[:IN_PARENT]->(x) | x.pdm_revision_id] AS parent, "
                     "[(t)-[:REPLACES]->(x) | x.pdm_item_id] AS replaces, [(t)-[:RESULTED_IN]->(x) | x.pdm_revision_id] AS result, "
                     "[(t)-[:CASCADES_TO]->(x) | x.pdm_revision_id] AS cascade, [(t)-[:SCOPED_BY]->(s) | s.serial_from] AS serial")
    assert t2 == [{"changes": [3101], "parent": [3003], "replaces": [2105], "result": [3203], "cascade": [3200], "serial": [71]}]

    # 체결부: 판 순서 · 볼트 · 너트 · 와셔
    j = rows(graph, "MATCH (j:FastenedJoint {joint_key: $k}) "
                    "RETURN [(j)-[c:CLAMPS]->(i) | [c.stack_order, i.item_no]] AS clamps, [(j)-[:USES_BOLT]->(i) | i.pdm_item_id] AS bolt, "
                    "[(j)-[:USES_NUT]->(i) | i.pdm_item_id] AS nut, [(j)-[:USES_WASHER]->(i) | i.pdm_item_id] AS washer, j.washers_per_bolt AS per",
            k=JOINT_R01)[0]
    assert sorted(j["clamps"]) == [[1, "BRK-M8-P01"], [2, "BRK-M8-P02"]]
    assert (j["bolt"], j["nut"], j["washer"], j["per"]) == ([2105], [2102], [2103], 1)

    # 영향 발견: 새 분석의 그립 발견이 이전 분석의 것을 대체하고, 외부 사본 · 체결부 · 개정을 가리킨다
    assert count(graph, "MATCH (:ImpactFinding {finding_key: 'CO-2026-0002#2#1'})-[:SUPERSEDES]->(:ImpactFinding {finding_key: 'CO-2026-0002#1#1'}) "
                        "RETURN count(*) AS n") == 1
    kinds = {r["k"]: r["n"] for r in rows(graph, "MATCH (:ImpactFinding)-[:AFFECTS]->(x) RETURN labels(x)[0] AS k, count(*) AS n")}
    assert kinds == {"FastenedJoint": 4, "ItemRevision": 1, "WorkOrder": 3, "PurchaseOrderLine": 1, "StockLot": 1}
    assert count(graph, "MATCH (:ImpactFinding)-[:CAUSED_BY]->(:ChangeTarget) RETURN count(*) AS n") == 3
    # 처분: 영향 하나를 결정하고, 진행 중 작업의 처분은 자기 범위를 가진다
    scoped = rows(graph, "MATCH (d:Disposition {disposition_key: 'CO-2026-0002#2'})-[:SCOPED_BY]->(s) RETURN s.serial_from AS a, s.serial_to AS b")
    assert scoped == [{"a": 71, "b": 80}]
    assert count(graph, "MATCH (:Disposition)-[:DECIDES]->(:ImpactFinding) RETURN count(*) AS n") == 5

    # 외부 사본: 출처와 기준 시각이 그대로, 개정 · 품목에 걸린다
    assert count(graph, "MATCH (w:WorkOrder {source_system: 'fixture'})-[:USES_BOM]->(:ItemRevision {pdm_revision_id: 3000}) WHERE w.as_of IS NOT NULL "
                        "RETURN count(w) AS n") == 3

    # 품목: OPMS 에 등록된 규격품만 :Part 에 붙고, 판 · 모듈 · 체결 세트는 item_no 로 구분한다
    assert count(graph, "MATCH (i:PdmItem)-[:OF_PART]->(:Part) RETURN count(i) AS n") == 5
    unreg = rows(graph, "MATCH (i:PdmItem {opms_registered: false}) RETURN i.item_no AS no ORDER BY no")
    assert [r["no"] for r in unreg] == ["BRK-M8", "BRK-M8-P01", "BRK-M8-P02", "BRK-M8-SET"]
    assert count(graph, "MATCH (i:PdmItem {opms_registered: false})-[:OF_PART]->() RETURN count(*) AS n") == 0
    assert rows(graph, "MATCH (:ProductModel {code: 'BRK-M8'})-[:ROOT_ITEM]->(i) RETURN i.item_no AS no") == [{"no": "BRK-M8"}]


def test_republish_is_idempotent(graph: Driver) -> None:
    data = order_0002()
    publish_change_data(graph, data)
    before = totals(graph)
    publish_change_data(graph, data)
    publish_change_data(graph, order_0002())
    assert totals(graph) == before


def _with_nut_revision(data: dict[str, Any]) -> dict[str, Any]:
    """볼트 도면 지시 데이터에 너트(P-…22) 새 개정 R01 을 더한다(전체 범위라 R00 은 obsolete)."""
    b = data["base"]
    for r in b["revisions"]:
        if r["id"] == 3102:
            r["status"] = "obsolete"
    b["revisions"].append({"id": 3112, "item_id": 2102, "rev": "R01", "rev_seq": 1, "status": "released",
                           "released_at": "2026-11-25T10:00:00+09:00", "change_note": "너트 도면"})
    b["current"] = [c if c["item_id"] != 2102 else {"item_id": 2102, "revision_id": 3112} for c in b["current"]]
    return data


def _fat_order_0003() -> dict[str, Any]:
    """CO-2026-0003 에 대상 · 영향 발견 · 처분(+범위) · 검토를 하나씩 더한 데이터."""
    d = _with_nut_revision(clone(order_0003()))
    co = "CO-2026-0003"
    t = copy.deepcopy(d["targets"][0])
    t.update(target_key=f"{co}#2", target_id=2, item_no="P-00000000022", changes_revision_id=3102, result_revision_id=3112,
             scopes=[{**t["scopes"][0], "scope_key": f"{co}#2"}])
    d["targets"].append(t)
    f = copy.deepcopy(d["findings"][0])
    f.update(finding_key=f"{co}#1#2", finding_id=2, subject_ref="BRK-M8-SET R00 (너트)", affects_revision_id=3003)
    d["findings"].append(f)
    disp = {"disposition_key": f"{co}#1", "disposition_id": 1, "finding_key": f"{co}#1#2", "finding_kind": "bom_usage", "action": "acknowledge",
            "reason": "확인", "decided_by": "lee", "decided_at": "2026-11-23T15:00:00+09:00", "finding_severity": "none",
            "finding_reason_code": "where_used",
            "scope": {"scope_key": f"{co}#d1", "effective_from": None, "effective_to": None, "site": "S1", "lot_nos": None,
                      "serial_from": None, "serial_to": None, "applies": "new", "note": None}}
    d["dispositions"].append(disp)
    d["reviews"].append({"review_key": f"{co}#2", "function": "design", "verdict": "comment", "reviewer": "park", "comment": "참고", "run_id": 1,
                         "reviewed_at": "2026-11-23T16:00:00+09:00"})
    return d


def test_republish_prunes_children_the_order_no_longer_has(graph: Driver) -> None:
    fat = _fat_order_0003()
    # CO-2026-0003 은 CO-2026-0002 가 만든 병행 개정(상판 R01 …)이 있는 제품 위에 올라간다
    publish_change_data(graph, order_0002())
    publish_change_data(graph, fat)
    assert order_counts(graph, "CO-2026-0003") == {"targets": 2, "findings": 2, "dispositions": 1, "reviews": 2}
    scopes_before = count(graph, "MATCH (s:ApplicabilityScope) RETURN count(s) AS n")
    other = order_counts(graph, "CO-2026-0002")

    thin = _with_nut_revision(clone(order_0003()))
    publish_change_data(graph, thin)
    assert order_counts(graph, "CO-2026-0003") == {"targets": 1, "findings": 1, "dispositions": 0, "reviews": 1}
    assert count(graph, "MATCH (t:ChangeTarget {target_key: 'CO-2026-0003#2'}) RETURN count(t) AS n") == 0
    assert count(graph, "MATCH (s:ApplicabilityScope) WHERE s.scope_key IN ['CO-2026-0003#2', 'CO-2026-0003#d1'] RETURN count(s) AS n") == 0
    assert count(graph, "MATCH (s:ApplicabilityScope) RETURN count(s) AS n") == scopes_before - 2      # 지워진 대상 · 처분의 범위만
    assert order_counts(graph, "CO-2026-0002") == other                                                    # 다른 지시는 그대로
    assert count(graph, "MATCH (n) WHERE n.finding_key = 'CO-2026-0003#1#2' OR n.disposition_key = 'CO-2026-0003#1' RETURN count(n) AS n") == 0


@pytest.mark.parametrize(("name", "tamper", "rule"), [
    ("blocked 가 남은 승인 지시", lambda d: d["findings"][1].update(severity="blocked", verdict="no", reason_code="shortfall"), "blocked_not_approvable"),
    ("승인자 없음", lambda d: d["order"].update(approved_by=""), "change_order_approval_recorded"),
    ("검토 서명 없음", lambda d: d["reviews"].clear(), "review_signoff_before_approval"),
    ("처분 없는 affected", lambda d: d["dispositions"].clear(), "disposition_required_for_affected"),
    ("적용 범위 없음", lambda d: d["targets"][0].update(scopes=[]), "scope_required_before_approval"),
])
def test_check_failure_rolls_everything_back(graph: Driver, name: str, tamper: Any, rule: str) -> None:
    data = clone(order_0002())
    tamper(data)
    before = totals(graph)
    with pytest.raises(GraphPublishError) as e:
        publish_change_data(graph, data)
    assert e.value.code == "check_failed", name
    assert rule in {v["rule"] for v in e.value.details}, (name, e.value.details)
    assert totals(graph) == before, "위반이 있으면 쓴 것이 모두 롤백돼야 한다"
    assert count(graph, "MATCH (n) WHERE n:ChangeOrder OR n:PdmItem OR n:ImpactFinding RETURN count(n) AS n") == 0


def test_missing_endpoint_stops_instead_of_silently_skipping(graph: Driver) -> None:
    data = clone(order_0002())
    data["targets"][1]["result_revision_id"] = 999_999                  # base 에 없는 개정
    before = totals(graph)
    with pytest.raises(GraphPublishError) as e:
        publish_change_data(graph, data)
    assert e.value.code == "reference_missing" and "RESULTED_IN" in str(e.value)
    assert totals(graph) == before


def test_standard_item_without_opms_part_is_part_missing(graph: Driver) -> None:
    with graph.session() as session:
        session.run("MATCH (p:Part {part_no: 'P-00000000022'}) DETACH DELETE p").consume()
    before = totals(graph)
    with pytest.raises(GraphPublishError) as e:
        publish_change_data(graph, order_0002())
    assert e.value.code == "part_missing" and e.value.details == ["P-00000000022"]
    assert totals(graph) == before and count(graph, "MATCH (n:PdmItem) RETURN count(n) AS n") == 0


def test_opms_formatted_part_item_still_needs_its_part(graph: Driver) -> None:
    """OPMS 품번 꼴(P-…11자리)인 가공품 · 조립품은 :Part 가 없으면 여전히 part_missing 이다(미등록 예외는 품목 번호 꼴이 다른 것만)."""
    data = base("sc2")
    data["items"][1]["item_no"] = "P-00000000200"
    with pytest.raises(GraphPublishError) as e:
        publish_data(graph, data)
    assert e.value.code == "part_missing" and e.value.details == ["P-00000000200"]


def test_publish_does_not_write_opms_labels(graph: Driver) -> None:
    before = opms_snapshot(graph)
    parts = count(graph, "MATCH (p:Part) RETURN count(p) AS n")
    publish_change_data(graph, order_0002())
    publish_change_data(graph, order_0003())
    assert opms_snapshot(graph) == before                           # :Part 를 포함한 OPMS 노드의 라벨 · 속성이 그대로
    assert count(graph, "MATCH (p:Part) RETURN count(p) AS n") == parts
    # 새 라벨이 OPMS 라벨과 한 노드에 섞이지 않고, :Part 에 PDM 관계가 들어오는 것은 OF_PART(들어오는 쪽)뿐이다
    assert count(graph, "MATCH (n) WHERE any(l IN labels(n) WHERE l IN $o) AND any(l IN labels(n) WHERE l IN ['PdmItem', 'ItemRevision', 'ChangeOrder']) "
                        "RETURN count(n) AS n", o=OPMS_LABELS) == 0
    assert rows(graph, "MATCH (p:Part)<-[r]-() RETURN DISTINCT type(r) AS t") == [{"t": "OF_PART"}]
    assert rows(graph, "MATCH (p:Part)-[r]->(x) WHERE NOT any(l IN labels(x) WHERE l IN $o) RETURN DISTINCT type(r) AS t", o=OPMS_LABELS) == []


def test_two_orders_do_not_delete_each_other(graph: Driver) -> None:
    publish_change_data(graph, order_0002())
    first = order_counts(graph, "CO-2026-0002")
    attrs = count(graph, "MATCH (a:RevisionAttribute) RETURN count(a) AS n")
    publish_change_data(graph, order_0003())
    assert order_counts(graph, "CO-2026-0002") == first
    assert order_counts(graph, "CO-2026-0003") == {"targets": 1, "findings": 1, "dispositions": 0, "reviews": 1}
    assert count(graph, "MATCH (a:RevisionAttribute) RETURN count(a) AS n") == attrs
    assert count(graph, "MATCH (w:WorkOrder) RETURN count(w) AS n") == 3 and count(graph, "MATCH (j:FastenedJoint) RETURN count(j) AS n") == 2
    # 같은 지시를 다시 올려도(순서를 바꿔도) 서로 지우지 않는다
    before = totals(graph)
    publish_change_data(graph, order_0002("all"))      # 저장소의 현재 상태(CO-2026-0003 반영 뒤)로 내보낸 같은 지시
    publish_change_data(graph, order_0003())
    assert totals(graph) == before
    # 볼트 R00 은 전체 범위 지시로 obsolete, 상판 R00 · R01 은 부분 범위 지시로 released 가 함께 있다
    states = {(r["item"], r["rev"]): r["s"] for r in rows(graph, "MATCH (i:PdmItem)-[:HAS_REVISION]->(r) RETURN i.pdm_item_id AS item, r.rev AS rev, r.status AS s")}
    assert states[(2101, "R00")] == "obsolete" and states[(2001, "R00")] == states[(2001, "R01")] == "released"


def test_later_order_alone_fails_until_earlier_parallel_revisions_are_explained(graph: Driver) -> None:
    """병행 개정(상판 R00 · R01 이 함께 released)을 만든 지시가 그래프에 없으면 검사가 막는다 — 승인 순서대로 올려야 한다."""
    with pytest.raises(GraphPublishError) as e:
        publish_change_data(graph, order_0003())
    assert e.value.code == "check_failed" and "released_coexist_needs_partial_scope" in {v["rule"] for v in e.value.details}
    assert count(graph, "MATCH (n:PdmItem) RETURN count(n) AS n") == 0
