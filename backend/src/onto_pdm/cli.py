"""onto-pdm 명령줄: 계약 내보내기, 서버 실행, Neo4j 그래프 초기화 · 발행."""

from __future__ import annotations

import json
import sys
from typing import Annotated

import typer

app = typer.Typer(no_args_is_help=True, help="Onto PDM 백엔드")
contracts_app = typer.Typer(no_args_is_help=True, help="계약(JSON Schema · 예시) 생성")
graph_app = typer.Typer(no_args_is_help=True, help="Neo4j 그래프 (PdmItem 모델)")
app.add_typer(contracts_app, name="contracts")
app.add_typer(graph_app, name="graph")


@contracts_app.command("export")
def contracts_export(check: Annotated[bool, typer.Option("--check", help="쓰지 않고 커밋된 생성물이 최신인지만 본다")] = False) -> None:
    from onto_pdm import contract_export

    if check:
        old = contract_export.stale()
        if old:
            typer.echo("최신이 아닌 계약 파일: " + ", ".join(old) + "\n`onto-pdm contracts export` 로 다시 만드세요.", err=True)
            raise typer.Exit(1)
        typer.echo("계약 생성물이 최신입니다")
        return
    for path in contract_export.write():
        typer.echo(f"wrote {path}")


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8100) -> None:
    """개발 서버 (인메모리 시드 저장소)."""
    import uvicorn

    uvicorn.run("onto_pdm.api.app:app", host=host, port=port)


def _driver(uri: str, user: str | None, password: str | None):  # type: ignore[no-untyped-def]
    from neo4j import GraphDatabase

    auth = (user, password) if user and password else None
    return GraphDatabase.driver(uri, auth=auth)


@graph_app.command("init")
def graph_init(
    uri: Annotated[str, typer.Option(envvar="NEO4J_URI")] = "bolt://127.0.0.1:7687",
    user: Annotated[str | None, typer.Option(envvar="NEO4J_USER")] = None,
    password: Annotated[str | None, typer.Option(envvar="NEO4J_PASSWORD")] = None,
) -> None:
    """neo4j/schema.cypher 의 제약 · 인덱스를 적용한다 (IF NOT EXISTS 라 여러 번 해도 된다)."""
    from onto_pdm.graph import apply_schema

    with _driver(uri, user, password) as driver:
        n = apply_schema(driver)
    typer.echo(f"{n}개 문장을 적용했습니다")


@graph_app.command("publish")
def graph_publish(
    product: Annotated[str, typer.Argument(help="제품 코드 (예: HCR3A)")],
    uri: Annotated[str, typer.Option(envvar="NEO4J_URI")] = "bolt://127.0.0.1:7687",
    user: Annotated[str | None, typer.Option(envvar="NEO4J_USER")] = None,
    password: Annotated[str | None, typer.Option(envvar="NEO4J_PASSWORD")] = None,
) -> None:
    """시드 저장소의 제품 승인 BOM 을 Neo4j 에 발행한다 (PdmItem 모델 B, MERGE 멱등)."""
    from onto_pdm.graph import GraphPublishError, publish_product
    from onto_pdm.store import InMemoryPdmStore

    store = InMemoryPdmStore()
    try:
        with _driver(uri, user, password) as driver:
            counts = publish_product(driver, store, product)  # 승인본만 나간다 (작업중 · 검토중은 내보내지 않는다)
    except GraphPublishError as e:
        typer.echo(f"{e.code}: {e}", err=True)
        raise typer.Exit(1) from e
    typer.echo(json.dumps(counts, ensure_ascii=False))


@graph_app.command("publish-rules")
def graph_publish_rules(
    uri: Annotated[str, typer.Option(envvar="NEO4J_URI")] = "bolt://127.0.0.1:7687",
    user: Annotated[str | None, typer.Option(envvar="NEO4J_USER")] = None,
    password: Annotated[str | None, typer.Option(envvar="NEO4J_PASSWORD")] = None,
) -> None:
    """rules/ 의 조립 규칙을 Neo4j 에 발행한다 (:AssemblyRule 등 PDM 소유 라벨, OPMS 의 :Class 는 읽기만, MERGE 멱등)."""
    from onto_pdm.graph import GraphPublishError, apply_rules_schema, export_rules, publish_rules_data
    from onto_pdm.rulebook import RulebookStore

    snap = RulebookStore.from_env().snapshot()
    if snap.state != "ok" or snap.book is None:
        typer.echo(f"rulebook_{snap.state}: {snap.message}", err=True)  # 검증에 실패한 규칙집은 내보내지 않는다
        raise typer.Exit(1)
    try:
        with _driver(uri, user, password) as driver:
            apply_rules_schema(driver)
            counts = publish_rules_data(driver, export_rules(snap.book))
    except GraphPublishError as e:
        typer.echo(f"{e.code}: {e}", err=True)
        raise typer.Exit(1) from e
    typer.echo(json.dumps(counts, ensure_ascii=False))


_DISPOSITION_FOR = {"work_order": "apply_new", "purchase_order_line": "amend", "stock_lot": "use_up"}


def _approve_fixture_order(service, pdm, code: str) -> None:  # type: ignore[no-untyped-def]
    """시험용 픽스처 지시를 서비스의 정식 경로로 승인한다(분석 → 처분 → 제출 → 검토 → 승인). 시험 · 시연 전용이다."""
    from onto_pdm.contracts import ChangeReviewIn, ChangeScopeIn, ChangeScopesIn, ChangeTargetIn, DispositionIn
    from onto_pdm.store.base import Session

    lee, choi = Session(user=pdm.find_user("lee")), Session(user=pdm.find_user("choi"))
    if code == "CO-2026-0002" and not any(t.change_kind == "replace" for t in service.get_detail(lee, code).targets):
        # SC-2: 상판만 12 mm 로 키우면 그립 부족(blocked)이라 승인할 수 없다 — 볼트를 플랜지 M8x40 으로 바꾸는 대상을 더한 구성이 승인 가능한 안이다
        tid = service.add_target(lee, code, ChangeTargetIn(change_kind="replace", item_no="P-00000000001", replacement_item_no="P-00000000015",
                                                           parent_revision="R00")).id
        service.set_scope(lee, code, tid, ChangeScopesIn(scopes=[ChangeScopeIn(site=s, serial_from=71, effective_from="2026-12-01") for s in ("S1", "S2")]))
    run = service.run_impact(lee, code)
    for f in run.findings:
        if f.severity == "affected":
            action = _DISPOSITION_FOR.get(f.kind, "review_with_design")
            service.put_disposition(lee, code, f.id, DispositionIn(action=action, reason="시험 결정(픽스처 자동 승인)"))
    service.submit(lee, code)
    for who, function in ((lee, "design"), (choi, "purchasing"), (choi, "production")):
        service.add_review(who, code, ChangeReviewIn(function=function, verdict="approve"))
    service.approve(choi, code)


@graph_app.command("publish-change")
def graph_publish_change(
    order: Annotated[str, typer.Argument(help="승인된 변경 지시 코드 (예: CO-2026-0002)")],
    fixture: Annotated[str | None, typer.Option(help="시험용 세계를 메모리에 올린다 (brk-m8). 앱 데이터가 아니다")] = None,
    variant: Annotated[str, typer.Option(help="--fixture 일 때의 변형: base | sc1 | sc2")] = "sc2",
    uri: Annotated[str, typer.Option(envvar="NEO4J_URI")] = "bolt://127.0.0.1:7687",
    user: Annotated[str | None, typer.Option(envvar="NEO4J_USER")] = None,
    password: Annotated[str | None, typer.Option(envvar="NEO4J_PASSWORD")] = None,
) -> None:
    """승인된 변경 지시(영향 발견 · 처분 · 검토 · 적용 범위 포함)를 Neo4j 에 올린다 (MERGE 멱등, 검사 위반이면 롤백).

    아직 PG 저장소가 연결되지 않아 `--fixture brk-m8` 일 때만 지시를 읽을 수 있다. 픽스처 지시는 서비스의 승인 경로로 승인한 뒤 올린다.
    """
    from onto_pdm.changes.fixtures import brk_m8, empty_seed
    from onto_pdm.changes.service import ChangeService
    from onto_pdm.changes.store import InMemoryChangeStore
    from onto_pdm.errors import ApiException
    from onto_pdm.graph import GraphPublishError, publish_change_order
    from onto_pdm.opms import reader_from_env
    from onto_pdm.store.memory import InMemoryPdmStore

    if fixture != brk_m8.FIXTURE_NAME:
        typer.echo("PG 저장소가 아직 연결되지 않았어요. `--fixture brk-m8` 로 시험용 세계를 올려서 쓰세요.", err=True)
        raise typer.Exit(2)
    pdm, changes = InMemoryPdmStore(empty_seed()), InMemoryChangeStore()
    try:
        brk_m8.load_brk_m8(pdm, changes, variant)  # type: ignore[arg-type]
    except ValueError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(2) from e
    opms = reader_from_env()
    try:
        service = ChangeService(pdm, changes, opms)
        got = changes.get_order(order)
        if got is None:
            typer.echo(f"CHANGE_NOT_FOUND: {order} 이(가) 없습니다", err=True)
            raise typer.Exit(1)
        if got.status not in ("approved", "implemented"):
            _approve_fixture_order(service, pdm, order)
        with _driver(uri, user, password) as driver:
            counts = publish_change_order(driver, pdm, changes, order)
    except ApiException as e:
        typer.echo(f"{e.code}: {e}", err=True)
        raise typer.Exit(1) from e
    except GraphPublishError as e:
        typer.echo(f"{e.code}: {e}", err=True)
        raise typer.Exit(1) from e
    finally:
        opms.close()
    typer.echo(json.dumps(counts, ensure_ascii=False))


def main() -> None:  # pragma: no cover
    sys.exit(app())
