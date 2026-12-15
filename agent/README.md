# 문서 기반 온톨로지 설계 에이전트

문서를 읽고 **분류 클래스, 관계 정의(domain/range), 개체, 개체 사이의 관계**를 제안하는 Python LangGraph 프로그램이다. 기존 `ontology/core.ttl`과 `shapes-taxonomy.ttl`을 재사용한다. Claude 공식 SDK의 구조화 출력으로 초안을 받고 코드로 검증한다.

```mermaid
flowchart TD
  A[PDF · TXT · MD · PDM doc_chunk JSON] --> B[텍스트 구절과 출처 ID 보존]
  B --> C[기존 TBox + 선택적 CAD·이미지 목록]
  C --> D[Claude: 분류 · 관계 · 개체 초안]
  D --> E[근거 · 참조 · domain/range · SHACL 검증]
  E -- 첫 실패: 오류 전달 --> D
  E -- 두 번째 실패 --> F[validation_failed 결과 저장]
  E -- 통과 --> G[LangGraph interrupt: 검토 대기]
  G --> H[SQLite 체크포인트에서 재개]
  H --> I[수락 또는 반려 기록 + JSON · Turtle]
```

## 실행

저장소 루트에서 Python 3.12로 실행한다. Windows PowerShell 예시이며 macOS/Linux에서는 `.venv/Scripts/python`을 `.venv/bin/python`으로 바꾼다.

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r agent/requirements.txt
```

루트 `.env` 또는 프로세스 환경에 `ANTHROPIC_API_KEY`를 설정한다. 설정 항목은 [`.env.example`](../.env.example)에 있다. `ONTOLOGY_MODEL` 기본값은 기존 설계의 `claude-opus-5-5`이며 `--model`로 바꿀 수 있다. 키가 없으면 모델 호출 전에 명확한 오류로 종료한다.

```powershell
# 제공된 예시 사양서와 CAD·이미지 식별자 사용 (실제 Claude API 호출)
.venv/Scripts/python -m agent run agent/examples/robot-doc-chunks.json --assets agent/examples/assets.json

# 실제 문서 여러 개. 기존 사내 분류를 TTL로 함께 제공할 수 있다.
.venv/Scripts/python -m agent run specs/manual.pdf specs/assembly.md --taxonomy ontology/company-taxonomy.ttl

# 출력된 run_id로 결과 확인 및 검토 (API 키 없이 가능)
.venv/Scripts/python -m agent show <run_id>
.venv/Scripts/python -m agent review <run_id> --decision accept --reviewer "김검토" --note "정의와 원문 근거 확인"
.venv/Scripts/python -m agent review <다른_run_id> --decision reject --reviewer "김검토" --note "관계 정의 수정 필요"
```

`--store 경로`는 `run/show/review` 앞에 넣는다. 기본 저장소는 git에서 제외되는 `agent/.runs/`다. 같은 저장소를 지정하면 프로세스를 종료한 뒤에도 검토를 이어간다. `show`는 체크포인트에서 결과 파일을 다시 만든다.

실행 결과:

| 파일 | 내용 |
|---|---|
| `checkpoints.sqlite` | 문서, TBox 스냅샷, 모델 출력, 재시도와 검토 상태 |
| `<run_id>/result.json` | 클래스·관계·개체·근거·연결 제안, 검증 결과, 검토자와 시각 |
| `<run_id>/proposal.ttl` | 검증을 통과한 초안 TBox/ABox 및 문서·자산 연결, 구절과 인용문 |
| `<run_id>/tbox-snapshot.ttl` | 해당 실행이 기준으로 삼은 기존 온톨로지 |

`proposal.ttl`은 `pending_review`일 때부터 생성되고 반려 후에도 검토 기록으로 남는다. 사용 여부는 반드시 `result.json`의 상태를 확인한다. `accepted`는 **로컬 초안의 수락**이다. PDM 품목 승인·품번 발급·GraphDB 발행은 별도 과정이다. 기존 운영 온톨로지나 DB를 자동 수정하지 않는다.

종료 코드는 정상·검토 대기·검토 완료 `0`, 입력·API 오류 `1`, 두 번의 검증 실패 `2`다. API 장애는 자동 SDK 재시도 후 중단된다. 이 경우 `run`으로 새 실행을 시작한다.

## 입력과 검증

- PDF는 텍스트 추출 가능한 문서를 지원하고 페이지 번호를 남긴다. 텍스트 없는 페이지가 있으면 OCR 결과를 먼저 준비하도록 오류를 반환한다. DOCX와 이미지 OCR은 현재 지원하지 않는다.
- TXT/MD는 UTF-8이다. 원본 해시와 페이지·구절 위치로 근거 ID를 만든다. 긴 텍스트는 겹치는 구절로 나눈다.
- PDM JSON은 `[{"id":101,"document_file_id":17,"page_no":1,"body":"원문"}]` 형태다. 기존 `doc_chunk` ID를 `pdm-101`로 보존한다. DB에서 이미 추출한 구절을 재사용할 수 있다.
- 파일당 20 MiB, PDF 300쪽, 한 실행의 전체 구절 12만 자, 추가 TBox 12만 자 이내다. 한도를 넘으면 일부만 조용히 버리지 않고 입력을 나누도록 오류를 반환한다.
- 모든 제안의 `evidence`가 실제 구절 ID와 정확한 원문 인용을 가져야 한다. 인용문이 주장을 의미상 뒷받침하는지는 사람이 검토해야 한다.
- 클래스의 부모는 기존 `Item`/`Material` 계열 클래스 하나다. 새 클래스·관계의 운영 IRI 재정의, 중복, 잘못된 참조, 관계 domain/range 불일치를 거부한다. 규격을 클래스 이름으로 만든 경우 기존 SHACL 규칙에 따라 경고를 남긴다.
- 표준 사전을 별도로 내려받지 않는다. 실제 사내·표준 분류는 `--taxonomy`로 제공해야 재사용할 수 있다.

## CAD·이미지 연결

[`ontology/media.ttl`](../ontology/media.ttl)에 `DigitalAsset`, `CadNode`, `ImageRegion`, `hasRepresentation`을 추가했다. [`examples/assets.json`](examples/assets.json)은 최소 연결 목록이다.

```text
문서 근거 ──→ 감속기 개체 ──hasRepresentation──→ CAD 파일 31 / R00 / 노드 경로
                     └──hasRepresentation──→ 이미지 파일 32 / R00 / 영역
```

CAD는 `document_file_id + revision + node_id`, 이미지는 `document_file_id + revision + bbox`로 식별한다. `bbox`는 `[x, y, width, height]`, 각각 이미지 크기 기준 0~1이다. `bbox=null`은 이미지 전체를 뜻한다. 같은 이름의 부품이라도 다른 파일·리비전·노드와 섞이지 않는다. 파일 URL은 읽거나 다운로드하지 않는다.

**현재는 주어진 자산 목록과 문서 근거로 연결을 제안한다. 이미지 내용 인식이나 CAD 형상 분석을 수행하지 않는다.** 개체 IRI는 실행 안에서만 유효한 임시 식별자다. 실제 PDM에 연결할 때는 확인한 `item.iri_key`로 매핑하고, CAD 노드에는 뷰어가 재로드되어도 유지되는 식별자를 사용한다. 확정 전 품번이나 클래스 코드로 개체를 합치지 않는다.

## 기존 코드 분석과 연결 지점

| 기존 코드 | 현재 역할 | 이 프로그램과의 연결 |
|---|---|---|
| `src/core.js`, `src/studio.js` | STEP 구조·문서 구절 추출, 3D 선택 | 나중에 선택 노드의 안정적 ID를 자산 목록으로 전달 |
| `db/schema.sql` | `doc_chunk`, `cad_product`, `class_proposal`, 승인 규칙 | 지금은 `doc_chunk` JSON 입력. 운영 연동은 `class_agent` 권한으로 제안만 기록 |
| `ontology/core.ttl` | 품목·재료·BOM 의미 정의 | 기존 클래스를 우선 재사용, 스냅샷 고정 |
| `ontology/shapes-taxonomy.ttl` | 새 분류 검증 | pySHACL로 그대로 실행 |
| `web/src/api/mock/`, 관리자 페이지 | 브라우저 목 데이터와 분류 검토 | 서버 API와 인증이 연결된 뒤 검토 대기 목록·resume 연결 |
| `server/claude-endpoint.mjs` | 뷰어 이름·설명 생성 | 그대로 유지. 새 Python 그래프는 별도 실행 |

이 버전의 범위는 문서 기반 온톨로지 설계다. 기존 설계 7장의 **품목 중복 검색, 등록 요청 DB 저장, GraphDB 검색·발행, 관리자 웹 연결**은 아직 구현하지 않았다. 관계 제안은 기존 `class_proposal` 테이블과 일대일로 대응하지 않으므로 운영 연동 때 관계 검토 저장 구조도 필요하다.

SQLite 검토는 로컬 사용자용이며 `reviewer`는 기록용 이름이다. 서버용 권한 검사가 아니다. 서비스로 연결할 때 PDM의 관리자 인증과 Postgres 체크포인터를 사용해야 한다. 수정·기존 분류로 병합하는 검토 UI는 아직 없으며, 반려 후 입력 또는 기존 분류를 보완해 새 실행을 만든다.

## 데이터와 추적

라이브 실행은 문서 본문·TBox·자산 메타데이터를 Anthropic API로 전송한다. 이미지 바이트와 CAD 파일 자체는 전송하지 않는다. `.env.example`의 LangSmith 추적 기본값은 꺼져 있고 입력·출력 숨김은 켜져 있다. 추적이 필요하면 `LANGSMITH_TRACING=true`와 API 키·프로젝트를 설정한다. `agent_run_id` 메타데이터로 그래프 추적과 결과를 연결한다.

로컬 SQLite·결과 파일에는 원문이 저장된다. 사내 자료에 맞는 저장소 접근 권한을 적용하고, `--store`를 변경하면 해당 경로도 git에서 제외한다.

## 테스트

```powershell
.venv/Scripts/python -m unittest discover -s agent/tests -v
.venv/Scripts/python ontology/tests/check_ontology.py
```

테스트는 실제 LangGraph와 SQLite를 사용한다. 모델 호출은 주입하거나 HTTP를 대체하므로 키·네트워크·API 비용이 필요 없다. 원문 검증, 관계 타입 오류, 중복, 한 번의 수정, 검토 재개, CAD·이미지 식별자, 공식 Anthropic SDK의 구조화 요청·응답을 확인한다. 실모델의 분류 품질은 별도 평가가 필요하다.

구현 참고: [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api), [interrupt와 재개](https://docs.langchain.com/oss/python/langgraph/interrupts), [Anthropic 구조화 출력](https://platform.claude.com/docs/en/build-with-claude/structured-outputs).
