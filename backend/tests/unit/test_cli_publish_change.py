"""`onto-pdm graph publish-change`: 인자 오류 · 승인 전 오류 · 픽스처 지시를 승인한 뒤 올리는 경로(Neo4j 는 가짜로 바꾼다)."""

from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Any

import pytest
from typer.testing import CliRunner

import onto_pdm.graph as graph_pkg
from onto_pdm import cli
from tests.unit.changes_helpers import StubReader

runner = CliRunner()


def test_help_lists_the_command() -> None:
    r = runner.invoke(cli.app, ["graph", "publish-change", "--help"])
    assert r.exit_code == 0
    assert "--fixture" in r.output and "--variant" in r.output


def test_without_fixture_it_refuses_because_pg_is_not_connected() -> None:
    r = runner.invoke(cli.app, ["graph", "publish-change", "CO-2026-0002"])
    assert r.exit_code == 2
    assert "PG" in r.output


def test_unknown_variant_is_an_argument_error() -> None:
    r = runner.invoke(cli.app, ["graph", "publish-change", "CO-2026-0002", "--fixture", "brk-m8", "--variant", "nope"])
    assert r.exit_code == 2


def test_unknown_order_is_reported_without_touching_neo4j(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("onto_pdm.opms.reader_from_env", lambda *a, **k: StubReader())
    monkeypatch.setattr(cli, "_driver", lambda *a, **k: pytest.fail("Neo4j 에 접속하면 안 된다"))
    r = runner.invoke(cli.app, ["graph", "publish-change", "CO-2026-0999", "--fixture", "brk-m8"])
    assert r.exit_code == 1
    assert "CHANGE_NOT_FOUND" in r.output


def test_fixture_order_is_approved_then_published(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, str, str]] = []

    @contextmanager
    def fake_driver(*a: Any, **k: Any):  # type: ignore[no-untyped-def]
        yield "DRIVER"

    def fake_publish(driver: Any, pdm: Any, changes: Any, order_code: str) -> dict[str, int]:
        order = changes.get_order(order_code)
        calls.append((driver, order_code, order.status))
        return {"targets": 1}

    monkeypatch.setattr("onto_pdm.opms.reader_from_env", lambda *a, **k: StubReader())
    monkeypatch.setattr(cli, "_driver", fake_driver)
    monkeypatch.setattr(graph_pkg, "publish_change_order", fake_publish)
    r = runner.invoke(cli.app, ["graph", "publish-change", "CO-2026-0002", "--fixture", "brk-m8", "--variant", "sc2"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.output.strip().splitlines()[-1]) == {"targets": 1}
    assert calls == [("DRIVER", "CO-2026-0002", "implemented")]         # 서비스의 승인 경로를 거쳐 implemented 가 됐다
