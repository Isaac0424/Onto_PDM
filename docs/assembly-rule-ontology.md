# 조립 규칙 온톨로지 (`:AssemblyRule` 어휘 v1)

- 상태: **설계(2026-11-12)**. 구현은 [neo4j/rules-schema.cypher](../neo4j/rules-schema.cypher) · [neo4j/rules-checks.cypher](../neo4j/rules-checks.cypher) · `backend/src/onto_pdm/graph/rules_publisher.py` · `onto-pdm graph publish-rules`.
- 관련: [neo4j-lpg-design.md](neo4j-lpg-design.md)(같은 Neo4j를 쓰는 원칙 · 소유 라벨) · [assembly-rules-spec.md](assembly-rules-spec.md)(규칙의 내용 · 형식) · [opms-request-assembly-rule-vocab.md](opms-request-assembly-rule-vocab.md)(OPMS에 보내는 요청서 초안)

## 1. 무엇을 하는가

지금 조립 규칙(`rules/*.yaml`: 규칙 23 · 작업표준 10 · 공백 19)은 백엔드가 파일에서 **읽기만** 하고, 웹이 화면에 보여 준다. 그래프(Neo4j)에는 없다. 그래서 "이 볼트 분류에는 어떤 조립 규칙이 걸리는가"를 OPMS의 분류 트리 위에서 물을 수 없다.

이 설계는 규칙을 PDM 소유 노드로 같은 Neo4j에 올리고, OPMS의 `:Class`에는 **관계선으로만** 잇는다.

```
(:AssemblyRule {rule_id:'AR-FAS-001', name:'로봇 암 베이스 고정 볼트 체결', …})  ← PDM이 만들고 소유
      │  APPLIES_TO_CLASS
      ▼
(:Class {code:'Bolt'})                                                         ← OPMS 소유, 읽기만
      ▲
      │  SUBCLASS_OF*   ← OPMS가 만든 분류 계층. HexBolt · SocketHeadBolt 도 이 규칙을 물려받는다
(:Class {code:'SocketHeadBolt'})
```

라벨만 덧붙이는 방식이 아니다. OPMS 노드에는 라벨도 속성도 달지 않는다([neo4j-lpg-design.md](neo4j-lpg-design.md) 1장). OPMS `ontology sync`는 YAML에 없는 `:Class` `:Concept` `:Scheme` `:Rule` 등을 지우므로, 거기에 붙은 것은 지워질 수 있고 OPMS 소유 데이터를 PDM이 바꾸는 일이 된다.

## 2. 소유

| | OPMS | PDM |
|---|---|---|
| 분류 트리(`:Class`, `SUBCLASS_OF`) · 속성 · 재료 | **원본.** PDM은 읽기만 | |
| 규칙 본문: 공정 · 토크 · 공구 · 주의 · 값의 출처 · 검토 상태 | 범위 밖 (OPMS 결정 **D41**: 조립 절차 · 토크 · 공구 안내는 PDM이 맡는다) | **원본.** `rules/*.yaml` → 그래프 사본 |
| 규칙 어휘(`AssemblyRule`이 무엇이고 `APPLIES_TO_CLASS`가 무슨 뜻인가) | **정의를 맡아 주길 요청 중** ([요청서](opms-request-assembly-rule-vocab.md)). 거절하면 PDM 문서가 정의 | 지금은 이 문서가 정의 |
| 노드 쓰기 · 삭제 | `:AssemblyRule` 계열에는 쓰지 않는다 | 쓰고 지운다. OPMS sync가 건드리지 않는 라벨이다 |

정본은 계속 `rules/*.yaml`이다. 그래프는 **발행한 사본**이다(승인본만 올리는 `PdmItem` 발행과 같은 위치). 그래프에서 고친 값은 다음 발행 때 덮어쓴다.

## 3. 어휘 v1

### 3.1 라벨

OPMS 소유 라벨(`Class` `Property` `Scheme` `Concept` `Term` `Rule` `OntologyVersion` `Part` `Supplier` `SupplierPart` `SourceDoc` `Sequence` `PartReservation` `DedupeLock`)과 겹치지 않게 `Assembly…` · `Rule…`로 시작한다. OPMS의 `:Rule`과 `applies_to`(규칙 YAML 키)와 이름이 겹치지 않도록 일부러 다르게 지었다.

| 라벨 | 고유 키 | 속성 | 뜻 |
|---|---|---|---|
| `AssemblyRule` | `rule_id` (예: `AR-FAS-001`) | `name` · `scope`(`part` \| `role` \| `product`) · `review_status` · `role` · `role_label` · `models[]` · `proposed_classes[]` · `where_json` · `note` · `operation_code` · `applies_source`(출처 등급) · `gap_ids[]` · `vocab_version`(=1) | 조립 규칙 하나 |
| `AssemblyOperation` | `code` (예: `BoltFastening`) | `label_ko` · `label_en` · `definition` · `parent_code` · `opms_code` · `source` | 공정(작업) 어휘. 트리 |
| `AssemblyTool` | `tool_id` (예: `TL-TORQUE`) | `name_ko` · `need_text` · `note` | 필요한 공구 |
| `RuleParameter` | `param_key` = `<rule_id>\|<row_key 또는 빈 문자열>\|<name>` | `name` · `row_key` · `value_num` 또는 `value_text` · `unit` · `condition` · `source` · `confirmed` · `estimated` · `approval_required` · `gap_id` · `ref_labels[]` | 규칙이 내놓는 값 하나. 표(lookup)의 행 값도 이 라벨이다 |
| `RuleCaution` | `caution_key` = `<rule_id>\|<seq>` | `level` · `text` · `source` · `confirmed` · `ref_labels[]` | 주의 문구 |

- Neo4j 속성에는 맵을 담을 수 없다. `rules/*.yaml`의 `applies_to.where`(맵)는 JSON 문자열 `where_json`으로, 근거 위치(`SourceRef`)는 화면에 그대로 쓰는 짧은 표기 `ref_labels[]`로 줄인다. 근거 위치의 세부(문서 · 절 · 쪽 번호)는 `rules/*.yaml` 쪽에 있다.
- 값은 `value_num`(숫자) 또는 `value_text`(문자열) 중 하나만 채운다. 근거가 없는 값(`unknown`)은 둘 다 비우고 `gap_id`를 붙인다.

### 3.2 관계

| 관계 | 뜻 | 메모 |
|---|---|---|
| `(AssemblyRule)-[:OF_OPERATION]->(AssemblyOperation)` | 규칙이 어느 공정인가 | 규칙마다 정확히 하나 |
| `(AssemblyOperation)-[:SUBOPERATION_OF]->(AssemblyOperation)` | 공정 트리 | `rules/operations.yaml`의 `parent` |
| `(AssemblyRule)-[:APPLIES_TO_CLASS]->(:Class {code})` | 규칙이 걸리는 분류 | **대상은 OPMS 소유, 읽기만.** 자손 분류에도 걸린다 |
| `(AssemblyRule)-[:REQUIRES_TOOL]->(AssemblyTool)` | 필요한 공구 | |
| `(AssemblyRule)-[:HAS_PARAMETER]->(RuleParameter)` | 값 | 표의 행은 `row_key`(예: 모델 `HCR-12A`)가 붙은 `RuleParameter` |
| `(AssemblyRule)-[:HAS_CAUTION]->(RuleCaution)` | 주의 | |

v1에 넣지 않은 것: `AssemblyStep` · `FOLLOWS`(작업표준서의 단계가 어느 규칙을 따르는가), `USES`(단계가 쓰는 보유 품번). 8장 참고.

### 3.3 예

```cypher
// 로봇 암 베이스 고정 볼트 규칙과, 그 규칙이 걸리는 분류 · 값 · 공구
MATCH (r:AssemblyRule {rule_id: 'AR-FAS-001'})
OPTIONAL MATCH (r)-[:OF_OPERATION]->(op:AssemblyOperation)
OPTIONAL MATCH (r)-[:APPLIES_TO_CLASS]->(c:Class)
OPTIONAL MATCH (r)-[:REQUIRES_TOOL]->(t:AssemblyTool)
RETURN r.name, op.label_ko, c.code, collect(t.name_ko)

// SocketHeadBolt 에 걸리는 규칙 = 그 분류와 모든 조상 분류에 걸린 규칙 (상속은 질의가 따라간다)
MATCH (leaf:Class {code: 'SocketHeadBolt'})-[:SUBCLASS_OF*0..]->(anc:Class)<-[:APPLIES_TO_CLASS]-(r:AssemblyRule)
RETURN r.rule_id, r.name, anc.code AS inherited_from

// HCR-12A 베이스 볼트의 토크 (표의 행)
MATCH (:AssemblyRule {rule_id: 'AR-FAS-001'})-[:HAS_PARAMETER]->(p:RuleParameter {row_key: 'HCR-12A', name: 'torque_nm'})
RETURN p.value_num, p.unit, p.source, p.confirmed, p.ref_labels
```

## 4. `rules/*.yaml` → 노드

| `rules/*.yaml` | 그래프 |
|---|---|
| `operations.yaml`의 `operations.<코드>` (`parent`, `label`, `definition`, `source`, `opms_code`) | `AssemblyOperation` + `SUBOPERATION_OF`. `not_covered`(근거가 없어 못 다룬 공정)는 올리지 않는다 |
| `tools.yaml`의 도구 | `AssemblyTool` |
| `rules.yaml`의 `assembly_rules.<id>` 본체 (`name`, `operation`, `status`, `note`) | `AssemblyRule` + `OF_OPERATION`. `status` → `review_status` |
| `applies_to.classes` | `APPLIES_TO_CLASS` (OPMS `:Class` 코드와 일치해야 한다) |
| `applies_to.proposed_classes` | **관계를 만들지 않고** `proposed_classes[]` 속성에만 둔다(OPMS에 없는 분류는 노드가 없다) |
| `applies_to.context.role` · `model` · `where`, `roles:` 표 | `role` · `role_label` · `models[]` · `where_json` |
| `parameters` | `RuleParameter` (`row_key` 없음) |
| `lookup.table.<행 키>.<값>` | `RuleParameter` (`row_key` = 행 키) |
| `tools: [TL-…]` | `REQUIRES_TOOL` |
| `cautions[]` | `RuleCaution` (`seq` = 목록 순서) |
| `gap` · `source` · `ref` | `gap_id` · `source` · `ref_labels[]` · `confirmed` · `estimated` |

`scope`는 `rules/*.yaml`을 읽는 로더(`onto_pdm.rulebook`)가 이미 정한다: 분류가 있으면 `part`, 분류 없이 역할만 있으면 `role`, 둘 다 없으면 `product`. 발행기는 그 결과를 그대로 쓴다(다시 계산하지 않는다).

## 5. 데이터 무결성 (`neo4j/rules-checks.cypher`)

Neo4j **Community**에는 고유 제약만 있다. 나머지는 검사 쿼리가 맡고, 발행기가 쓴 **같은 트랜잭션**에서 돌려 위반이 한 줄이라도 나오면 롤백한다([neo4j-lpg-design.md](neo4j-lpg-design.md) 5장과 같은 방식).

| 검사 | 내용 |
|---|---|
| 근거 없는 값은 비운다 | `source = 'unknown'`이면 값이 `null`이고 `gap_id`가 있어야 한다. **값을 지어내지 않는다** |
| 확정은 사용설명서 근거만 | `confirmed = true`는 `source = 'manual'`이고 추정이 아니며 값이 있을 때만 |
| 공정은 정확히 하나 | 모든 `AssemblyRule`은 `OF_OPERATION`이 정확히 하나 |
| 적용 대상 | `scope = 'part'`이면 `APPLIES_TO_CLASS` 또는 `proposed_classes`가 있어야 한다. `scope = 'role'`이면 `role`이 있어야 한다 |
| 대상은 분류 | `APPLIES_TO_CLASS`의 끝은 `:Class`여야 한다 |
| OPMS 라벨은 건드리지 않는다 | PDM이 OPMS 소유 라벨에 쓴 속성 · 라벨이 없다 (OPMS 라벨의 값은 보지 않는다 — 소유 구분) |

## 6. 발행기

- **MERGE 멱등**: 같은 `rules/`를 다시 발행해도 노드 · 관계 수가 같다.
- **한 트랜잭션**: 쓰기와 5장의 검사가 같은 트랜잭션이다.
- **지운다**: `rules/`에서 사라진 규칙 · 값 · 주의 · 공구 · 공정 노드를 지운다(PDM 소유 라벨만). 정본이 `rules/`이므로 그래프에만 남은 옛 규칙이 있으면 안 된다.
- **`class_missing`으로 멈춘다**: 규칙이 가리키는 분류(`applies_to.classes`)가 OPMS Neo4j에 없으면 **아무것도 쓰기 전에** 멈춘다(`:Part`가 없으면 `part_missing`으로 멈추는 `PdmItem` 발행기와 같은 방식). 분류를 만들어 채우지 않는다.
- **읽기 전용 로더**: `rules/`는 `onto_pdm.rulebook`이 읽는다. 검증(`tools/check_rules.py`)에서 오류가 나면 발행하지 않는다.

## 7. 한계 (솔직하게)

규칙의 정의를 PDM이 가지면 온톨로지의 의미가 일부 훼손된다. 사용자가 짚은 것이고 맞다.

| 훼손 | 내용 | 완화 |
|---|---|---|
| **어휘가 두 곳** | `AssemblyRule`이 무엇이고 `APPLIES_TO_CLASS`가 무슨 뜻인지의 정의가 OPMS 온톨로지에 없다. PDM의 코드와 문서에만 있다 | 이름과 속성을 OPMS 명명 규칙(분류 · 규칙 id · 속성 이름 형식. OPMS PRD 10장 `naming.py`)에 맞춰 짓는다. OPMS에 **정의만** 맡기는 요청서를 보낸다([요청서](opms-request-assembly-rule-vocab.md)). 받아들이면 PDM 노드는 그대로이고 정의의 출처만 옮긴다 |
| **OPMS에서 규칙이 안 보인다** | OPMS 화면 · 질의에서 볼트 분류를 열어도 거기에 걸린 조립 규칙은 나오지 않는다. 보려면 PDM 화면이나 PDM 쪽 질의를 거쳐야 한다 | 같은 Neo4j라 `APPLIES_TO_CLASS`로 OPMS 분류에서 거슬러 오르는 질의는 가능하다(3.3). OPMS 화면에 띄우는 것은 OPMS 몫이다(요청하지 않는다) |
| **상속이 자동이 아니다** | "볼트 규칙"이 육각구멍붙이볼트에도 걸리는 것은 PDM이 OPMS의 `SUBCLASS_OF`를 직접 따라 올라갈 때만 성립한다. 온톨로지가 추론해 주는 것이 아니다 | 상속은 질의 때 `SUBCLASS_OF*0..`로만 계산한다. 발행할 때 규칙을 자손 분류마다 복사해 두지 않는다(OPMS 분류가 바뀌어도 어긋나지 않는다) |
| **분류가 바뀌면 끊어진다** | OPMS가 분류 이름을 바꾸거나 지우면 `APPLIES_TO_CLASS`가 끊긴다 | `class_missing` 검사가 다음 발행에서 잡는다. 온톨로지 버전 변경 보고(`OntologyImpact`, [change-impact-ontology.md](change-impact-ontology.md))에 조립 규칙의 영향을 더하는 것은 열린 항목이다 |

## 8. 도입 순서 (합의: 1 → 2 → 3)

1. **PDM이 먼저 만든다.** `:AssemblyRule` 계열을 OPMS가 받아들이기 쉬운 이름으로 짓고 발행한다. OPMS 변경이 없어도 동작한다.
2. **OPMS에 작은 요청을 보낸다.** 정의(클래스 · 관계 어휘)만 맡아 달라는 요청이다. 값은 PDM이 소유한다(D41). 요청서: [opms-request-assembly-rule-vocab.md](opms-request-assembly-rule-vocab.md). OPMS의 `ontology/`에는 부품이 아닌 노드나 외부 노드를 가리키는 관계를 정의하는 자리가 없어서, 요청서는 가능한 안 세 가지(문서 예약 · 개념 체계 · 새 규칙 유형)를 내놓는다.
3. **갈림길.**
   - OPMS가 받아들이면: PDM 노드의 이름 · 속성은 이미 같게 지었으니 **데이터를 바꿀 필요가 없다.** `vocab_version`과 이 문서의 "정의의 출처"만 바꾼다.
   - OPMS가 거절하면: 어휘가 PDM에만 있다는 한계(7장)를 문서에 남기고 그대로 쓴다.

## 9. 열린 항목

- 작업표준서 단계를 그래프에 올릴지(`AssemblyStep` · `FOLLOWS` · `USES`). 단계가 쓰는 보유 품번과 잇는 부분이라 OPMS 부품 매칭이 안정된 뒤에 한다.
- `AssemblyOperation.opms_code`(예: `BoltFastening`)는 OPMS의 후보 코드(`onto-pdm-merge/process_map.csv`)다. 지금 OPMS 개념 체계에는 제조 단계 `process_stage`(예: `Inspection`)만 있고 `BoltFastening`은 없다. OPMS가 공정 방법 체계를 갖지 않기로 한 결정(D41)과 이 코드의 관계는 요청서 질문이다.
- OPMS 온톨로지 버전이 바뀔 때 `APPLIES_TO_CLASS`가 끊기는 것을 `OntologyImpact`에 합치는 일.
- 웹이 `/rulebook/*`(파일 기반) 대신 그래프에서 규칙을 읽게 바꿀지. 지금은 바꾸지 않는다(정본은 파일).
- 시연 목업용 옛 인메모리 `/rules`와의 정리(웹이 옮겨 가면 지울 수 있다).
