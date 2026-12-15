# OPMS 요청서(초안): 조립 규칙 어휘의 정의

- 상태: **초안(OPMS 팀 검토 전)**. 이 저장소(Onto PDM)는 OPMS `ontology/`·코드를 바꾸지 않는다. 적용은 OPMS 온톨로지 관리자 몫이다.
- 기준: **OPMS 저장소의 `PDM` 브랜치**(커밋 `48922c1`, 온톨로지 0.21.0). 아래 OPMS 문서·YAML은 모두 이 브랜치에서 읽었다(읽기 전용, `D:\ernest_hemingway_OPMS`): `ontology/{ontology,classes,properties,relations,rules}.yaml`, `ontology/vocab/concepts.csv`, `docs/DECISIONS.md`(D41), `docs/PRD.md` 10장, `docs/changes/CR-NEXT-onto-pdm-merge-prep.md`, `docs/changes/onto-pdm-merge/process_map.csv`.
- 작성: 2026-11-12. 짝 문서(PDM 쪽 설계): [assembly-rule-ontology.md](assembly-rule-ontology.md).
- 원칙: **온톨로지는 OPMS가 소유하고 PDM은 읽기만 한다**(2026-11-11 결정). 단 OPMS **D41**이 이미 정했다: *조립 절차 · 토크 · 공구 안내는 PDM이 맡는다. OPMS에는 `process_condition` · `process_method`를 만들지 않는다.* 이 요청은 D41을 뒤집지 않는다. **값(규칙 본문)은 계속 PDM이 소유**하고, 부탁하는 것은 규칙 어휘의 **정의**뿐이다.

## 0. 배경 한 줄

PDM은 조립 규칙(`rules/*.yaml`: 규칙 23 · 작업표준 10 · 공백 19)을 같은 Neo4j에 PDM 소유 노드 `:AssemblyRule` 등으로 올리고, OPMS `:Class`에는 `APPLIES_TO_CLASS` 관계선으로만 잇는다. OPMS 노드에는 라벨도 속성도 쓰지 않는다. 이 어휘의 정의가 PDM에만 있으면 온톨로지의 의미가 두 곳으로 갈라진다(PDM 문서 7장). 그래서 정의를 OPMS가 맡을 수 있는지 묻는다. **OPMS가 답하기 전에도 PDM은 이 어휘로 진행한다**(OPMS 변경이 필요 없다).

## 1. 먼저 알아야 할 것: OPMS 온톨로지에 이 어휘를 둘 자리가 있는가

솔직히 **지금 구조로는 정의할 자리가 없다.** 읽은 근거:

| OPMS 구조 | 이 어휘를 담을 수 있는가 |
|---|---|
| `classes.yaml`의 클래스 | **아니다.** 클래스는 부품 분류 트리(`MechanicalPart` 아래)이고 인스턴스는 `:Part`다(속성 · 필수 · 중복 판정 · 품번 발급이 따라붙는다). `AssemblyRule`을 클래스로 넣으면 규칙이 "부품"으로 등록 경로에 올라간다 |
| `relations.yaml`의 `relations` | **아니다.** 관계는 *클래스 쌍*(`pairs: from/to`)에 대한 계산형 규칙(`matesWith`)이다. 부품이 아닌 노드(`AssemblyRule`)에서 클래스로 가는 관계를 정의하는 형식이 아니다 |
| `rules.yaml`의 규칙 유형(`class_trait` · `composed_of` · `process_flow` · `fit_check` …) | 새 유형은 **코드 변경**이다(OPMS PRD 10.5절). 선언형이라 등록 검증에는 걸리지 않지만 컴파일러 · 스키마 뷰를 고쳐야 한다 |
| `vocab/concepts.csv`의 개념 체계 | **자료만 더하면 된다**(코드 변경 없음). 단 D41이 "공정 방법 체계"를 버린 대안으로 적었다 |

그래서 아래에 **가능한 안 세 가지**를 가벼운 것부터 적는다. PDM은 A만 있으면 충분하고, B · C는 OPMS가 원할 때의 선택이다.

## 2. 요청 (핵심): 어휘 예약과 계약 선언 — 안 A (코드 변경 없음)

OPMS 문서(PRD 10장 또는 `docs/` 아래 한 절)에 다음을 **한 번 적어** 달라는 요청이다.

1. **PDM 소유 라벨 목록**: `AssemblyRule` · `AssemblyOperation` · `AssemblyTool` · `RuleParameter` · `RuleCaution`(고유 키 · 속성은 [PDM 설계 3장](assembly-rule-ontology.md)). 관계: `OF_OPERATION` · `SUBOPERATION_OF` · `APPLIES_TO_CLASS` · `REQUIRES_TOOL` · `HAS_PARAMETER` · `HAS_CAUTION`.
   - OPMS는 이 이름을 자기 라벨 · 관계로 쓰지 않는다(이미 쓰는 `Rule` · `applies_to`와는 일부러 다르게 지었다).
   - `registry ontology sync`는 이 라벨의 노드를 지우지 않는다(지금 구현이 그렇다는 확인 요청, 질문 Q1).
2. **분류를 가리키는 PDM 관계의 계약**: `(:AssemblyRule)-[:APPLIES_TO_CLASS]->(:Class {code})`는 PDM이 쓰는 관계다. **분류 이름이 바뀌거나 지워지면** PDM의 이 관계가 끊긴다. OPMS가 분류를 바꿀 때 영향을 알려 주면 좋다(질문 Q2).
3. **의미의 선언**: "분류에 건 조립 규칙은 자손 분류에도 걸린다(`SUBCLASS_OF`로 올라가며 찾는다)"는 해석을 OPMS 문서에도 적는다. OPMS 규칙(`matesWith` · `class_trait`)이 이미 같은 상속 원칙을 쓴다("하위 클래스는 상위 규칙을 물려받는다").

이 안이면 정의는 **두 저장소 문서에 같은 말로** 남는다. OPMS 온톨로지(YAML)가 그것을 추론하지는 않는다. 정의를 YAML 안에 두려면 아래 B · C가 필요하다.

## 3. 선택 안 B: 공정 어휘를 개념 체계로 (자료만, 코드 변경 없음)

PDM의 공정 트리(`rules/operations.yaml`)의 일부는 이미 OPMS 후보 코드(`opms_code`)를 달고 있다(`BoltFastening` · `Inspection`). OPMS `concepts.csv`에는 제조 단계 `process_stage`(`Procurement` … `Inspection` · `Packaging`)만 있고, `BoltFastening`은 없다(`process_map.csv`의 후보일 뿐이다).

```
### ontology/vocab/concepts.csv  (스키마: scheme,code,pref_label,broader,selectable,is_none)
assembly_operation,Joining,접합,,false,false
assembly_operation,BoltFastening,볼트 체결,Joining,true,false
assembly_operation,CoverFitting,커버 덮기,,true,false
assembly_operation,Inspection,검사,,true,false
```

- 효과: PDM의 `AssemblyOperation.opms_code`가 실제로 존재하는 OPMS 개념을 가리킨다. **값 · 조건표는 OPMS에 두지 않는다**(D41 그대로).
- **D41과의 충돌**: D41은 "OPMS에 공정 조건 표 · 공정 방법 체계"를 버린 대안으로 적었다. 이 안은 *조건표 없이 코드 목록만*이라 범위가 더 좁지만, 같은 취지(공정 어휘가 두 곳)와 부딪힌다. **OPMS가 판단해 달라**(질문 Q4).

## 4. 선택 안 C: 새 선언형 규칙 유형 — 지금은 요청하지 않는다

규칙 유형 `assembly_rule_ref`(가칭): "분류 X에는 PDM의 조립 규칙 묶음이 있다"를 선언하는 유형. 코드 변경(컴파일러 · 스키마 뷰 · lint)이 필요하고 승인 사항이다. 모양만 적어 둔다.

```yaml
# ontology/rules.yaml  (가칭 · 요청하지 않음)
  - id: bolt_assembly_rules
    type: assembly_rule_ref
    applies_to: Bolt
    domain: pdm              # 값은 PDM이 소유한다. 이 선언은 "있다"는 사실뿐이다
    severity: warning
    message: 볼트에는 PDM이 소유한 조립 규칙이 있다
```

안 A로 충분하다는 것이 확인되면 이 안은 버린다.

## 5. 요청하지 않는 것과 이유

| 항목 | 이유 |
|---|---|
| 규칙 본문(토크 · 공구 · 순서 · 주의)을 OPMS로 옮기는 것 | D41(PDM이 맡는다). 값의 출처 담당(사용설명서 쪽 번호까지)도 PDM에 있다 |
| `AssemblyRule`을 클래스(`classes.yaml`)로 넣는 것 | 부품 등록 경로에 규칙이 올라가 품목 관리를 어지럽힌다(1장) |
| OPMS `:Class` · `:Part`에 PDM 라벨 · 속성을 다는 것 | PDM이 하지 않는다. `ontology sync`가 지우거나 `RESERVED_KEYS` 위반이 된다 |
| `fit_check` · `composed_of` · `process_flow`의 변경 | 이 요청과 무관하다 |
| 조립 단계(`AssemblyStep`) · 작업표준서의 그래프 어휘 | v1에 넣지 않았다. 필요해지면 별도 요청 |

## 6. PDM이 하는 일(OPMS가 알아야 할 부분)

1. `rules/*.yaml`을 읽어(읽기 전용 로더, 검증 통과분만) `:AssemblyRule` 계열을 **PDM 소유 라벨**로 Neo4j에 발행한다. MERGE 멱등, 한 트랜잭션, 검사 위반이 하나라도 있으면 롤백.
2. OPMS `:Class`에는 **관계선으로만** 닿는다(`APPLIES_TO_CLASS`). 노드 · 속성 · 라벨을 쓰지 않는다.
3. 규칙이 가리키는 분류가 OPMS Neo4j에 없으면 **아무것도 쓰기 전에** 발행을 멈춘다(`class_missing`). 분류를 대신 만들지 않는다.
4. 상속은 질의 때 `SUBCLASS_OF*0..`로 따라가며 계산한다. 규칙을 자손 분류마다 복사하지 않는다.
5. 값은 출처 등급(사용설명서 · 공개 표준 · CAD · 근거 없음)이 붙고, 근거가 없는 값은 `null` + 공백 번호로 남긴다(지어내지 않는다). 사용설명서 근거가 아닌 값은 확정으로 쓰지 않는다.
6. OPMS에 없는 분류(예: `ButtonHeadBolt`, [볼트 요청서](opms-request-bolt-shape.md) 요청 2)는 관계를 만들지 않고 규칙의 `proposed_classes[]` 속성에만 적는다.

## 7. OPMS에 확인하고 싶은 것

| # | 질문 | PDM의 기본 가정 |
|---|---|---|
| Q1 | `registry ontology sync`는 `Assembly…` · `Rule…`로 시작하는 PDM 라벨(`AssemblyRule` · `AssemblyOperation` · `AssemblyTool` · `RuleParameter` · `RuleCaution`)과 그 관계를 건드리지 않는가. OPMS의 `:Rule`(OPMS 소유)과 이름이 겹치지 않는가 | 건드리지 않는다(OPMS 라벨 목록에 없다) |
| Q2 | 분류 이름 변경 · 삭제를 PDM이 알 수 있는 길이 있는가(`ontology diff`의 영향 보고, `:OntologyVersion.snapshot`의 코드 이력 등). PDM은 이미 버전 변경 보고(`OntologyImpact`)를 만든다 | 새 버전 스냅샷을 읽어 PDM이 직접 비교한다 |
| Q3 | 안 A(문서 예약 + 계약 선언)로 충분한가. OPMS 문서의 어느 절이 맞는가 | PRD 10장 끝에 PDM 소유 라벨 표 한 절 |
| Q4 | 안 B(`assembly_operation` 개념 체계)는 D41과 충돌하는가. 허용되면 `BoltFastening` 등의 코드와 한국어 이름을 승인하는가 | 안 B는 선택 사항. 허용되지 않으면 `opms_code`는 비워 둔다 |
| Q5 | OPMS의 `class_trait`(`tool_requirement`: 공구 필요 · 불필요)과 PDM의 `AssemblyTool`(어떤 공구 · 규격)의 경계: 분류 수준의 "공구 필요 여부"는 OPMS, 공구의 종류 · 규격은 PDM으로 정리해도 되는가 | 그렇게 정리한다 |
| Q6 | 이 정의를 OPMS가 맡은 뒤 PDM 라벨 이름을 바꿔야 하면(예: OPMS 명명 규칙에 맞춰) 알려 줄 수 있는가 | PDM 노드는 이름 · 속성이 같게 지었으니 바꿔도 데이터는 다시 발행하면 된다 |

## 8. 거절하면

- PDM은 이 어휘(5개 라벨 · 6개 관계)로 **그대로 진행**한다. 정의는 PDM 문서([assembly-rule-ontology.md](assembly-rule-ontology.md))에만 둔다.
- "어휘가 두 곳이라 OPMS 온톨로지만으로는 조립 규칙의 뜻을 알 수 없다"는 한계를 PDM 문서 7장에 남긴다(이미 적혀 있다). 상속 · 분류 연결은 PDM 질의로 계속 된다.
- OPMS 화면에는 조립 규칙이 나오지 않는다(OPMS 변경 없이는 불가능하고, 요청하지도 않는다).
- 데이터를 다시 만들 일은 없다. 나중에 OPMS가 받아들여도 같은 노드가 그대로 쓰인다.

## 9. PDM 쪽 일정(OPMS 답과 무관하게 먼저 하는 것)

- 스키마 · 검사 · 발행기(`neo4j/rules-schema.cypher` · `rules-checks.cypher` · `onto-pdm graph publish-rules`)와 시험.
- OPMS 답이 오면: 안 A는 문서만, 안 B는 `AssemblyOperation.opms_code`를 실제 개념 코드로 맞추고, 거절이면 8장대로 둔다.
