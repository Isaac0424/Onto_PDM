"""변경 지시 → Neo4j 발행 데이터(`graph.change_export`). 승인까지 간 SC-2 · SC-3 을 서비스로 만들어 내보낸 결과를 본다.

읽기만 하는지(저장소가 바뀌지 않는지), 키 형식이 neo4j/changes-schema.cypher 와 같은지, 외부 사본이 AFFECTS 대상만인지,
승인 전 지시는 거부하는지를 확인한다. 시각은 고정 시계(`World.clock`)라 결과가 같다. 데이터는 시험 픽스처(`source_system='fixture'`)다.
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

import pytest

from onto_pdm.changes.fixtures import BOLT, FLANGE_BOLT, ITEM_MODULE, ITEM_SET, ITEM_TOP, NUT, WASHER
from onto_pdm.changes.models import StockLot
from onto_pdm.graph.change_export import export_change_publication
from tests.unit.changes_api_helpers import CHOI, LEE, SC2, World, findings, make_world, run_impact, url

REVIEWS = ((LEE, "design"), (CHOI, "purchasing"), (CHOI, "production"))
SC3 = "CR-2026-0001"      # base 변형에는 요청이 없어서 시험이 만든 첫 요청(1번)이다


def _approve_sc2() -> tuple[World, str]:
    """상판 8 → 12 mm + 볼트를 플랜지 M8×40 으로 교체(와셔는 그대로) → 승인. 1차 분석(그립 부족 blocked)과 2차 분석이 모두 남는다."""
    w = make_world("sc2")
    w.changes.upsert_stock_lot(StockLot(                                                    # 구 볼트 재고(시험용 사본): 교체하면 처분 대상이 된다
        source_system="fixture", as_of=w.clock[0], lot_no="LT-B-01", item_no=BOLT, item_rev="R00", site="S1", qty_on_hand=500))
    first = run_impact(w, SC2)
    assert findings(first, kind="fit_grip")[0]["severity"] == "blocked"
    t = w.client.post(url(f"/changes/{SC2}/targets"), headers=LEE, json={
        "change_kind": "replace", "item_no": BOLT, "replacement_item_no": FLANGE_BOLT, "parent_revision": "R00", "note": "플랜지볼트로 교체"}).json()
    w.client.put(url(f"/changes/{SC2}/targets/{t['id']}/scope"), headers=LEE, json={"scopes": [
        {"site": "S1", "serial_from": 71, "effective_from": "2026-12-01"}, {"site": "S2", "serial_from": 71, "effective_from": "2026-12-01"}]})
    second = run_impact(w, SC2)
    assert w.client.post(url(f"/changes/{SC2}/submit"), headers=LEE).status_code == 200
    scope_id = w.changes.list_targets("CO-2026-0002")[0].scopes[0].id
    for f in findings(second, severity="affected"):
        action = {"work_order": "apply_new", "purchase_order_line": "amend", "stock_lot": "use_up"}[f["kind"]]
        body: dict[str, Any] = {"action": action, "reason": "시험 결정"}
        if f["kind"] == "work_order":                                                       # 처분이 자기 범위를 가진다(일련번호 71 이후만)
            body = {"action": "apply_new", "reason": "시작 전이라 새 개정", "scope_id": scope_id}
        assert w.client.put(url(f"/changes/{SC2}/dispositions/{f['id']}"), headers=LEE, json=body).status_code == 200
    for who, fn in ((LEE, "design"), (CHOI, "production")):
        assert w.client.post(url(f"/changes/{SC2}/reviews"), headers=who, json={"function": fn, "verdict": "approve"}).status_code == 201
    done = w.client.post(url(f"/changes/{SC2}/approve"), headers=CHOI)
    assert done.status_code == 200, done.text
    return w, "CO-2026-0002"


def _approve_sc3() -> tuple[World, str]:
    """볼트 도면에 검사 조건을 더한다(규격 값 그대로 = 같은 품번의 새 개정). 전체 범위 → 이전 개정은 obsolete."""
    w = make_world("base")
    code = w.client.post(url("/changes"), headers=LEE, json={"title": "볼트 도면 검사 조건", "reason": "수입 검사 보강", "product_code": "BRK-M8"}).json()["code"]
    t = w.client.post(url(f"/changes/{code}/targets"), headers=LEE, json={
        "change_kind": "revise", "item_no": BOLT, "before": {}, "after": {"inspection": "A-2"}}).json()
    assert w.client.put(url(f"/changes/{code}/targets/{t['id']}/scope"), headers=LEE, json={"scopes": [{"applies": "new"}]}).status_code == 200
    run = run_impact(w, code)
    assert w.client.post(url(f"/changes/{code}/submit"), headers=LEE).status_code == 200
    for f in findings(run, severity="affected"):
        action = {"work_order": "apply_new", "purchase_order_line": "amend", "stock_lot": "use_up"}[f["kind"]]
        assert w.client.put(url(f"/changes/{code}/dispositions/{f['id']}"), headers=LEE, json={"action": action, "reason": "시험 결정"}).status_code == 200
    for who, fn in REVIEWS:
        w.client.post(url(f"/changes/{code}/reviews"), headers=who, json={"function": fn, "verdict": "approve"})
    assert w.client.post(url(f"/changes/{code}/approve"), headers=CHOI).status_code == 200, "SC-3 승인"
    return w, w.changes.get_order_for_request(code).code     # type: ignore[union-attr]


@pytest.fixture(scope="module")
def sc2() -> tuple[World, str, dict[str, Any]]:
    w, co = _approve_sc2()
    return w, co, dict(export_change_publication(w.pdm, w.changes, co))


# ------------------------------------------------------------------ 승인된 것만 · 읽기만


def test_only_approved_orders_can_be_exported() -> None:
    w = make_world("sc2")
    with pytest.raises(ValueError, match="승인된 지시만"):
        export_change_publication(w.pdm, w.changes, "CO-2026-0002")                 # draft
    run_impact(w, SC2)
    w.client.post(url(f"/changes/{SC2}/submit"), headers=LEE)
    with pytest.raises(ValueError, match="in_review"):
        export_change_publication(w.pdm, w.changes, "CO-2026-0002")
    with pytest.raises(ValueError, match="찾을 수 없습니다"):
        export_change_publication(w.pdm, w.changes, "CO-2026-9999")


def test_export_is_read_only_and_deterministic(sc2: tuple[World, str, dict[str, Any]]) -> None:
    w, co, first = sc2
    before = (copy.deepcopy(w.pdm.db), w.changes.list_runs(co), w.changes.list_dispositions(co, include_superseded=True))
    again = export_change_publication(w.pdm, w.changes, co)
    assert json.dumps(again, sort_keys=True, default=str) == json.dumps(first, sort_keys=True, default=str)
    assert w.pdm.db == before[0] and w.changes.list_runs(co) == before[1]
    assert w.changes.list_dispositions(co, include_superseded=True) == before[2]
    assert export_change_publication(w.pdm, w.changes, co, ontology_version="9.9.9")["order"]["ontology_version"] == "9.9.9"


# ------------------------------------------------------------------ SC-2


def test_sc2_order_request_and_key_formats(sc2: tuple[World, str, dict[str, Any]]) -> None:
    _, co, d = sc2
    assert d["order"]["code"] == co and d["order"]["status"] == "implemented" and d["order"]["approved_by"] == "choi"
    assert d["order"]["ontology_version"] == "0.19.0" and d["order"]["approved_run_id"] == 2
    assert d["request"]["code"] == SC2 and d["request"]["status"] == "accepted" and d["request"]["product_code"] == "BRK-M8"
    assert d["order"]["approved_at"].startswith("2026-11-12T12:00:00")                      # 고정 시계
    # 키 형식: neo4j/changes-schema.cypher 의 고유 키 규칙
    assert all(re.fullmatch(r"CO-2026-0002#\d+", t["target_key"]) for t in d["targets"])
    assert all(re.fullmatch(r"CO-2026-0002#\d+#\d+", f["finding_key"]) for f in d["findings"])
    assert all(re.fullmatch(r"CO-2026-0002#\d+", x["disposition_key"]) for x in d["dispositions"])
    assert all(re.fullmatch(r"CO-2026-0002#\d+", x["review_key"]) for x in d["reviews"])
    assert all(re.fullmatch(r"\d+\|thickness", a["attr_key"]) for a in d["revision_attrs"])
    assert all(re.fullmatch(r"\d+\|.+", j["joint_key"]) for j in d["joints"])
    assert all(re.fullmatch(r"[^/]+/\d+", p["po_line_key"]) for p in d["external"]["purchase_order_lines"])
    assert all(re.fullmatch(r"[^|]+\|[^|]+", s["lot_key"]) for s in d["external"]["stock_lots"])
    for rows, key in ((d["targets"], "target_key"), (d["findings"], "finding_key"), (d["dispositions"], "disposition_key"),
                      (d["reviews"], "review_key"), (d["revision_attrs"], "attr_key"), (d["joints"], "joint_key")):
        assert len({r[key] for r in rows}) == len(rows), key                                   # 키는 겹치지 않는다


def test_sc2_targets_scopes_and_revisions(sc2: tuple[World, str, dict[str, Any]]) -> None:
    w, _, d = sc2
    assert [t["change_kind"] for t in d["targets"]] == ["revise", "replace"]
    top, bolt = d["targets"]
    ids = {(i["item_no"], r["rev"]): r["id"] for i in d["base"]["items"] for r in d["base"]["revisions"] if r["item_id"] == i["id"]}
    item = {i["item_no"]: i["id"] for i in d["base"]["items"]}
    assert top["item_no"] == ITEM_TOP and top["from_revision"] == "R00" and top["to_revision"] == "R01"
    assert top["changes_revision_id"] == ids[(ITEM_TOP, "R00")] and top["result_revision_id"] == ids[(ITEM_TOP, "R01")]
    assert top["in_parent_revision_id"] is None and top["replaces_item_id"] is None
    assert top["cascade_revision_id"] == ids[(ITEM_MODULE, "R01")]                           # 상판 → 모듈 새 개정(체결 세트와 같이)
    assert json.loads(top["before_json"]) == {"thickness": 8.0} and json.loads(top["after_json"]) == {"thickness": 12.0}
    # 교체: 줄이 들어 있는 조립품(체결 세트) R00 → R01
    assert bolt["replacement_item_no"] == FLANGE_BOLT and bolt["replaces_item_id"] == item[FLANGE_BOLT]
    assert bolt["changes_revision_id"] == ids[(BOLT, "R00")] and bolt["in_parent_revision_id"] == ids[(ITEM_SET, "R00")]
    assert bolt["result_revision_id"] == ids[(ITEM_SET, "R01")] and bolt["cascade_revision_id"] == ids[(ITEM_MODULE, "R01")]
    # 부분 범위: 사업장 S1 · S2 두 범위가 일련번호 71 이후 · 2026-12-01 부터
    for t in d["targets"]:
        assert {s["site"] for s in t["scopes"]} == {"S1", "S2"} and all(s["serial_from"] == 71 and s["applies"] == "new" for s in t["scopes"])
        assert all(s["effective_from"] == "2026-12-01" and s["scope_key"].startswith(t["target_key"] + "#") for s in t["scopes"])
    # 부분 적용이라 이전 개정은 폐기되지 않는다(R00 · R01 이 함께 released)
    released = {(r["item_id"], r["rev"]): r["status"] for r in d["base"]["revisions"]}
    assert released[(item[ITEM_TOP], "R00")] == "released" and released[(item[ITEM_TOP], "R01")] == "released"
    assert w.changes.get_order("CO-2026-0002").approved_run_id == d["order"]["approved_run_id"]       # type: ignore[union-attr]


def test_sc2_findings_supersede_the_earlier_run(sc2: tuple[World, str, dict[str, Any]]) -> None:
    _, co, d = sc2
    runs = {f["run_id"] for f in d["findings"]}
    assert runs == {1, 2}
    by_key = {f["finding_key"]: f for f in d["findings"]}
    grip2 = next(f for f in d["findings"] if f["run_id"] == 2 and f["kind"] == "fit_grip")
    old = by_key[grip2["supersedes_key"]]
    assert (old["run_id"], old["severity"], old["verdict"], old["reason_code"]) == (1, "blocked", "no", "shortfall")
    assert (old["required"], old["actual"], old["gap"]) == (32.5, 30.0, 2.5)
    assert (grip2["severity"], grip2["verdict"], grip2["actual"]) == ("none", "ok", 40.0) and grip2["temporary"] is True
    assert grip2["basis_ontology_version"] == "0.19.0" and grip2["basis_rule_id"] == "pdm:grip_length"
    # 이력 발견에는 더 이전 실행이 없고, 승인된 분석의 발견만 이전 것을 대체한다
    assert old["supersedes_key"] is None
    for f in (x for x in d["findings"] if x["supersedes_key"]):                              # 같은 (kind, subject_ref) 의 1차 분석 발견만 대체된다
        prev = by_key[f["supersedes_key"]]
        assert f["run_id"] == 2 and prev["run_id"] == 1 and (prev["kind"], prev["subject_ref"]) == (f["kind"], f["subject_ref"])
    assert {f["run_id"] for f in d["findings"] if f["supersedes_key"]} == {2}
    # 승인된 분석에는 blocked 가 없다(승인 규칙)
    assert not [f for f in d["findings"] if f["run_id"] == 2 and f["severity"] == "blocked"]
    # 영향 ≠ 변경: 발견의 기본 제안(suggested)은 처분이 아니다 — 처분은 따로 온다
    assert all(f["finding_key"].startswith(f"{co}#") for f in d["findings"])


def test_sc2_affects_names_and_caused_by(sc2: tuple[World, str, dict[str, Any]]) -> None:
    _, _, d = sc2
    item = {i["item_no"]: i["id"] for i in d["base"]["items"]}
    rev = {(i["item_no"], r["rev"]): r["id"] for i in d["base"]["items"] for r in d["base"]["revisions"] if r["item_id"] == i["id"]}
    run2 = [f for f in d["findings"] if f["run_id"] == 2]
    grip2 = next(f for f in run2 if f["kind"] == "fit_grip")
    assert grip2["affects_kind"] == "joint" and grip2["affects_ref"] == f"{rev[(ITEM_MODULE, 'R01')]}|상·하판 체결"       # 변경 후 개정의 체결부
    old_grip = next(f for f in d["findings"] if f["run_id"] == 1 and f["kind"] == "fit_grip")
    assert old_grip["affects_ref"] == f"{rev[(ITEM_MODULE, 'R00')]}|상·하판 체결"                                      # 이력: 변경 전 체결부
    assert {j["joint_key"] for j in d["joints"]} >= {grip2["affects_ref"], old_grip["affects_ref"]}
    wo = {f["subject_ref"]: f for f in run2 if f["kind"] == "work_order"}
    assert wo["WO-FX-0003"]["affects_kind"] == "work_order" and wo["WO-FX-0003"]["affects_ref"] == "WO-FX-0003"
    po = next(f for f in run2 if f["kind"] == "purchase_order_line")
    assert (po["affects_kind"], po["affects_ref"]) == ("po", po["subject_ref"]) and re.fullmatch(r"PO-FX-100/\d+", po["affects_ref"])
    lot = next(f for f in run2 if f["kind"] == "stock_lot")
    assert lot["affects_kind"] == "stock" and lot["affects_ref"] == f"{lot['subject_ref']}|{lot['inputs_json'] and json.loads(lot['inputs_json'])['item_no']}"
    use = next(f for f in run2 if f["kind"] == "bom_usage")
    assert use["affects_kind"] == "revision"
    assert use["affects_ref"] is None and use["affects_revision_id"] in {r["id"] for r in d["base"]["revisions"]}
    # 어느 변경 때문에: 볼트 교체 → 대체 · 발주 · 재고, 상판 두께 → 그립
    target_of = {t["item_no"]: t["target_key"] for t in d["targets"]}
    sub = next(f for f in run2 if f["kind"] == "substitute")
    assert sub["caused_by_target_key"] == target_of[BOLT] and sub["affects_kind"] == "none"
    assert po["caused_by_target_key"] == target_of[BOLT] and lot["caused_by_target_key"] == target_of[BOLT]
    assert grip2["caused_by_target_key"] == target_of[ITEM_TOP]                              # 판 두께(목록에서 먼저인 대상)
    pair = {f["subject_ref"].rsplit(":", 1)[1]: f for f in run2 if f["kind"] == "fit_pair"}
    assert pair["bolt-nut"]["caused_by_target_key"] == target_of[BOLT]                       # 볼트를 바꾸는 대상 때문에 생긴 짝 판정
    assert next(f for f in run2 if f["kind"] == "product")["affects_kind"] == "none"
    assert item[NUT] and item[WASHER]


def test_sc2_external_copies_only_what_findings_affect(sc2: tuple[World, str, dict[str, Any]]) -> None:
    w, _, d = sc2
    ext = d["external"]
    affected = {(f["affects_kind"], f["affects_ref"]) for f in d["findings"]}
    assert {r["wo_no"] for r in ext["work_orders"]} == {r for k, r in affected if k == "work_order"} and ext["work_orders"]
    assert {r["po_line_key"] for r in ext["purchase_order_lines"]} == {r for k, r in affected if k == "po"} and ext["purchase_order_lines"]
    assert {r["lot_key"] for r in ext["stock_lots"]} == {r for k, r in affected if k == "stock"} and ext["stock_lots"]
    # 저장소에는 더 많이 있다 → 가리키지 않는 것은 나가지 않는다
    stored = {w_.wo_no for w_ in w.changes.list_work_orders()} | {f"{s_.lot_no}|{s_.item_no}" for s_ in w.changes.list_stock_lots()}
    sent = {r["wo_no"] for r in ext["work_orders"]} | {r["lot_key"] for r in ext["stock_lots"]}
    assert sent < stored and sent == {r for k, r in affected if k in ("work_order", "stock")}
    every = [*ext["work_orders"], *ext["purchase_order_lines"], *ext["stock_lots"]]
    assert every and all(r["source_system"] == "fixture" and r["as_of"].startswith("2026-11-12") for r in every)       # 출처 · 기준 시각을 그대로
    ids = {r["id"] for r in d["base"]["revisions"]}
    assert all(r["uses_bom_revision_id"] in ids for r in ext["work_orders"])
    items = {i["id"] for i in d["base"]["items"]}
    assert all(r["item_id"] in items for r in [*ext["purchase_order_lines"], *ext["stock_lots"]])
    assert all(p["qty_open"] == p["qty_ordered"] - p["qty_received"] for p in ext["purchase_order_lines"])


def test_sc2_dispositions_reviews_attrs_and_joints(sc2: tuple[World, str, dict[str, Any]]) -> None:
    _, _, d = sc2
    keys = {f["finding_key"]: f for f in d["findings"]}
    assert d["dispositions"] and all(x["finding_key"] in keys for x in d["dispositions"])
    for x in d["dispositions"]:
        f = keys[x["finding_key"]]
        assert (x["finding_severity"], x["finding_reason_code"], x["finding_kind"]) == (f["severity"], f["reason_code"], f["kind"])
        assert f["run_id"] == 2 and x["reason"]
    scoped = next(x for x in d["dispositions"] if x["finding_kind"] == "work_order")
    assert scoped["scope"] is not None and scoped["scope"]["serial_from"] == 71 and scoped["scope"]["scope_key"] == f"CO-2026-0002#d{scoped['disposition_id']}"
    assert all(x["scope"] is None for x in d["dispositions"] if x is not scoped)
    assert {x["action"] for x in d["dispositions"]} == {"apply_new"}                          # 이 세계에서 처분이 필요한 영향은 미착수 작업지시뿐(발주 · 재고는 review)
    assert {r["function"] for r in d["reviews"]} == {"design", "production"} and all(r["verdict"] == "approve" and r["run_id"] == 2 for r in d["reviews"])
    thickness = {a["attr_key"]: a for a in d["revision_attrs"]}
    rev = {(i["item_no"], r["rev"]): r["id"] for i in d["base"]["items"] for r in d["base"]["revisions"] if r["item_id"] == i["id"]}
    assert thickness[f"{rev[(ITEM_TOP, 'R00')]}|thickness"]["value"] == 8.0 and thickness[f"{rev[(ITEM_TOP, 'R01')]}|thickness"]["value"] == 12.0
    assert all(a["unit"] == "mm" and a["source"] in ("drawing", "manual") and a["confirmed"] is True and a["approximate"] is False for a in d["revision_attrs"])
    j0 = next(j for j in d["joints"] if j["assembly_revision_id"] == rev[(ITEM_MODULE, "R00")])
    j1 = next(j for j in d["joints"] if j["assembly_revision_id"] == rev[(ITEM_MODULE, "R01")])
    item = {i["item_no"]: i["id"] for i in d["base"]["items"]}
    assert (j0["bolt_item_id"], j1["bolt_item_id"]) == (item[BOLT], item[FLANGE_BOLT]) and j0["nut_item_id"] == j1["nut_item_id"] == item[NUT]
    assert j0["bolt_count"] == 4 and j0["washers_per_bolt"] == 2 and j0["washer_item_id"] == item[WASHER]
    assert [c["stack_order"] for c in j0["clamped"]] == [1, 2] and [c["item_id"] for c in j0["clamped"]][0] == item[ITEM_TOP]


# ------------------------------------------------------------------ SC-3: 같은 품번의 새 개정, 전체 범위


def test_sc3_revise_with_full_scope_obsoletes_the_old_revision() -> None:
    w, co = _approve_sc3()
    d = export_change_publication(w.pdm, w.changes, co)
    assert d["order"]["status"] == "implemented" and [t["change_kind"] for t in d["targets"]] == ["revise"]
    t = d["targets"][0]
    assert t["item_no"] == BOLT and t["from_revision"] == "R00" and t["to_revision"] == "R01" and t["parent_revision"] is None
    assert len(t["scopes"]) == 1 and t["scopes"][0]["scope_key"] == t["target_key"]                     # 범위가 하나면 키는 대상 키와 같다
    assert (t["scopes"][0]["serial_from"], t["scopes"][0]["effective_from"], t["scopes"][0]["applies"]) == (None, None, "new")
    status = {(r["item_id"], r["rev"]): r["status"] for r in d["base"]["revisions"]}
    item = {i["item_no"]: i["id"] for i in d["base"]["items"]}
    assert status[(item[BOLT], "R00")] == "obsolete" and status[(item[BOLT], "R01")] == "released"      # 전체 범위: 이전 개정은 폐기
    assert t["result_revision_id"] != t["changes_revision_id"]
    assert not d["joints"] or all(isinstance(j["joint_key"], str) for j in d["joints"])
