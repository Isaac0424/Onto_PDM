"""승인 → 내보내기(A) → 올리기(B) 를 이어서 본다 (pytest -m neo4j tests/neo4j/test_changes_pipeline.py).

두 쪽을 따로 시험하면 계약의 어긋남(키 이름 · 개정 id · 체결부 위치)이 안 보인다. 여기서는 서비스로 승인까지 간 SC-2 · SC-3 을
`export_change_publication` 이 만든 그대로 일회용 Neo4j 에 올린다. 사용자의 실제 Neo4j 에는 닿지 않는다.
"""

from __future__ import annotations

from typing import Any

import pytest
from neo4j import Driver

from onto_pdm.graph import GraphPublishError, apply_schema
from onto_pdm.graph.change_export import export_change_publication
from onto_pdm.graph.changes_publisher import publish_change_data
from onto_pdm.graph.cypher import neo4j_dir, split_statements
from tests.unit.test_changes_export import _approve_sc2, _approve_sc3

pytestmark = pytest.mark.neo4j

OPMS_LABELS = ["Class", "Property", "Scheme", "Concept", "Term", "Rule", "OntologyVersion", "Part",
               "Supplier", "SupplierPart", "SourceDoc", "Sequence", "PartReservation", "DedupeLock"]


def _run_script(driver: Driver, text: str) -> None:
    with driver.session() as session:
        for stmt in split_statements(text):
            session.run(stmt).consume()


def _rows(driver: Driver, query: str, **params: Any) -> list[dict[str, Any]]:
    with driver.session() as session:
        return [dict(r) for r in session.run(query, **params)]


def _n(driver: Driver, query: str, **params: Any) -> int:
    return int(_rows(driver, query, **params)[0]["n"])


def _totals(driver: Driver) -> tuple[int, int]:
    return _n(driver, "MATCH (n) RETURN count(n) AS n"), _n(driver, "MATCH ()-[r]->() RETURN count(r) AS n")


@pytest.fixture
def graph(driver: Driver) -> Driver:
    with driver.session() as session:
        session.run("MATCH (n) DETACH DELETE n").consume()
        for row in session.run("SHOW CONSTRAINTS YIELD name"):
            session.run(f"DROP CONSTRAINT {row['name']} IF EXISTS").consume()
        for row in session.run("SHOW INDEXES YIELD name, type WHERE type <> 'LOOKUP'"):
            session.run(f"DROP INDEX {row['name']} IF EXISTS").consume()
    apply_schema(driver)
    for name in ("opms-standin.cypher", "changes-opms-standin.cypher"):
        _run_script(driver, (neo4j_dir() / "test" / name).read_text(encoding="utf-8"))
    return driver


def test_sc2_exported_as_is_is_published_and_idempotent(graph: Driver) -> None:
    world, co = _approve_sc2()
    data = export_change_publication(world.pdm, world.changes, co)
    opms_before = _n(graph, "MATCH (n) WHERE any(l IN labels(n) WHERE l IN $l) RETURN count(n) AS n", l=OPMS_LABELS)

    counts = publish_change_data(graph, data)
    assert counts["targets"] == len(data["targets"]) and counts["findings"] == len(data["findings"])
    assert _n(graph, "MATCH (:ChangeOrder {code: $c})-[:HAS_TARGET]->(t) RETURN count(t) AS n", c=co) == len(data["targets"])
    assert _n(graph, "MATCH (:ChangeOrder {code: $c})-[:HAS_FINDING]->(f) RETURN count(f) AS n", c=co) == len(data["findings"])
    # 승인된 분석(2차)의 그립 발견이 1차(blocked)를 대체한다 — 이력은 남는다
    assert _n(graph, "MATCH (:ImpactFinding {severity: 'none'})-[:SUPERSEDES]->(:ImpactFinding {severity: 'blocked'}) RETURN count(*) AS n") == 1
    # 일련번호 71 이후라는 범위가 그래프에 그대로 있다
    assert _n(graph, "MATCH (:ChangeTarget)-[:SCOPED_BY]->(s:ApplicabilityScope {serial_from: 71}) RETURN count(s) AS n") >= 1
    # OPMS 가 소유한 노드는 하나도 늘거나 줄지 않았다
    assert _n(graph, "MATCH (n) WHERE any(l IN labels(n) WHERE l IN $l) RETURN count(n) AS n", l=OPMS_LABELS) == opms_before

    first = _totals(graph)
    publish_change_data(graph, export_change_publication(world.pdm, world.changes, co))
    assert _totals(graph) == first          # 같은 승인본을 다시 올려도 개수가 같다


def test_sc2_then_sc3_in_approval_order(graph: Driver) -> None:
    """SC-3 은 같은 볼트의 새 개정이다. 두 지시를 승인 순서대로 올려도 서로 지우지 않는다."""
    world2, co2 = _approve_sc2()
    publish_change_data(graph, export_change_publication(world2.pdm, world2.changes, co2))
    before = _n(graph, "MATCH (:ChangeOrder {code: $c})-[:HAS_FINDING]->(f) RETURN count(f) AS n", c=co2)

    world3, co3 = _approve_sc3()
    publish_change_data(graph, export_change_publication(world3.pdm, world3.changes, co3))
    assert _n(graph, "MATCH (:ChangeOrder {code: $c})-[:HAS_FINDING]->(f) RETURN count(f) AS n", c=co2) == before
    assert _n(graph, "MATCH (c:ChangeOrder) RETURN count(c) AS n") >= 1


def test_unapproved_order_is_never_exported() -> None:
    from tests.unit.changes_api_helpers import make_world

    world = make_world("sc2")
    with pytest.raises(ValueError):
        export_change_publication(world.pdm, world.changes, "CO-2026-0002")


def test_exported_data_that_violates_a_check_rolls_back(graph: Driver) -> None:
    world, co = _approve_sc2()
    data = export_change_publication(world.pdm, world.changes, co)
    data["order"] = {**data["order"], "approved_by": ""}      # 승인 정보가 빈 지시는 그래프에 들어갈 수 없다
    with pytest.raises(GraphPublishError):
        publish_change_data(graph, data)
    assert _n(graph, "MATCH (c:ChangeOrder) RETURN count(c) AS n") == 0
