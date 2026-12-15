# CAD · 설명서 연결 온톨로지 설계

PDM 본체: [pdm-design.md](pdm-design.md) · 통합 품번 · 온톨로지: [integration-ontology-design.md](integration-ontology-design.md)

| 파일 | 내용 |
|---|---|
| [ontology/manual.ttl](../ontology/manual.ttl) | 규격 속성, CAD 노드 · 설명서 구절 확장, 품목-구절 연결, 결합 관계 |
| [ontology/shapes-manual.ttl](../ontology/shapes-manual.ttl) | 위 데이터의 검사 규칙 (SHACL 핵심 기능만) |
| [ontology/examples/sample-manual-abox.ttl](../ontology/examples/sample-manual-abox.ttl) | 설명용 예시: 같은 M3x8 품목 둘, CAD 노드, 설명서 구절 |
| [ontology/tests/check_manual.py](../ontology/tests/check_manual.py) | 검사 · 추론 · 매칭 질의 (25개) |

`media.ttl`(DocumentChunk · CadNode · hasRepresentation)과 `core.ttl` 위에 얹는다. 두 파일은 고치지 않았다.

## 1. 목표

뷰어에서 CAD 부품을 누르면 다음이 한 번에 나온다.

1. 설명서의 정의와 결합 절차 (근거 구절)
2. **같은 규격으로 이미 등록된 품번** (규격이 같으면 이름이 달라도 찾는다)
3. 등록된 것이 없으면 그 규격으로 **등록 요청을 제안**

## 2. 지금 구조의 한계 (코드로 확인)

| 대상 | 지금 | 한계 |
|---|---|---|
| 설명서 매칭 | 부품 이름을 토큰으로 쪼개 BM25 검색 (`core.js` `searchSpec`, `app.js` `getManualInfo`) | 규격(M3x8, SUS304)을 구조로 다루지 않는다 |
| 품목 매칭 | `match_item_candidates(p_name)`: 이름 · 별칭 · 유사도 | 이름이 다르면 같은 규격도 못 찾는다 |
| 연결 정보 | `item_passage_link`, `item_document_link`가 Postgres에만 있다 | `core.ttl`은 이를 모델링하지 않고, `media.ttl`은 "optional"이며 쓰는 곳이 없다 |
| 속성 정의 | `item.attributes`의 주석이 "속성 정의는 TBox"라고 하지만 `core.ttl`에는 밀도 · 질량뿐이다 | 규격 속성을 정의하는 곳이 없다 |
| CAD 노드 식별 | 뷰어는 `p.name` · `p.path`(세션 안), DB는 `cad_product.id` | 재추출하면 `cad_product`가 지워지고 다시 생겨 id가 바뀐다 |

## 3. 핵심 아이디어: 규격이 연결 고리

이름은 CAD, 설명서, 등록 품목이 제각각이다. **규격 속성은 셋이 같은 어휘로 쓸 수 있다.**

```mermaid
flowchart LR
  CAD["CadNode<br/>이름 · 형상에서 읽은 규격"] -- 같은 규격 --> ITEM["Item (등록 품목)"]
  DOC["SpecMention<br/>설명서 문장의 규격"] -- 빠진 속성을 채움 --> CAD
  DOC -- 같은 구절 --> PL["PassageLink (확정 연결)"]
  PL -- aboutItem · mateItem --> ITEM
  ITEM -- hasRepresentation --> CAD
```

- CAD 이름 "M3x8"만으로는 재료를 모른다. 등록 품목 둘이 걸린다 (스테인리스, 아연도금 강).
- 설명서가 "SUS304 M3x8 볼트로 체결"이라고 쓰면 **그 문장이 빠진 재료를 채워** 하나로 좁혀진다.
- 같은 구절이 브래킷과 프레임의 결합 절차이므로 결합 절차까지 같이 보인다.

## 4. 모델

| 개념 | 대응 | 발행 |
|---|---|---|
| 규격 속성 `threadSize` `length` `pitch` `strengthGrade` `widthAcrossFlats` `flangeDiameter` `surfaceTreatment` `specMaterial` | `item.attributes`의 키 | 품목 · CAD 노드 · 언급 모두 |
| `CadNode` + `cadProductName` | `cad_product` 한 행 (파일 + 리비전 + STEP 제품명) | 승인된 CAD 리비전 |
| `DocumentChunk` + `chunkId` | `doc_chunk` (본문은 그래프에 없다) | 승인된 문서 리비전 |
| `SpecMention` + `inPassage` | 구절에서 뽑은 규격 서술 (신규) | 미정 (10장) |
| `PassageLink` + `onPassage` `aboutItem` `mateItem` `purpose` | `item_passage_link` | **확정된 것만** |
| `matesWith` (대칭) | `hasPassageLink` → `mateItem` 속성 사슬로 추론 | 추론 |
| 분류의 `matchKeyProperty` `blockingProperty` | 새 개념: 분류가 "같은 규격의 기준"을 선언 | TBox |
| `MatingRule` + `fromClass` `toClass` `mateBlockingProperty` `mateKeyProperty` | 새 개념: 분류 쌍의 "맞는 짝" 기준 (12장) | TBox |
| `fitsWith` (대칭) | 규칙 질의가 계산한 규격상 맞는 쌍. `matesWith`(설명서 근거)와 별개 | 선택 (12장) |

**설계 결정과 이유**

1. **규격 속성에 `rdfs:domain`을 두지 않는다.** domain을 `Item`으로 두면 추론기가 CAD 노드와 설명서 언급까지 품목으로 만들어 품번 규칙에 걸린다. 같은 이유로 CAD 노드는 `hasMaterial` 대신 `specMaterial`을 쓰고, 품목의 `hasMaterial`은 그 하위 속성이다. (검사로 확인)
2. **CAD 노드 = `cad_product`, 열쇠는 제품명.** 같은 부품이 3개여도 노드는 하나다. 위치(`p.path`)는 화면 강조에만 쓴다. `cad_product.id`는 재추출 때 바뀌므로 식별자로 쓰지 않는다.
3. **구절 본문은 그래프에 넣지 않는다.** `chunkId`로 Postgres에서 가져온다. 용량과 사양서 저작권 때문이다.
4. **`PassageLink`는 노드다.** 목적 · 결합 대상이 관계의 속성이라 `BomLine`과 같은 방식이다.
5. **분류가 "같은 규격"을 선언한다.** OPMS `classes.yaml`의 `key_properties`와 같은 생각이다. 값이 서로 달라 충돌하면 같은 규격이 아니고, 한쪽이 모르는 속성은 충돌이 아니다. 규칙이 코드에 박히지 않고 분류체계에 있어서, 새 분류(너트, 와셔)를 추가해도 매칭 코드는 그대로다. 속성 이름은 OPMS와 7개가 같다.
6. **재료는 계열과 등급이 양립한다.** 설명서가 "스테인리스 볼트"라고 쓰면 SUS304 · SUS316 품목이 모두 남고 강 계열은 빠진다. 재료 분류 계층을 그대로 쓴 것이다.

## 5. 규격 매칭

```
CadNode ─① 규격 추출→ ② 후보 = 필수 일치 속성 같고 비교 속성 충돌 없음
        ─③ 충돌하지 않는 설명서 언급으로 후보를 좁힘 → ④ 결과
```

**① 추출 출처** (`specSource`, 질량의 `massSource`와 같은 방식)

| 출처 | 예 | 신뢰 |
|---|---|---|
| `manual_entry` | 사람이 입력 | 높음 |
| `name` | CAD 이름 "M3x8" | 보통. 재료 · 표면처리는 대개 없다 |
| `manual_text` | 설명서 문장 | 보통. 문장 해석 정확도에 달렸다 |
| `geometry_estimate` | 뷰어가 이미 가진 부품 크기로 추정 | 낮음. 항상 "모호"로 취급 |

**④ 결과와 처리** (기존 원칙 "자동 매칭은 제안까지만, 확정은 사람" 유지)

| 결과 | 조건 | 처리 |
|---|---|---|
| 별칭 확정 | 이름 · 별칭 정확 일치 (기존 `match_item_candidates` 1.0, 후보 하나) | 자동 확정 (기존 규칙 그대로) |
| 규격 일치 | 후보 하나 | **제안** → 사람이 확정 |
| 모호 | 후보 둘 이상 | 후보와 "무엇을 알면 좁혀지는지"(재료 등) 표시 |
| 미등록 | 후보 없음 | 그 규격으로 등록 요청 임시저장 제안 (`class_agent`, AGENT 명의) |

규격 일치를 자동 확정하지 않는 이유: 이름 일치는 "같은 대상을 가리킨다"는 증거지만, 규격 일치는 "같은 종류"일 뿐 공급사 · 로트까지 같다는 뜻이 아니다.

## 6. 뷰어 패널 장면

```
M3x8 · 볼트 · 같은 부품 4개
등록 품번   P-00000000001 볼트 M3x8 (SUS304)       [제안 · 확정]
            근거: 설명서 3쪽 "…SUS304 M3x8 볼트 4개로 체결한다"
            제외: P-00000000004 (아연도금 강) — 설명서가 SUS304라고 적었다
결합 절차   브래킷 L ↔ 프레임 (설명서 3쪽)

M4x10 · 볼트
등록 품번   같은 규격의 등록 품목이 없어요   [등록 요청 만들기]
```

## 7. 온톨로지가 하는 일 (질의)

전부 `check_manual.py`에서 실제로 돌린다.

| 질의 | 온톨로지가 없으면 |
|---|---|
| 노드 → 같은 규격 품목 (`compatible`) | 이름 유사도로 찾는다. "M3x8"과 "볼트 M3*8 SUS304"가 다르다 |
| 설명서 언급이 빠진 속성을 채워 후보를 좁힘 | 사람이 설명서를 읽고 고른다 |
| "스테인리스" 언급이 SUS304 · SUS316만 남김 | 재료 분류 계층을 코드에 박아야 한다 |
| 노드가 언급된 구절 → 그 구절의 결합 절차 | 이름이 같아야 구절을 찾는다 (등록 품목이 없으면 불가) |
| `STS304` → 재료 SUS304 (SKOS 동의어) | 별도 사전 테이블 |
| 같은 규격으로 중복 등록된 품목 점검 (`DUPLICATE_AUDIT`) | 이름이 다른 중복은 못 찾는다 |

## 8. 구현 위치

| 위치 | 할 일 | 상태 |
|---|---|---|
| `ontology/` | TBox · SHACL · 예시 · 검사 | **이 문서와 함께 추가** |
| `source/core.js` | `parseFastenerSpec(name)`, `extractSpecMentions(chunk)` (DOM 없이, `chunkText` 위에) | 미구현 |
| `db/schema.sql` | `cad_product.spec jsonb` + `spec_source`, `match_spec_candidates(class_iri, spec jsonb)`. `item.attributes` 키를 TBox 속성 이름과 같게 | 미구현 |
| 분류 선언 컴파일 | `matchKeyProperty`를 JSON으로 내려 SQL · JS가 읽는다 (GraphDB 발행기가 없어도 Postgres에서 같은 규칙으로 돈다) | 미구현 |
| 뷰어 패널 | 6장 화면 | 미구현 |
| GraphDB 발행 | 확정된 `PassageLink` · 승인된 CAD · 문서 리비전 | 발행기 자체가 미구현 |

## 9. 검증 상태

| 확인함 | 환경 |
|---|---|
| 신규 25개 + 결합 규칙 26개 + 기존 20개 통과 | rdflib 7.6 · pySHACL 0.40.1 · owlrl, **손으로 쓴 예시 데이터** |
| SHACL: 정상 데이터 통과, 망가뜨린 데이터의 위반 7종 검출 | |
| OWL 2 RL: 결합 대칭 추론, CAD 노드가 품목이 되지 않음, 기존 BOM 추론 유지 | |
| 매칭: 후보 둘 → 하나, 계열 언급, 충돌 언급 무시, 미등록, 중복 점검 | |
| 결합 규칙: 맞음 · 어긋남 · 알 수 없음 분류, 규칙 데이터 변경, 설명서 근거와 규격 대조 | `check_mating.py` |

| 확인하지 않음 | |
|---|---|
| GraphDB의 SHACL 엔진이 `sh:or` · `sh:disjoint`를 같은 결과로 처리하는지 | 기존 문서의 미확인 항목과 같은 위험 |
| **실제 CAD 이름 · 설명서 문장**에서 규격이 추출되는지 | 아래 10장 1 · 2 |
| Postgres 쪽, 뷰어, 규격 추출기 | 8장 |
| `length`의 IEC 단위 IRDI | QUDT 대조 후 추가 (`unit:MilliM`은 지정함) |

검사를 만드는 중 점검 질의에서 버그를 하나 잡았다. SPARQL에서 `UNION` 안의 `FILTER NOT EXISTS`는 바깥 변수 값을 보지 못해, 서로 다른 두 품목이 중복으로 잡혔다. 양방향을 별도 `NOT EXISTS`로 나누어 고쳤다.

## 10. 미결 · 위험

1. **CAD 이름에 규격이 없으면 (`Bolt_1`) 이 설계의 1차 경로가 막힌다.** 형상 추정(`geometry_estimate`)은 나사산이 모델링되지 않아 공칭치 근사이므로 신뢰가 낮다. 실제 CAD 파일 몇 개의 이름 규약부터 확인해야 한다. 가장 큰 불확실성이다.
2. **설명서 문장 해석 정확도.** 한국어 · 영어 · 표 형식이 섞인다. 분류 에이전트의 평가 데이터셋에 "규격 추출" 지표를 더하는 방법이 있다.
3. **분류체계가 아직 없다.** `matchKeyProperty` 선언은 예시 분류(`cls:C0101`)에 달았다. 실제 분류가 정해지면 다시 단다.
4. **`SpecMention` 발행 정책.** 자동 추출 데이터라 "승인본만 공개" 원칙과 부딪힌다. 안: 승인된 문서 리비전에서 파생한 것만 발행하고 `prov:wasGeneratedBy`로 표시하거나, Postgres에만 둔다.
5. **리비전 따라감.** 설명서 연결이 "최신 승인 리비전을 따라감"이면 발행 시점의 리비전으로 풀어서 넣고, 새 리비전이 승인되면 다시 발행한다 (pdm-design 5장 P2-7과 같다).
6. **`media.ttl` 의존.** 지금 작업 트리에서 커밋되지 않은 파일이다. `manual.ttl`은 그 안의 `DocumentChunk` `CadNode` `hasRepresentation` `documentFileId` `assetRevision` `nodeId` `pageNumber`를 쓴다.
7. **OPMS와의 관계.** 속성 이름은 맞췄지만 형식(YAML ↔ TTL)과 품번 원장 소유는 별개 문제다.
8. **피치를 모르는 품목이 많으면 '알 수 없음'이 늘어난다.** OPMS는 피치가 없으면 호칭으로 보통나사 값을 채운다(KAN-104 피치 표). 같은 표를 가져올지 정해야 한다 (12장).
9. **결합 규칙의 위치.** OPMS `rules.yaml`에는 분류 하나 안의 규칙(`conditional_in` · `max_warn`)만 있고, 분류 쌍의 규칙은 없다. 어느 쪽이 원본인지 OPMS 쪽과 정해야 한다 (12장).

## 11. 구현 순서 (제안)

1. 규격 추출기 `parseFastenerSpec`를 실제 CAD 이름으로 시험한다. 위험 1을 먼저 확인한다.
2. 분류 선언 컴파일, `cad_product.spec`, `match_spec_candidates`. 이름 기반 `match_item_candidates` 옆에 둔다.
3. 뷰어 패널: 등록 품번 제안, 모호 표시, 미등록 시 등록 요청.
4. 설명서 언급 추출로 모호를 줄인다.
5. 발행기가 생기면 같은 질의를 GraphDB에서 돌리고, 중복 점검을 관리자 모드에 둔다.

## 12. 부품 사이의 맞는 짝 (결합 규칙)

OPMS ontology 0.11.0이 너트 · 와셔 계열을 더했다. 볼트 ↔ 너트 같은 "맞는 짝"을 규칙으로 선언한다.

**두 관계를 구분한다.**

| 관계 | 뜻 | 근거 |
|---|---|---|
| `matesWith` | 설명서가 함께 조립한다고 적은 쌍 | 근거 구절 (`PassageLink`) |
| `fitsWith` | 규격이 서로 맞는 쌍 | 결합 규칙 (계산) |

둘이 어긋나면(설명서는 결합이라는데 규격이 안 맞음) 설명서 오타나 품목 오등록 후보다.

**규칙은 데이터다.** `MatingRule` 하나가 분류 쌍과 기준 속성을 가진다.

```turtle
mrule:BoltNut a opdm:MatingRule ;
    opdm:fromClass cls:C0101 ; opdm:toClass cls:C0102 ;      # 볼트 ↔ 너트 (하위 분류에도 적용)
    opdm:mateBlockingProperty opdm:threadSize ;              # 호칭이 같아야 후보
    opdm:mateKeyProperty opdm:pitch .                        # 후보 중 피치까지 같아야 맞음
```

| 규칙 | 필수 일치 | 비교 | 비고 |
|---|---|---|---|
| 볼트 ↔ 너트 | `threadSize` | `pitch` | OPMS 너트에는 내경 속성이 없다. 구멍은 호칭이 정하므로 호칭 일치가 내경 일치다 |
| 볼트 ↔ 와셔 | `threadSize` | 없음 | 와셔의 호칭은 맞는 나사의 규격(M8용 = M8) |
| 너트 ↔ 와셔 | `threadSize` | 없음 | |

**판정은 세 가지다.** 필수 일치 속성이 같으면 후보가 되고, 후보 중에서 나눈다.

| 판정 | 조건 | 화면 |
|---|---|---|
| 맞음 | 비교 속성이 모두 같다 | 짝으로 제안 |
| 어긋남 | 비교 속성 중 양쪽에 있는데 값이 다르다 | 이유와 함께 표시 ("호칭 M8 같음, 피치 1.25 ≠ 1.0") |
| 알 수 없음 | 한쪽이 비교 속성을 모른다 | 확인 필요 (맞는다고 하지 않는다) |

호칭이 다른 쌍(M3 ↔ M8)은 후보가 아니다. 어긋남으로 세지 않는다.

**검사로 확인한 것** (`ontology/tests/check_mating.py`, 손으로 쓴 예시 데이터)

- M3 볼트 둘은 M3 보통나사 너트와 맞고, 피치를 모르는 M3 너트는 '알 수 없음'이다.
- M8 볼트는 보통나사 너트(피치 1.25)와 맞고, 가는나사 너트(피치 1.0)는 호칭이 같아도 '어긋남(pitch)'이다.
- 호칭이 같은 6쌍이 맞음 3 · 어긋남 1 · 알 수 없음 2로 빠짐없이 겹침없이 나뉜다.
- 규칙에서 피치를 빼면 질의 변경 없이 호칭만 보는 규칙이 된다. 피치 0.5와 0.50은 같다.
- 설명서가 M8 볼트와 가는나사 너트를 결합한다고 적은 구절(`pl:4`)이 점검 대상으로 잡힌다. 피치를 모르는 너트를 결합한 구절은 충돌로 보지 않는다.
- 육각너트는 너트 규칙에 걸리고, 추론기는 `fitsWith`를 만들지 않는다.

**결정이 필요한 것**

1. **규칙의 원본.** 안 A: OPMS `rules.yaml`에 분류 쌍 규칙 유형(예: `mates_with`)을 더하고 Onto_PDM이 읽는다. 안 B: Onto_PDM이 TTL로 따로 둔다. 속성 이름이 같으므로 두 곳이 어긋나기 쉬워 안 A를 권한다. 다만 OPMS 쪽 결정이다.
2. **피치 채우기.** OPMS의 피치 표(M3~M24 보통 · 가는 나사)를 가져오면 CAD 이름에 피치가 없어도 보통나사로 보고 '알 수 없음'이 줄어든다. 대신 관례로 채운 값(`specSource`)을 표시해야 한다.
3. **추가 규칙.** 강도 등급 짝(8.8 볼트에는 등급 8 이상 너트), 와셔 구멍의 허용 범위(호칭 이상 · 호칭의 몇 배 이하)는 규격서 기준을 받아야 쓸 수 있다. 지금은 넣지 않았다.
4. **CAD 노드에도 적용.** 규칙은 지금 등록 품목에만 걸린다. `inferredClass`로 CAD 노드에도 걸면 뷰어에서 볼트를 누를 때 같은 파일의 맞는 너트 노드를 강조할 수 있다. 다음 단계다.
