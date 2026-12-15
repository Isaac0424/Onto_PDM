"""읽은 규칙집(`rules/*.yaml` → Rulebook)을 Neo4j 에 쓸 행으로 바꾼다. 순수 함수라 DB 없이 시험한다.

값을 만들거나 고치지 않는다 — 근거 없는 값(`unknown`)은 값 없이(`value_num`·`value_text` 둘 다 없음) `gap_id` 와 함께 나간다.
어휘(라벨 · 관계 이름)는 docs/assembly-rule-ontology.md, 스키마는 neo4j/rules-schema.cypher.
"""

from __future__ import annotations

import json
from typing import Any

from onto_pdm.rulebook.build import Rulebook
from onto_pdm.rulebook.models import Rule, Valued

VOCAB_VERSION = 1


def _value(v: Any) -> dict[str, Any]:
    """Neo4j 속성은 숫자 · 문자열 · 그 목록만 된다. 숫자는 value_num, 그 밖은 value_text(목록 · 표는 JSON 문자열)."""
    if v is None:
        return {"value_num": None, "value_text": None}
    if isinstance(v, bool):
        return {"value_num": None, "value_text": "true" if v else "false"}
    if isinstance(v, (int, float)):
        return {"value_num": float(v), "value_text": None}
    if isinstance(v, str):
        return {"value_num": None, "value_text": v}
    return {"value_num": None, "value_text": json.dumps(v, ensure_ascii=False, sort_keys=True)}


def _grade(x: Valued) -> dict[str, Any]:
    return {
        "source": x.source, "confirmed": x.confirmed, "estimated": x.estimated, "approval_required": x.approval_required,
        "gap_id": x.gap_id, "ref_labels": [r.label for r in x.refs],
    }


def _parameters(rule: Rule) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for p in rule.parameters:
        out.append({"param_key": f"{rule.id}||{p.name}", "rule_id": rule.id, "name": p.name, "row_key": None,
                    "unit": p.unit, "condition": p.condition, **_value(p.value), **_grade(p)})
    if rule.lookup is not None:
        for row in rule.lookup.rows:
            for name, val in row.values.items():
                out.append({"param_key": f"{rule.id}|{row.key}|{name}", "rule_id": rule.id, "name": name, "row_key": row.key,
                            "unit": None, "condition": None, **_value(val), **_grade(row)})
    return out


def export_rules(book: Rulebook) -> dict[str, Any]:
    """규칙집 전체를 그래프에 쓸 행으로 바꾼다. 키는 neo4j/rules-schema.cypher 의 고유 키와 같다."""
    operations = [
        {"code": o.code, "label_ko": o.label_ko, "label_en": o.label_en, "definition": o.definition,
         "parent_code": o.parent, "opms_code": o.opms_code, "source": o.source}
        for o in book.operations.values()
    ]
    tools = [{"tool_id": t.id, "name_ko": t.name_ko, "need_text": t.need.text, "note": t.note} for t in book.tools.values()]

    rules: list[dict[str, Any]] = []
    parameters: list[dict[str, Any]] = []
    cautions: list[dict[str, Any]] = []
    applies: list[dict[str, str]] = []
    requires: list[dict[str, str]] = []
    for r in book.rules.values():
        a = r.applies_to
        rules.append({
            "rule_id": r.id, "name": r.name, "operation_code": r.operation, "scope": r.scope, "review_status": r.review_status,
            "role": a.role, "role_label": a.role_label, "models": list(a.models), "proposed_classes": list(a.proposed_classes),
            "where_json": json.dumps(a.where, ensure_ascii=False, sort_keys=True) if a.where else None,
            "note": r.note, "applies_source": a.source, "gap_ids": list(r.gap_ids), "vocab_version": VOCAB_VERSION,
        })
        applies += [{"rule_id": r.id, "class_code": c} for c in a.classes]
        requires += [{"rule_id": r.id, "tool_id": t} for t in r.tools]
        parameters += _parameters(r)
        for i, c in enumerate(r.cautions, start=1):
            cautions.append({"caution_key": f"{r.id}|{i}", "rule_id": r.id, "seq": i, "level": c.level, "text": c.text,
                             "level_note": c.level_note, **_grade(c)})
    return {
        "vocab_version": VOCAB_VERSION, "operations": operations, "tools": tools, "rules": rules,
        "parameters": parameters, "cautions": cautions, "applies": applies, "requires": requires,
    }
