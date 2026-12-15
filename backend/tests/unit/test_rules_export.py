"""조립 규칙 → Neo4j 행 변환(graph/rules_export.py). DB 없이 도는 시험 — 그래프에 실제로 쓰는 시험은 tests/neo4j/test_rules_publisher.py."""

from __future__ import annotations

from typing import Any

from onto_pdm.graph import export_rules
from onto_pdm.graph.cypher import named_blocks, neo4j_dir, split_statements
from onto_pdm.graph.rules_export import VOCAB_VERSION
from tests.unit.rulebook_fixtures import real_store


def _data() -> dict[str, Any]:
    snap = real_store().snapshot()
    assert snap.state == "ok" and snap.book is not None
    return export_rules(snap.book)


def test_every_rule_becomes_one_node_with_vocab_version() -> None:
    d = _data()
    ids = [r["rule_id"] for r in d["rules"]]
    assert len(ids) == len(set(ids)) == 23
    assert {r["vocab_version"] for r in d["rules"]} == {VOCAB_VERSION}
    assert {r["scope"] for r in d["rules"]} <= {"part", "role", "product"}


def test_keys_are_unique_and_children_point_at_existing_rules() -> None:
    d = _data()
    rule_ids = {r["rule_id"] for r in d["rules"]}
    for key in ("param_key", "caution_key"):
        rows = d["parameters"] if key == "param_key" else d["cautions"]
        keys = [x[key] for x in rows]
        assert len(keys) == len(set(keys)), key
        assert {x["rule_id"] for x in rows} <= rule_ids
    assert {r["operation_code"] for r in d["rules"]} <= {o["code"] for o in d["operations"]}
    assert {x["tool_id"] for x in d["requires"]} <= {t["tool_id"] for t in d["tools"]}


def test_unknown_values_stay_empty_and_keep_their_gap() -> None:
    """값을 지어내지 않는다: unknown 은 값 없이 gap_id 와 함께 나간다."""
    unknown = [p for p in _data()["parameters"] if p["source"] == "unknown"]
    assert unknown, "rules/ 에 근거 없는 값이 하나도 없다면 이 시험의 전제가 바뀐 것이다"
    for p in unknown:
        assert p["value_num"] is None and p["value_text"] is None, p["param_key"]
        assert p["gap_id"], p["param_key"]
        assert p["confirmed"] is False


def test_confirmed_only_for_manual_values_with_a_reference() -> None:
    for p in _data()["parameters"]:
        if p["confirmed"]:
            assert p["source"] == "manual" and not p["estimated"], p["param_key"]
            assert p["value_num"] is not None or p["value_text"] is not None
            assert p["ref_labels"], p["param_key"]


def test_lookup_rows_become_parameters_with_a_row_key() -> None:
    rows = [p for p in _data()["parameters"] if p["rule_id"] == "AR-FAS-001" and p["row_key"]]
    keys = {p["row_key"] for p in rows}
    assert {"HCR-3A", "HCR-5A", "HCR-12A"} <= keys
    torque = next(p for p in rows if p["row_key"] == "HCR-12A" and p["name"] == "torque_nm")
    assert torque["value_num"] == 140.0 and torque["confirmed"] is True and torque["param_key"] == "AR-FAS-001|HCR-12A|torque_nm"


def test_numbers_and_text_split_into_the_right_property() -> None:
    params = {p["param_key"]: p for p in _data()["parameters"]}
    qty = params["AR-FAS-001||quantity"]
    assert qty["value_num"] == 4.0 and qty["value_text"] is None
    text = params["AR-FAS-001||torque_policy"]
    assert text["value_num"] is None and isinstance(text["value_text"], str)


def test_class_links_use_only_declared_classes() -> None:
    d = _data()
    assert {a["class_code"] for a in d["applies"]} >= {"Bolt"}
    assert all(set(a) == {"rule_id", "class_code"} for a in d["applies"])


def test_cypher_files_parse_into_statements_and_named_checks() -> None:
    schema = split_statements((neo4j_dir() / "rules-schema.cypher").read_text(encoding="utf-8"))
    assert len(schema) >= 6 and all(s.startswith("CREATE") for s in schema)
    checks = named_blocks((neo4j_dir() / "rules-checks.cypher").read_text(encoding="utf-8"))
    assert {"rule_one_operation", "param_unknown_is_empty", "param_confirmed_needs_manual", "owner_opms_untouched"} <= set(checks)
    for name, q in checks.items():
        assert f"'{name}' AS rule" in q, name  # 검사 이름 = 위반 행의 rule 값
