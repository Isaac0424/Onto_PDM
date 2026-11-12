"""승인된 변경 지시를 한 번에 그래프에 올린다: 저장소에서 내보내기(`change_export`) → 한 트랜잭션 발행(`changes_publisher`).

두 모듈은 따로 만들어지므로 여기서 함수 안에서 불러온다(import 시점에 서로를 요구하지 않는다).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from neo4j import Driver

if TYPE_CHECKING:
    from onto_pdm.changes.store import ChangeStore
    from onto_pdm.store.base import PdmStore


def export_change_publication(pdm: PdmStore, changes: ChangeStore, order_code: str, *, ontology_version: str | None = None):  # type: ignore[no-untyped-def]
    """승인된 지시 하나의 발행 데이터(`change_contract.ChangePublication`). 승인되지 않았으면 `ValueError`."""
    from onto_pdm.graph.change_export import export_change_publication as _export

    return _export(pdm, changes, order_code, ontology_version=ontology_version)


def publish_change_data(driver: Driver, data) -> dict[str, int]:  # type: ignore[no-untyped-def]
    """`ChangePublication` 을 한 트랜잭션으로 발행한다. 데이터 검사 위반이 있으면 롤백하고 `GraphPublishError` 를 낸다."""
    from onto_pdm.graph.changes_publisher import publish_change_data as _publish

    return _publish(driver, data)


def publish_change_order(driver: Driver, pdm: PdmStore, changes: ChangeStore, order_code: str) -> dict[str, int]:
    """승인된 지시 하나를 내보내고 올린다. 돌려주는 값은 쓴 개수(종류별)."""
    return publish_change_data(driver, export_change_publication(pdm, changes, order_code))


__all__ = ["export_change_publication", "publish_change_data", "publish_change_order"]
