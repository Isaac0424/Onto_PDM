"""변경 지시 발행 데이터의 모양 — 내보내는 쪽(`change_export.py`)과 올리는 쪽(`changes_publisher.py`)이 맞추는 계약.

내보내는 쪽은 PDM 저장소(`PdmStore` + `ChangeStore`)에서 이 모양의 dict 를 만들고, 올리는 쪽은 이 dict 만 보고 Cypher 를 돌린다.
- 시각은 ISO 8601 문자열(타임존 포함), 날짜는 `YYYY-MM-DD` 문자열. Cypher 가 `datetime()` · `date()` 로 바꾼다.
- 키 문자열은 neo4j/changes-schema.cypher 의 고유 제약과 같다: `<지시 코드>#<id>` 꼴.
- 개정은 `pdm_revision_id`(정수)로 가리킨다. 저장소에서 (품목, 개정 라벨) → id 를 찾는 일은 내보내는 쪽이 한다.
- 승인된 지시(`approved` · `implemented`)만 내보낸다. 아니면 내보내는 쪽이 `ValueError` 를 낸다.
- `base` 는 지시가 가리키는 품목 · 개정 · BOM 을 `export_publication` 모양으로 담은 것이다(올리는 쪽이 먼저 발행해서 CHANGES · RESULTED_IN 같은 관계의 끝점이 있게 한다).
"""

from __future__ import annotations

from typing import Any, Literal, TypedDict

AffectsKind = Literal["joint", "revision", "work_order", "po", "stock", "none"]


class RequestRow(TypedDict):
    code: str
    title: str
    reason: str
    origin: str
    status: str
    requested_by: str
    requested_at: str
    product_code: str | None


class OrderRow(TypedDict):
    code: str
    status: str                     # approved | implemented
    product_code: str | None
    approved_by: str
    approved_at: str
    approved_run_id: int
    ontology_version: str           # 승인된 분석 실행(approved_run_id)이 본 온톨로지 버전


class ScopeRow(TypedDict):
    scope_key: str                  # 대상의 범위: '<target_key>' (범위가 여럿이면 '<target_key>#<scope id>')
    effective_from: str | None
    effective_to: str | None
    site: str | None
    lot_nos: list[str] | None
    serial_from: int | None
    serial_to: int | None
    applies: str                    # new | old
    note: str | None


class TargetRow(TypedDict):
    target_key: str                 # '<지시 코드>#<change_target.id>'
    target_id: int
    change_kind: str
    item_no: str
    from_revision: str | None
    to_revision: str | None
    parent_revision: str | None
    replacement_item_no: str | None
    before_json: str
    after_json: str
    note: str
    changes_revision_id: int | None     # CHANGES: 바꾸는 품목의 현재 개정
    in_parent_revision_id: int | None   # IN_PARENT: 줄이 들어 있는 조립품 개정
    replaces_item_id: int | None        # REPLACES: 교체할 새 품목
    result_revision_id: int | None      # RESULTED_IN: 승인으로 생긴 새 개정(교체 · BOM 편집이면 조립품의 새 개정)
    cascade_revision_id: int | None     # CASCADES_TO: 상위 조립품에 연쇄로 생긴 새 개정
    scopes: list[ScopeRow]


class FindingRow(TypedDict):
    finding_key: str                # '<지시 코드>#<run id>#<finding id>'
    finding_id: int
    run_id: int
    kind: str
    subject_type: str
    subject_ref: str
    severity: str
    verdict: str | None
    reason_code: str
    summary: str
    basis_ontology_version: str
    basis_rule_id: str | None
    basis_as_of: str
    computed_at: str
    temporary: bool
    approximate: bool
    inputs_json: str
    required: float | None
    actual: float | None
    gap: float | None
    scope_class: str | None
    suggested_disposition: str | None
    affects_kind: AffectsKind
    affects_ref: str | None         # joint_key | wo_no | po_line_key | lot_key (revision 이면 None)
    affects_revision_id: int | None  # affects_kind == 'revision' 일 때
    caused_by_target_key: str | None
    supersedes_key: str | None      # 이 발견이 대체하는 이전 실행의 finding_key


class DispositionRow(TypedDict):
    disposition_key: str            # '<지시 코드>#<disposition id>'
    disposition_id: int
    finding_key: str
    finding_kind: str
    action: str
    reason: str
    decided_by: str
    decided_at: str
    finding_severity: str           # 결정할 때 본 영향의 값
    finding_reason_code: str
    scope: ScopeRow | None          # 처분이 자기 범위로 덮어쓰는 경우


class ReviewRow(TypedDict):
    review_key: str                 # '<지시 코드>#<change_review id>'
    function: str
    verdict: str
    reviewer: str
    comment: str
    run_id: int
    reviewed_at: str


class RevisionAttrRow(TypedDict):
    attr_key: str                   # '<pdm_revision_id>|<key>'
    revision_id: int
    key: str
    value: float
    unit: str
    source: str
    confirmed: bool
    approximate: bool


class JointRow(TypedDict):
    joint_key: str                  # '<조립품 pdm_revision_id>|<name>'
    assembly_revision_id: int
    name: str
    bolt_count: int
    washers_per_bolt: int
    source: str
    confirmed: bool
    bolt_item_id: int
    nut_item_id: int
    washer_item_id: int | None
    clamped: list[dict[str, Any]]   # [{item_id: int, stack_order: int}] 순서 포함


class WorkOrderRow(TypedDict):
    wo_no: str
    status: str
    lot_no: str | None
    serial_from: int | None
    serial_to: int | None
    site: str | None
    qty_planned: float
    qty_done: float
    start_date: str | None
    due_date: str | None
    process_rev: str | None
    source_system: str              # ERP | MES | fixture
    as_of: str
    uses_bom_revision_id: int | None


class PurchaseOrderLineRow(TypedDict):
    po_line_key: str                # '<po_no>/<line_no>'
    po_no: str
    line_no: int
    ordered_rev: str | None
    qty_ordered: float
    qty_received: float
    qty_open: float
    site: str | None
    status: str
    source_system: str
    as_of: str
    item_id: int


class StockLotRow(TypedDict):
    lot_key: str                    # '<lot_no>|<item_no>'
    lot_no: str
    qty_on_hand: float
    qty_allocated: float
    site: str | None
    status: str
    source_system: str
    as_of: str
    item_id: int


class ExternalRows(TypedDict):
    work_orders: list[WorkOrderRow]
    purchase_order_lines: list[PurchaseOrderLineRow]
    stock_lots: list[StockLotRow]


class ChangePublication(TypedDict):
    base: dict[str, Any]            # PdmStore.export_publication(product_code) 의 결과
    request: RequestRow
    order: OrderRow
    targets: list[TargetRow]
    findings: list[FindingRow]      # 승인된 분석 실행(approved_run_id)의 발견 + 그것이 SUPERSEDES 하는 이전 실행 발견
    dispositions: list[DispositionRow]
    reviews: list[ReviewRow]
    revision_attrs: list[RevisionAttrRow]
    joints: list[JointRow]
    external: ExternalRows          # 발견이 AFFECTS 로 가리키는 사본만


__all__ = [
    "AffectsKind", "RequestRow", "OrderRow", "ScopeRow", "TargetRow", "FindingRow", "DispositionRow", "ReviewRow",
    "RevisionAttrRow", "JointRow", "WorkOrderRow", "PurchaseOrderLineRow", "StockLotRow", "ExternalRows", "ChangePublication",
]
