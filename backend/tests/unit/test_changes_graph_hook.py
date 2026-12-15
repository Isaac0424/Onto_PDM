"""승인 뒤 그래프 발행 훅: 승인되면 올리고, 실패해도 승인은 유지하고, 훅이 없으면 아무것도 하지 않고, 재시도할 수 있다. 가짜 발행기만 쓴다(Neo4j 불필요)."""

from __future__ import annotations

import pytest

from onto_pdm.api.app import create_app
from onto_pdm.changes.models import ChangeErrorCode
from onto_pdm.errors import ApiException
from tests.unit.changes_api_helpers import SC2, World, make_world, session
from tests.unit.test_changes_service import _approve_sc2


class FakePublisher:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[str] = []
        self.fail = fail

    def __call__(self, order_code: str) -> dict[str, int]:
        self.calls.append(order_code)
        if self.fail:
            raise RuntimeError("neo4j 에 닿지 못했어요")
        return {"targets": 3, "findings": 9}


def _world(pub: FakePublisher | None) -> World:
    w = make_world("sc2")
    w.service._graph_publisher = pub
    return w


def _actions(w: World) -> list[str]:
    return [a["action"] for a in w.service.audit]


def test_approve_publishes_the_order_to_the_graph() -> None:
    pub = FakePublisher()
    w = _world(pub)
    _approve_sc2(w)
    assert pub.calls == ["CO-2026-0002"]
    assert _actions(w)[-2:] == ["change.approve", "change.graph_published"]
    assert w.service.audit[-1]["counts"] == {"targets": 3, "findings": 9}


def test_publish_failure_does_not_undo_the_approval() -> None:
    pub = FakePublisher(fail=True)
    w = _world(pub)
    _approve_sc2(w)                                                   # 승인 호출이 200 으로 끝난다
    detail = w.service.get_detail(session(w, "choi"), SC2)
    assert detail.order is not None and detail.order.status == "implemented" and detail.order.approved_run_id is not None
    assert _actions(w)[-2:] == ["change.approve", "change.graph_publish_failed"]
    assert "neo4j 에 닿지 못했어요" in w.service.audit[-1]["error"]


def test_no_hook_means_nothing_is_published() -> None:
    w = _world(None)
    _approve_sc2(w)
    assert not any(a.startswith("change.graph") for a in _actions(w))
    with pytest.raises(ApiException) as e:
        w.service.publish_to_graph(session(w, "choi"), SC2)
    assert (e.value.status, e.value.code) == (503, "GRAPH_NOT_CONFIGURED")


def test_retry_after_a_failed_publish() -> None:
    pub = FakePublisher(fail=True)
    w = _world(pub)
    _approve_sc2(w)
    pub.fail = False
    counts = w.service.publish_to_graph(session(w, "choi"), SC2)
    assert counts == {"targets": 3, "findings": 9}
    assert pub.calls == ["CO-2026-0002", "CO-2026-0002"]
    assert _actions(w)[-1] == "change.graph_published"


def test_retry_before_approval_is_409() -> None:
    pub = FakePublisher()
    w = _world(pub)
    with pytest.raises(ApiException) as e:
        w.service.publish_to_graph(session(w, "choi"), SC2)
    assert (e.value.status, e.value.code) == (409, ChangeErrorCode.CHANGE_NOT_APPROVED)
    assert pub.calls == []


def test_retry_needs_approver_or_admin() -> None:
    w = _world(FakePublisher())
    _approve_sc2(w)
    with pytest.raises(ApiException) as e:
        w.service.publish_to_graph(session(w, "lee"), SC2)
    assert (e.value.status, e.value.code) == (403, ChangeErrorCode.FORBIDDEN)


# ------------------------------------------------------------------ 앱: 환경변수가 없으면 훅을 연결하지 않는다


@pytest.mark.parametrize("env", [
    {},
    {"PDM_NEO4J_URI": "bolt://127.0.0.1:1"},                                   # URI 만 있고 켜지 않음
    {"PDM_GRAPH_PUBLISH": "1"},                                                # 켰지만 URI 없음
    {"PDM_GRAPH_PUBLISH": "0", "PDM_NEO4J_URI": "bolt://127.0.0.1:1"},
])
def test_app_does_not_wire_the_hook_by_default(env: dict[str, str]) -> None:
    app = create_app(env=env)
    assert app.state.change_service._graph_publisher is None


def test_app_wires_the_hook_only_when_enabled_and_does_not_connect_at_startup() -> None:
    app = create_app(env={"PDM_GRAPH_PUBLISH": "1", "PDM_NEO4J_URI": "bolt://127.0.0.1:1", "PDM_NEO4J_PASSWORD": "secret", "PDM_NEO4J_USER": "u"})
    assert app.state.change_service._graph_publisher is not None            # 드라이버는 처음 올릴 때 만든다 — 시작해도 접속하지 않는다
    app.state.graph_close()                                                 # 아직 만들지 않았으니 아무 일도 없다
