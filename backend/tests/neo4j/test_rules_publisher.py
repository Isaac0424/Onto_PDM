"""조립 규칙 발행기 — 일회용 Neo4j 컨테이너에서 돈다 (pytest -m neo4j tests/neo4j/test_rules_publisher.py).

OPMS 가 소유하는 :Class 는 neo4j/test/opms-standin.cypher 가 흉내 낸다. 사용자의 실제 Neo4j 에는 닿지 않는다.
"""

from __future__ import annotations

import copy
import shutil
import subprocess
import time
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from neo4j import Driver, GraphDatabase

from onto_pdm.graph import GraphPublishError, apply_rules_schema, export_rules, publish_rules_data
from onto_pdm.graph.cypher import neo4j_dir, split_statements
from tests.unit.rulebook_fixtures import real_store

pytestmark = pytest.mark.neo4j

IMAGE = "neo4j:5.26.32-community"  # OPMS docker-compose.yml 의 neo4j 와 같은 버전


def _docker(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8")


@pytest.fixture(scope="module")
def bolt_uri() -> Iterator[str]:
    if shutil.which("docker") is None or _docker("info").returncode != 0:
        pytest.skip("Docker 를 쓸 수 없다")
    name = f"onto-pdm-rules-{uuid.uuid4().hex[:8]}"
    started = _docker("run", "-d", "--rm", "--name", name, "-p", "127.0.0.1::7687", "-e", "NEO4J_AUTH=none", IMAGE)
    assert started.returncode == 0, started.stderr
    try:
        port = _docker("port", name, "7687/tcp").stdout.strip().splitlines()[0].rsplit(":", 1)[1]
        uri = f"bolt://127.0.0.1:{port}"
        deadline = time.time() + 150
        while True:
            try:
                with GraphDatabase.driver(uri) as d:
                    d.verify_connectivity()
                break
            except Exception:  # noqa: BLE001 - 아직 뜨는 중
                if time.time() > deadline:
                    raise
                time.sleep(2)
        yield uri
    finally:
        _docker("rm", "-f", name)


@pytest.fixture(scope="module")
def driver(bolt_uri: str) -> Iterator[Driver]:
    with GraphDatabase.driver(bolt_uri) as d:
        yield d


def run_script(driver: Driver, text: str) -> None:
    with driver.session() as session:
        for stmt in split_statements(text):
            session.run(stmt).consume()


@pytest.fixture
def graph(driver: Driver) -> Driver:
    """시험마다 비운 DB + 조립 규칙 스키마 + OPMS 쪽 흉내(:Class)."""
    with driver.session() as session:
        session.run("MATCH (n) DETACH DELETE n").consume()
        for row in session.run("SHOW CONSTRAINTS YIELD name"):
            session.run(f"DROP CONSTRAINT {row['name']} IF EXISTS").consume()
        for row in session.run("SHOW INDEXES YIELD name, type WHERE type <> 'LOOKUP'"):
            session.run(f"DROP INDEX {row['name']} IF EXISTS").consume()
    apply_rules_schema(driver)
    run_script(driver, (neo4j_dir() / "test" / "opms-standin.cypher").read_text(encoding="utf-8"))
    with driver.session() as session:  # 규칙집이 가리키는 분류 중 모사에 없는 것
        for code, parent in (("SocketHeadBolt", "Bolt"),):
            session.run("MERGE (c:Class {code: $c}) WITH c MATCH (p:Class {code: $p}) MERGE (c)-[:SUBCLASS_OF]->(p)", c=code, p=parent).consume()
    return driver


@pytest.fixture
def data() -> dict[str, Any]:
    snap = real_store().snapshot()
    assert snap.state == "ok" and snap.book is not None
    return export_rules(snap.book)


def count(driver: Driver, query: str, **params: Any) -> int:
    with driver.session() as session:
        return int(session.run(query, **params).single()["n"])  # type: ignore[index]


def totals(driver: Driver) -> tuple[int, int]:
    return count(driver, "MATCH (n) RETURN count(n) AS n"), count(driver, "MATCH ()-[r]->() RETURN count(r) AS n")


def opms_snapshot(driver: Driver) -> list[tuple[Any, ...]]:
    with driver.session() as session:
        return [tuple(r) for r in session.run("MATCH (c:Class) RETURN c.code, labels(c), properties(c) ORDER BY c.code")]


# ---------------------------------------------------------------- 시험


def test_rules_schema_apply_is_idempotent(graph: Driver) -> None:
    assert apply_rules_schema(graph) == apply_rules_schema(graph) >= 6


def test_publish_writes_the_rulebook_and_passes_all_checks(graph: Driver, data: dict[str, Any]) -> None:
    counts = publish_rules_data(graph, data)
    assert counts["rules"] == len(data["rules"]) == 23
    assert count(graph, "MATCH (:AssemblyRule) RETURN count(*) AS n") == 23
    assert count(graph, "MATCH (:AssemblyRule)-[:OF_OPERATION]->(:AssemblyOperation) RETURN count(*) AS n") == 23
    assert count(graph, "MATCH (:RuleParameter) RETURN count(*) AS n") == len(data["parameters"])
    assert count(graph, "MATCH (:RuleCaution) RETURN count(*) AS n") == len(data["cautions"])
    # 규칙 → OPMS 분류: 관계선으로만 이어진다
    assert count(graph, "MATCH (:AssemblyRule {rule_id:'AR-FAS-001'})-[:APPLIES_TO_CLASS]->(:Class {code:'Bolt'}) RETURN count(*) AS n") == 1
    # 표의 한 칸을 값으로 읽을 수 있다
    assert count(graph, "MATCH (:AssemblyRule {rule_id:'AR-FAS-001'})-[:HAS_PARAMETER]->(p:RuleParameter {row_key:'HCR-12A', name:'torque_nm', value_num: 140.0, confirmed: true}) RETURN count(p) AS n") == 1


def test_publish_is_idempotent(graph: Driver, data: dict[str, Any]) -> None:
    publish_rules_data(graph, data)
    first = totals(graph)
    publish_rules_data(graph, copy.deepcopy(data))
    assert totals(graph) == first


def test_publish_never_touches_opms_nodes(graph: Driver, data: dict[str, Any]) -> None:
    before = opms_snapshot(graph)
    publish_rules_data(graph, data)
    assert opms_snapshot(graph) == before
    assert count(graph, "MATCH (c:Class) WHERE c:AssemblyRule OR c.rule_id IS NOT NULL RETURN count(c) AS n") == 0


def test_inherited_classes_are_reachable_through_opms_hierarchy(graph: Driver, data: dict[str, Any]) -> None:
    """Bolt 에 건 규칙은 SUBCLASS_OF 를 따라 올라가면 HexBolt 에도 적용된다 (상속은 OPMS 계층을 읽어서 계산한다)."""
    publish_rules_data(graph, data)
    n = count(graph, "MATCH (r:AssemblyRule)-[:APPLIES_TO_CLASS]->(:Class)<-[:SUBCLASS_OF*0..]-(:Class {code:'HexBolt'}) RETURN count(DISTINCT r) AS n")
    assert n >= 1


def test_republish_prunes_what_the_rulebook_dropped(graph: Driver, data: dict[str, Any]) -> None:
    publish_rules_data(graph, data)
    smaller = copy.deepcopy(data)
    gone = smaller["rules"].pop()["rule_id"]
    smaller["parameters"] = [p for p in smaller["parameters"] if p["rule_id"] != gone]
    smaller["cautions"] = [c for c in smaller["cautions"] if c["rule_id"] != gone]
    smaller["applies"] = [a for a in smaller["applies"] if a["rule_id"] != gone]
    smaller["requires"] = [a for a in smaller["requires"] if a["rule_id"] != gone]
    publish_rules_data(graph, smaller)
    assert count(graph, "MATCH (r:AssemblyRule {rule_id:$id}) RETURN count(r) AS n", id=gone) == 0
    assert count(graph, "MATCH (p:RuleParameter) WHERE p.param_key STARTS WITH $id RETURN count(p) AS n", id=gone + "|") == 0
    assert count(graph, "MATCH (r:AssemblyRule) RETURN count(r) AS n") == 22


def test_missing_class_stops_before_writing_anything(graph: Driver, data: dict[str, Any]) -> None:
    bad = copy.deepcopy(data)
    bad["applies"].append({"rule_id": bad["rules"][0]["rule_id"], "class_code": "NoSuchClass"})
    before = totals(graph)
    with pytest.raises(GraphPublishError) as e:
        publish_rules_data(graph, bad)
    assert e.value.code == "class_missing" and "NoSuchClass" in str(e.value)
    assert totals(graph) == before


def test_invented_value_is_rejected_and_rolled_back(graph: Driver, data: dict[str, Any]) -> None:
    """근거 없는(unknown) 값에 숫자를 넣으면 검사에 걸려 아무것도 남지 않는다."""
    bad = copy.deepcopy(data)
    victim = next(p for p in bad["parameters"] if p["source"] == "unknown")
    victim["value_num"] = 12.0
    before = totals(graph)
    with pytest.raises(GraphPublishError) as e:
        publish_rules_data(graph, bad)
    assert e.value.code == "check_failed"
    assert any(v["rule"] == "param_unknown_is_empty" for v in e.value.details)
    assert totals(graph) == before


def test_confirmed_estimate_is_rejected(graph: Driver, data: dict[str, Any]) -> None:
    """추정값(estimated)은 사용설명서 값이어도 확정(confirmed)으로 나갈 수 없다."""
    bad = copy.deepcopy(data)
    victim = next(p for p in bad["parameters"] if p["source"] == "manual" and p["value_num"] is not None)
    victim["estimated"] = True
    victim["confirmed"] = True
    with pytest.raises(GraphPublishError) as e:
        publish_rules_data(graph, bad)
    assert any(v["rule"] == "param_confirmed_needs_manual" for v in e.value.details)
    assert count(graph, "MATCH (n:AssemblyRule) RETURN count(n) AS n") == 0


def test_rule_without_operation_is_rejected(graph: Driver, data: dict[str, Any]) -> None:
    bad = copy.deepcopy(data)
    bad["rules"][0]["operation_code"] = "NoSuchOperation"
    with pytest.raises(GraphPublishError) as e:
        publish_rules_data(graph, bad)
    assert any(v["rule"] == "rule_one_operation" for v in e.value.details)
