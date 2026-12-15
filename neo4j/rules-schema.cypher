// =====================================================================
// Onto PDM — 조립 규칙 라벨의 Neo4j(LPG) 스키마. Neo4j 5.26 Community.
//   설계: docs/assembly-rule-ontology.md · docs/neo4j-lpg-design.md
//   neo4j/schema.cypher 다음에 실행한다. 모두 IF NOT EXISTS 라 여러 번 실행해도 된다.
//
// 규칙
//   * 여기 있는 라벨은 PDM 이 소유한다 (AssemblyRule · AssemblyOperation · AssemblyTool · RuleParameter · RuleCaution).
//     OPMS 의 :Rule(검증 규칙)과 이름이 겹치지 않게 일부러 다르게 지었다. OPMS 라벨(:Class :Part …)에는 라벨도 속성도 달지 않는다.
//   * OPMS 와는 관계선으로만 잇는다: (:AssemblyRule)-[:APPLIES_TO_CLASS]->(:Class {code}).  :Class 는 읽기만 한다.
//   * 정본은 rules/*.yaml 이다. 그래프는 발행본이다(onto-pdm graph publish-rules, MERGE 멱등).
//   * Community 는 고유 제약만 있다. 존재 · 값 규칙은 neo4j/rules-checks.cypher 가 검사한다.
// =====================================================================

// 조립 규칙: AR-FAS-001 …
CREATE CONSTRAINT assembly_rule_id IF NOT EXISTS
  FOR (n:AssemblyRule) REQUIRE n.rule_id IS UNIQUE;

// 작업(공정) 종류: BoltFastening …
CREATE CONSTRAINT assembly_operation_code IF NOT EXISTS
  FOR (n:AssemblyOperation) REQUIRE n.code IS UNIQUE;

// 공구: TL-TORQUE …
CREATE CONSTRAINT assembly_tool_id IF NOT EXISTS
  FOR (n:AssemblyTool) REQUIRE n.tool_id IS UNIQUE;

// 규칙이 내놓는 값: '<rule_id>|<row_key>|<name>' (표(lookup)의 행이 없으면 row_key 는 빈 문자열)
CREATE CONSTRAINT rule_parameter_key IF NOT EXISTS
  FOR (n:RuleParameter) REQUIRE n.param_key IS UNIQUE;

// 주의사항: '<rule_id>|<seq>'
CREATE CONSTRAINT rule_caution_key IF NOT EXISTS
  FOR (n:RuleCaution) REQUIRE n.caution_key IS UNIQUE;

CREATE INDEX assembly_rule_operation IF NOT EXISTS
  FOR (n:AssemblyRule) ON (n.operation_code);
