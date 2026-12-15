// =====================================================================
// 조립 규칙 데이터 검사 — docs/assembly-rule-ontology.md 의 '지키는 규칙'을 Cypher 로 옮긴 것.
//   검사마다 위반을 한 줄씩 (rule, subject, message) 로 돌려준다. 결과가 없으면 통과다.
//   발행기(onto_pdm.graph.rules_publisher)는 규칙을 쓴 같은 트랜잭션에서 이 파일을 돌리고, 한 줄이라도 나오면 롤백한다.
//   "// @이름" 줄이 검사 하나의 시작이다 (neo4j/checks.cypher 와 같은 표지).
//
//   null 안전: 속성이 없거나 타입이 다르면 비교가 null 이 되어 WHERE 에서 빠진다. 그래서 '맞아야 한다'는
//   NOT coalesce(x, false) 로 쓴다.
//   값 출처 등급: manual(사용설명서) · standard(공개 표준 참고값) · cad(CAD 에서 도출) · unknown(근거 없음).
// =====================================================================

// 규칙은 작업 종류가 정확히 하나
// @rule_one_operation
MATCH (r:AssemblyRule)
WHERE COUNT { (r)-[:OF_OPERATION]->(:AssemblyOperation) } <> 1
RETURN 'rule_one_operation' AS rule, r.rule_id AS subject, '조립 규칙은 작업 종류(OF_OPERATION)가 정확히 하나여야 한다' AS message;

// 대상 범위(scope)는 열거값이고, 범위에 맞는 대상이 있어야 한다
// @rule_scope_target
MATCH (r:AssemblyRule)
WHERE NOT coalesce(r.scope IN ['part', 'role', 'product'], false)
   OR ( r.scope = 'part' AND COUNT { (r)-[:APPLIES_TO_CLASS]->(:Class) } = 0 AND size(coalesce(r.proposed_classes, [])) = 0 )
   OR ( r.scope = 'role' AND NOT coalesce(trim(r.role) <> '', false) )
RETURN 'rule_scope_target' AS rule, r.rule_id AS subject, 'scope 는 part · role · product, part 는 분류(APPLIES_TO_CLASS 또는 proposed_classes), role 은 role 이 있어야 한다' AS message;

// 분류 연결은 OPMS 의 :Class 로만 간다
// @rule_class_target_is_class
MATCH (r:AssemblyRule)-[:APPLIES_TO_CLASS]->(x)
WHERE NOT x:Class
RETURN 'rule_class_target_is_class' AS rule, r.rule_id AS subject, 'APPLIES_TO_CLASS 의 끝은 OPMS 의 :Class 여야 한다' AS message;

// 검토 상태가 있어야 한다 (사람이 검토하기 전에는 unreviewed 로 남는다)
// @rule_review_status
MATCH (r:AssemblyRule)
WHERE NOT coalesce(trim(r.review_status) <> '', false)
RETURN 'rule_review_status' AS rule, r.rule_id AS subject, '조립 규칙에는 review_status 가 있어야 한다' AS message;

// 값(RuleParameter)은 출처 등급이 열거값이고 규칙에 속한다
// @param_source_valid
MATCH (p:RuleParameter)
WHERE NOT coalesce(p.source IN ['manual', 'standard', 'cad', 'unknown'], false)
   OR COUNT { (:AssemblyRule)-[:HAS_PARAMETER]->(p) } <> 1
RETURN 'param_source_valid' AS rule, coalesce(p.param_key, '(key 없음)') AS subject, '값은 한 규칙에 속하고 source 는 manual · standard · cad · unknown' AS message;

// 근거 없는 값(unknown)은 비어 있어야 하고 작성이 필요한 공백 번호(gap_id)가 있어야 한다 — 값을 지어내지 않는다
// @param_unknown_is_empty
MATCH (p:RuleParameter)
WHERE p.source = 'unknown'
  AND ( p.value_num IS NOT NULL OR p.value_text IS NOT NULL OR NOT coalesce(trim(p.gap_id) <> '', false) )
RETURN 'param_unknown_is_empty' AS rule, p.param_key AS subject, 'source 가 unknown 인 값은 비어 있고(value 없음) gap_id 가 있어야 한다' AS message;

// 확정값(confirmed)은 사용설명서 근거 · 추정 아님 · 값 있음 — 이 셋이 아니면 확정값처럼 보이면 안 된다
// @param_confirmed_needs_manual
MATCH (p:RuleParameter)
WHERE coalesce(p.confirmed, false)
  AND ( p.source <> 'manual' OR coalesce(p.estimated, false) OR (p.value_num IS NULL AND p.value_text IS NULL) )
RETURN 'param_confirmed_needs_manual' AS rule, p.param_key AS subject, 'confirmed 는 source=manual · 추정 아님 · 값 있음일 때만 true 다' AS message;

// 사용설명서 값은 근거 위치(ref_labels)가 있어야 한다
// @param_manual_has_ref
MATCH (p:RuleParameter)
WHERE p.source = 'manual' AND size(coalesce(p.ref_labels, [])) = 0
RETURN 'param_manual_has_ref' AS rule, p.param_key AS subject, 'source 가 manual 인 값은 근거 위치(ref_labels)가 있어야 한다' AS message;

// 주의사항은 한 규칙에 속하고 수준 · 문구가 있다
// @caution_valid
MATCH (c:RuleCaution)
WHERE COUNT { (:AssemblyRule)-[:HAS_CAUTION]->(c) } <> 1
   OR NOT coalesce(trim(c.level) <> '', false)
   OR NOT coalesce(trim(c.text) <> '', false)
RETURN 'caution_valid' AS rule, coalesce(c.caution_key, '(key 없음)') AS subject, '주의사항은 한 규칙에 속하고 level · text 가 있어야 한다' AS message;

// 공구 연결은 공구 노드로만 간다 (규칙이 참조한 공구는 모두 정의돼 있어야 한다)
// @tool_target
MATCH (r:AssemblyRule)-[:REQUIRES_TOOL]->(x)
WHERE NOT x:AssemblyTool
RETURN 'tool_target' AS rule, r.rule_id AS subject, 'REQUIRES_TOOL 의 끝은 :AssemblyTool 이어야 한다' AS message;

// 작업 종류 계층에 순환이 없다
// @operation_no_cycle
MATCH (o:AssemblyOperation)-[:SUBOPERATION_OF]->+(o)
RETURN DISTINCT 'operation_no_cycle' AS rule, o.code AS subject, '작업 종류 계층(SUBOPERATION_OF)에 순환이 있다' AS message;

// 소유 구분: PDM 의 조립 규칙 속성을 OPMS 라벨에 쓰지 않았다
// @owner_opms_untouched
MATCH (c:Class)
WHERE c.rule_id IS NOT NULL OR c.operation_code IS NOT NULL OR c.review_status IS NOT NULL
   OR c:AssemblyRule OR c:AssemblyOperation OR c:AssemblyTool OR c:RuleParameter OR c:RuleCaution
RETURN 'owner_opms_untouched' AS rule, coalesce(c.code, '(code 없음)') AS subject, 'OPMS 의 :Class 에 PDM 의 조립 규칙 라벨 · 속성을 달면 안 된다' AS message;
