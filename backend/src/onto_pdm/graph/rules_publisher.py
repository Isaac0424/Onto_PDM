"""조립 규칙을 Neo4j 에 발행한다 (docs/assembly-rule-ontology.md).

- **MERGE 멱등**: 같은 규칙집을 다시 발행해도 노드 · 관계 수가 같다. 규칙집에서 사라진 규칙 · 값 · 주의사항 · 공구 · 작업 종류는 그래프에서도 지운다(정본은 rules/*.yaml).
- **한 트랜잭션**: 쓰기와 neo4j/rules-checks.cypher 의 검사가 같은 트랜잭션이다. 위반이 한 줄이라도 나오면 롤백한다.
- **OPMS 는 읽기만**: :Class 는 만들지 않는다. 규칙이 가리키는 분류가 OPMS 에 없으면 아무것도 쓰기 전에 `class_missing` 으로 멈춘다.
  지우는 것은 PDM 소유 라벨(AssemblyRule · AssemblyOperation · AssemblyTool · RuleParameter · RuleCaution)뿐이다.
"""

from __future__ import annotations

from typing import Any

from neo4j import Driver, ManagedTransaction

from onto_pdm.graph.cypher import named_blocks, neo4j_dir, split_statements
from onto_pdm.graph.publisher import GraphPublishError


def rules_schema_statements() -> list[str]:
    return split_statements((neo4j_dir() / "rules-schema.cypher").read_text(encoding="utf-8"))


def rules_check_statements() -> dict[str, str]:
    return named_blocks((neo4j_dir() / "rules-checks.cypher").read_text(encoding="utf-8"))


def apply_rules_schema(driver: Driver) -> int:
    """neo4j/rules-schema.cypher 를 문장마다 자동 커밋으로 적용한다 (IF NOT EXISTS). 적용한 문장 수를 돌려준다."""
    statements = rules_schema_statements()
    with driver.session() as session:
        for stmt in statements:
            session.run(stmt).consume()
    return len(statements)


MISSING_CLASSES = """
UNWIND $codes AS code
OPTIONAL MATCH (c:Class {code: code})
WITH code, c WHERE c IS NULL
RETURN code
"""

UPSERT_OPERATIONS = """
UNWIND $operations AS row
MERGE (o:AssemblyOperation {code: row.code})
  SET o.label_ko = row.label_ko, o.label_en = row.label_en, o.definition = row.definition,
      o.parent_code = row.parent_code, o.opms_code = row.opms_code, o.source = row.source
RETURN count(o) AS n
"""

# 계층은 통째로 다시 건다 (부모가 바뀌면 옛 관계가 남지 않게)
DROP_OPERATION_PARENTS = "MATCH (:AssemblyOperation)-[l:SUBOPERATION_OF]->(:AssemblyOperation) DELETE l"

LINK_OPERATION_PARENTS = """
UNWIND $operations AS row
WITH row WHERE row.parent_code IS NOT NULL
MATCH (o:AssemblyOperation {code: row.code}), (p:AssemblyOperation {code: row.parent_code})
MERGE (o)-[:SUBOPERATION_OF]->(p)
RETURN count(o) AS n
"""

UPSERT_TOOLS = """
UNWIND $tools AS row
MERGE (t:AssemblyTool {tool_id: row.tool_id})
  SET t.name_ko = row.name_ko, t.need_text = row.need_text, t.note = row.note
RETURN count(t) AS n
"""

UPSERT_RULES = """
UNWIND $rules AS row
MERGE (r:AssemblyRule {rule_id: row.rule_id})
  SET r.name = row.name, r.operation_code = row.operation_code, r.scope = row.scope, r.review_status = row.review_status,
      r.role = row.role, r.role_label = row.role_label, r.models = row.models, r.proposed_classes = row.proposed_classes,
      r.where_json = row.where_json, r.note = row.note, r.applies_source = row.applies_source,
      r.gap_ids = row.gap_ids, r.vocab_version = row.vocab_version
WITH r, row
MATCH (o:AssemblyOperation {code: row.operation_code})
OPTIONAL MATCH (r)-[old:OF_OPERATION]->(x:AssemblyOperation) WHERE x <> o
DELETE old
MERGE (r)-[:OF_OPERATION]->(o)
RETURN count(r) AS n
"""

# 규칙의 분류 · 공구 연결은 통째로 다시 건다
DROP_RULE_LINKS = """
UNWIND $rule_ids AS id
MATCH (:AssemblyRule {rule_id: id})-[l:APPLIES_TO_CLASS|REQUIRES_TOOL]->()
DELETE l
"""

LINK_CLASSES = """
UNWIND $applies AS row
MATCH (r:AssemblyRule {rule_id: row.rule_id}), (c:Class {code: row.class_code})
MERGE (r)-[:APPLIES_TO_CLASS]->(c)
RETURN count(r) AS n
"""

LINK_TOOLS = """
UNWIND $requires AS row
MATCH (r:AssemblyRule {rule_id: row.rule_id}), (t:AssemblyTool {tool_id: row.tool_id})
MERGE (r)-[:REQUIRES_TOOL]->(t)
RETURN count(r) AS n
"""

UPSERT_PARAMETERS = """
UNWIND $param_rows AS row
MATCH (r:AssemblyRule {rule_id: row.rule_id})
MERGE (p:RuleParameter {param_key: row.param_key})
  SET p.name = row.name, p.row_key = row.row_key, p.value_num = row.value_num, p.value_text = row.value_text,
      p.unit = row.unit, p.condition = row.condition, p.source = row.source, p.confirmed = row.confirmed,
      p.estimated = row.estimated, p.approval_required = row.approval_required, p.gap_id = row.gap_id,
      p.ref_labels = row.ref_labels
MERGE (r)-[:HAS_PARAMETER]->(p)
RETURN count(p) AS n
"""

UPSERT_CAUTIONS = """
UNWIND $cautions AS row
MATCH (r:AssemblyRule {rule_id: row.rule_id})
MERGE (c:RuleCaution {caution_key: row.caution_key})
  SET c.seq = row.seq, c.level = row.level, c.text = row.text, c.level_note = row.level_note, c.source = row.source,
      c.confirmed = row.confirmed, c.estimated = row.estimated, c.approval_required = row.approval_required,
      c.gap_id = row.gap_id, c.ref_labels = row.ref_labels
MERGE (r)-[:HAS_CAUTION]->(c)
RETURN count(c) AS n
"""

# 규칙집에서 사라진 것을 지운다 (PDM 소유 라벨만)
PRUNE_RULES = """
MATCH (r:AssemblyRule) WHERE NOT r.rule_id IN $rule_ids
OPTIONAL MATCH (r)-[:HAS_PARAMETER]->(p:RuleParameter)
OPTIONAL MATCH (r)-[:HAS_CAUTION]->(c:RuleCaution)
DETACH DELETE p, c, r
"""
PRUNE_PARAMETERS = "MATCH (p:RuleParameter) WHERE NOT p.param_key IN $param_keys DETACH DELETE p"
PRUNE_CAUTIONS = "MATCH (c:RuleCaution) WHERE NOT c.caution_key IN $caution_keys DETACH DELETE c"
PRUNE_TOOLS = "MATCH (t:AssemblyTool) WHERE NOT t.tool_id IN $tool_ids DETACH DELETE t"
PRUNE_OPERATIONS = "MATCH (o:AssemblyOperation) WHERE NOT o.code IN $codes DETACH DELETE o"


def _n(tx: ManagedTransaction, query: str, **params: Any) -> int:
    record = tx.run(query, **params).single()
    return int(record["n"]) if record else 0


def _publish(tx: ManagedTransaction, data: dict[str, Any]) -> dict[str, int]:
    codes = sorted({a["class_code"] for a in data["applies"]})
    missing = [r["code"] for r in tx.run(MISSING_CLASSES, codes=codes)]
    if missing:  # 아무것도 쓰기 전에 멈춘다: :Class 는 OPMS 가 소유한다
        raise GraphPublishError("class_missing", f"OPMS 에 없는 분류를 가리키는 규칙이 있습니다: {', '.join(missing)}", missing)

    rule_ids = [r["rule_id"] for r in data["rules"]]
    tx.run(PRUNE_RULES, rule_ids=rule_ids).consume()

    counts = {"operations": _n(tx, UPSERT_OPERATIONS, operations=data["operations"])}
    tx.run(DROP_OPERATION_PARENTS).consume()
    counts["operation_links"] = _n(tx, LINK_OPERATION_PARENTS, operations=data["operations"])
    counts["tools"] = _n(tx, UPSERT_TOOLS, tools=data["tools"])
    counts["rules"] = _n(tx, UPSERT_RULES, rules=data["rules"])
    tx.run(DROP_RULE_LINKS, rule_ids=rule_ids).consume()
    counts["class_links"] = _n(tx, LINK_CLASSES, applies=data["applies"])
    counts["tool_links"] = _n(tx, LINK_TOOLS, requires=data["requires"])
    counts["parameters"] = _n(tx, UPSERT_PARAMETERS, param_rows=data["parameters"])
    counts["cautions"] = _n(tx, UPSERT_CAUTIONS, cautions=data["cautions"])
    tx.run(PRUNE_PARAMETERS, param_keys=[p["param_key"] for p in data["parameters"]]).consume()
    tx.run(PRUNE_CAUTIONS, caution_keys=[c["caution_key"] for c in data["cautions"]]).consume()
    tx.run(PRUNE_TOOLS, tool_ids=[t["tool_id"] for t in data["tools"]]).consume()
    tx.run(PRUNE_OPERATIONS, codes=[o["code"] for o in data["operations"]]).consume()

    # 같은 트랜잭션에서 검사한다: 위반이 하나라도 있으면 예외 → 롤백
    violations: list[dict[str, str]] = []
    for query in rules_check_statements().values():
        for row in tx.run(query):
            violations.append({"rule": row["rule"], "subject": row["subject"], "message": row["message"]})
    if violations:
        head = "; ".join(f'{v["rule"]}({v["subject"]})' for v in violations[:5])
        raise GraphPublishError("check_failed", f"데이터 검사 위반 {len(violations)}건: {head}", violations)
    return counts


def publish_rules_data(driver: Driver, data: dict[str, Any]) -> dict[str, int]:
    """export_rules() 가 만든 데이터를 한 트랜잭션으로 발행한다. 실패하면 아무것도 남지 않는다."""
    with driver.session() as session:
        return session.execute_write(_publish, data)
