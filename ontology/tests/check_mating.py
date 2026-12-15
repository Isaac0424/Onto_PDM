"""부품 결합 규칙(맞는 짝) 검사: 규칙 평가 질의, SHACL 규칙, OWL 2 RL 추론과의 공존.

    python ontology/tests/check_mating.py

core + media + manual + mating 위에 sample-abox + sample-manual-abox + sample-mating-abox 를 얹어 돌린다.
실패가 하나라도 있으면 종료 코드 1.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import owlrl
from pyshacl import validate
from rdflib import Graph, Literal, Namespace, RDF, URIRef
from rdflib.namespace import XSD

from check_manual import DUPLICATE_AUDIT, OPDM, PART, PL, PREFIXES, SH, load, messages, short

CLS = Namespace("https://ontology.example.com/onto-pdm/class/")
CHK = Namespace("https://ontology.example.com/onto-pdm/chunk/")
MRULE = Namespace("https://ontology.example.com/onto-pdm/matingrule/")

passed = failed = 0


def check(cond: bool, label: str) -> None:
    global passed, failed
    passed += bool(cond)
    failed += not cond
    print(("PASS " if cond else "FAIL ") + label)


# ---------------------------------------------------------------------
# 규칙 평가 질의 (설계 문서 12장). 규칙은 그래프 안의 데이터이고, 질의는 규칙 개수와 무관하게 하나다.
#   후보 = 두 품목의 필수 일치 속성 값이 같다. 후보 중 비교 속성이 모두 같으면 맞음, 다르면 어긋남, 모르면 알 수 없음.
#   값은 =(값 비교)로 본다: 0.5 와 0.50 은 같다.
# ---------------------------------------------------------------------
CANDIDATE = """
  ?rule a opdm:MatingRule ; opdm:fromClass ?ca ; opdm:toClass ?cb ; opdm:mateBlockingProperty ?bp .
  ?a a ?ca . ?b a ?cb . FILTER (?a != ?b)
  ?a ?bp ?v1 . ?b ?bp ?v2 . FILTER (?v1 = ?v2)
"""

FITS = PREFIXES + f"""
SELECT DISTINCT ?rule ?a ?b WHERE {{ {CANDIDATE}
  FILTER NOT EXISTS {{
    ?rule opdm:mateKeyProperty ?p .
    FILTER NOT EXISTS {{ ?a ?p ?x . ?b ?p ?y . FILTER (?x = ?y) }}
  }}
}}"""

NEAR_MISS = PREFIXES + f"""
SELECT DISTINCT ?rule ?a ?b ?p WHERE {{ {CANDIDATE}
  ?rule opdm:mateKeyProperty ?p .
  ?a ?p ?x . ?b ?p ?y . FILTER (?x != ?y)
}}"""

UNKNOWN = PREFIXES + f"""
SELECT DISTINCT ?rule ?a ?b ?p WHERE {{ {CANDIDATE}
  ?rule opdm:mateKeyProperty ?p .
  FILTER (NOT EXISTS {{ ?a ?p ?x }} || NOT EXISTS {{ ?b ?p ?y }})
  FILTER NOT EXISTS {{ ?rule opdm:mateKeyProperty ?q . ?a ?q ?x2 . ?b ?q ?y2 . FILTER (?x2 != ?y2) }}
}}"""

# 설명서 근거(matesWith)가 있는데 규칙의 속성 중 하나가 양쪽에 있고 값이 다르다. 값을 모르는 쪽은 충돌이 아니다.
DOC_CONFLICT = PREFIXES + """
SELECT DISTINCT ?a ?b ?p WHERE {
  ?rule a opdm:MatingRule ; opdm:fromClass ?ca ; opdm:toClass ?cb .
  ?rule (opdm:mateBlockingProperty|opdm:mateKeyProperty) ?p .
  ?a a ?ca . ?b a ?cb . ?a opdm:matesWith ?b .
  ?a ?p ?x . ?b ?p ?y . FILTER (?x != ?y)
}"""


def local(n) -> str:
    return str(n).rsplit("#", 1)[-1].rsplit("/", 1)[-1]


def pairs(g: Graph, q: str) -> list[tuple[str, ...]]:
    return sorted(tuple(local(v) for v in (r.a, r.b)) + ((local(r.p),) if "p" in r.labels else ()) for r in g.query(q))


def by_rule(g: Graph, q: str, rule: URIRef) -> list[tuple[str, ...]]:
    return sorted(tuple(short(v) for v in (r.a, r.b)) for r in g.query(q) if r.rule == rule)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    schema = load("core.ttl", "media.ttl", "manual.ttl", "mating.ttl")
    data = schema + load("examples/sample-abox.ttl", "examples/sample-manual-abox.ttl", "examples/sample-mating-abox.ttl")
    shapes = load("shapes-data.ttl", "shapes-manual.ttl")

    print("== SHACL: 규칙 데이터와 새 품목")
    conforms, report, _ = validate(data, shacl_graph=shapes)
    check(conforms, "너트 · 와셔 · 결합 규칙을 얹은 예시 데이터가 규칙을 통과한다")
    if not conforms:
        print("    ", messages(report))

    bad = Graph() + data
    bad.remove((MRULE.BoltNut, OPDM.mateBlockingProperty, None))                      # 필수 일치 속성 없음
    bad.remove((MRULE.BoltWasher, OPDM.toClass, None))                                # 다른쪽 분류 없음
    bad.add((MRULE.NutWasher, OPDM.mateKeyProperty, OPDM.threadSize))                 # 비교 속성이 필수 일치 속성과 겹침
    conforms, report, _ = validate(bad, shacl_graph=shapes)
    text = messages(report)
    focus = {short(report.value(r, SH.focusNode)) for r in report.subjects(RDF.type, SH.ValidationResult)}
    check(not conforms, "망가뜨린 규칙은 거부된다")
    for needle in ["필수 일치 속성이 하나", "다른쪽 분류가 하나", "겹치지 않는다"]:
        check(needle in text, f"  위반으로 잡힘: {needle}")
    check(focus == {"BoltNut", "BoltWasher", "NutWasher"}, "  위반은 세 규칙에만 있다 (품목 쪽은 건드리지 않았다)")

    print("\n== OWL 2 RL 추론과 공존")
    inf = Graph() + data
    owlrl.DeductiveClosure(owlrl.OWLRL_Semantics).expand(inf)
    check((PART["P-00000000040"], RDF.type, CLS.C0102) in inf, "육각너트(C010201)는 너트(C0102)로도 읽힌다 (규칙이 하위 분류에 적용되는 근거)")
    check((PART["P-00000000001"], OPDM.matesWith, PART["P-00000000040"]) in inf, "설명서 근거 pl:3 가 matesWith 로 추론된다")
    check(not [1 for s, o in inf.subject_objects(OPDM.fitsWith)], "추론기는 fitsWith 를 만들지 않는다 (규칙 질의의 몫)")
    items_that_are_rules = [r for r in inf.subjects(RDF.type, OPDM.MatingRule) if (r, RDF.type, OPDM.Item) in inf]
    check(not items_that_are_rules, "규칙 개체가 품목으로 읽히지 않는다")

    print("\n== 맞는 짝")
    fits = pairs(inf, FITS)
    check(by_rule(inf, FITS, MRULE.BoltNut) == [("P-00000000001", "P-00000000040"), ("P-00000000004", "P-00000000040"), ("P-00000000041", "P-00000000042")],
          "볼트 ↔ 너트: 호칭과 피치가 같은 세 쌍 (M3 둘 × M3 너트, M8 × 보통나사 너트)")
    check(by_rule(inf, FITS, MRULE.BoltWasher) == [("P-00000000001", "P-00000000045"), ("P-00000000004", "P-00000000045")],
          "볼트 ↔ 와셔: 호칭만 같으면 맞는다 (와셔에는 피치가 없다)")
    check(by_rule(inf, FITS, MRULE.NutWasher) == [("P-00000000040", "P-00000000045"), ("P-00000000044", "P-00000000045")],
          "너트 ↔ 와셔: 피치를 모르는 너트도 와셔와는 맞는다 (이 규칙은 피치를 보지 않는다)")
    check(("P-00000000041", "P-00000000043") not in {(a, b) for a, b in [f[:2] for f in fits]}, "M8 가는나사 너트는 M8 볼트와 맞는다고 나오지 않는다")

    print("\n== 어긋남과 알 수 없음")
    check(pairs(inf, NEAR_MISS) == [("P-00000000041", "P-00000000043", "pitch")], "호칭이 같은데 피치가 달라 어긋난다: M8 볼트 ↔ M8 가는나사 너트 (이유: pitch)")
    check(pairs(inf, UNKNOWN) == [("P-00000000001", "P-00000000044", "pitch"), ("P-00000000004", "P-00000000044", "pitch")],
          "너트의 피치를 몰라 '알 수 없음': 맞는다고도 어긋난다고도 하지 않는다")
    blocked = {tuple(short(v) for v in (r.a, r.b)) for r in inf.query(PREFIXES + f"SELECT ?rule ?a ?b WHERE {{ {CANDIDATE} FILTER (?rule = <{MRULE.BoltNut}>) }}")}
    union = set(by_rule(inf, FITS, MRULE.BoltNut)) | {(a, b) for a, b, _ in pairs(inf, NEAR_MISS)} | {(a, b) for a, b, _ in pairs(inf, UNKNOWN)}
    check(blocked == union and len(blocked) == 6, "호칭이 같은 6쌍은 맞음 3 · 어긋남 1 · 알 수 없음 2 로 빠짐없이 겹침없이 나뉜다")
    check(not [r for r in inf.query(PREFIXES + f"SELECT ?a ?b WHERE {{ {CANDIDATE} FILTER (?a = <{PART["P-00000000001"]}> && ?b = <{PART["P-00000000041"]}>) }}")],
          "다른 호칭의 쌍(M3 ↔ M8)은 후보도 아니다 (어긋남으로 세지 않는다)")

    print("\n== 값 비교와 규칙 변경")
    lex = Graph() + inf
    lex.set((PART["P-00000000040"], OPDM.pitch, Literal("0.50", datatype=XSD.decimal)))
    check(("P-00000000001", "P-00000000040") in by_rule(lex, FITS, MRULE.BoltNut), "피치 0.5 와 0.50 은 같다 (값 비교)")

    loose = Graph() + inf
    loose.remove((MRULE.BoltNut, OPDM.mateKeyProperty, OPDM.pitch))                   # 규칙 데이터만 바꾼다. 질의는 그대로
    check(by_rule(loose, FITS, MRULE.BoltNut) == [("P-00000000001", "P-00000000040"), ("P-00000000001", "P-00000000044"), ("P-00000000004", "P-00000000040"),
                                                 ("P-00000000004", "P-00000000044"), ("P-00000000041", "P-00000000042"), ("P-00000000041", "P-00000000043")],
          "규칙에서 피치를 빼면 호칭만 보는 규칙이 된다 (질의 · 코드 변경 없음)")

    print("\n== 설명서 근거와 규격 대조")
    check(pairs(inf, DOC_CONFLICT) == [("P-00000000041", "P-00000000043", "pitch")],
          "설명서가 M8 볼트와 가는나사 너트를 결합한다고 적었는데 피치가 어긋난다 → 점검 대상 (pl:4)")
    check(("P-00000000002", "P-00000000010") not in {p[:2] for p in pairs(inf, DOC_CONFLICT)}, "규칙이 없는 분류 쌍(브래킷 ↔ 프레임)은 판정하지 않는다")
    unk = Graph() + inf
    unk.add((PL["5"], RDF.type, OPDM.PassageLink))
    unk.add((PL["5"], OPDM.onPassage, CHK["102"]))
    unk.add((PL["5"], OPDM.aboutItem, PART["P-00000000001"]))
    unk.add((PL["5"], OPDM.mateItem, PART["P-00000000044"]))
    unk.add((PL["5"], OPDM.purpose, Literal("assembly")))
    owlrl.DeductiveClosure(owlrl.OWLRL_Semantics).expand(unk)
    check(pairs(unk, DOC_CONFLICT) == [("P-00000000041", "P-00000000043", "pitch")], "피치를 모르는 너트를 결합했다는 설명서는 충돌로 보지 않는다")

    print("\n== 뷰어 패널: 이 부품과 맞는 짝")
    mat = Graph() + inf                                                               # 규칙 결과를 fitsWith 로 발행했다고 가정
    for r in inf.query(FITS):
        mat.add((r.a, OPDM.fitsWith, r.b))
    owlrl.DeductiveClosure(owlrl.OWLRL_Semantics).expand(mat)
    q = PREFIXES + "SELECT ?b WHERE { ?x opdm:fitsWith ?b }"
    check(sorted(short(r.b) for r in mat.query(q, initBindings={"x": PART["P-00000000001"]})) == ["P-00000000040", "P-00000000045"],
          "M3 볼트 P-00000000001 → 맞는 너트 P-00000000040 · 와셔 P-00000000045")
    check(sorted(short(r.b) for r in mat.query(q, initBindings={"x": PART["P-00000000045"]})) == ["P-00000000001", "P-00000000004", "P-00000000040", "P-00000000044"],
          "M3 와셔 P-00000000045 → 맞는 볼트 둘 · 너트 둘 (fitsWith 는 대칭이라 한쪽만 발행해도 된다)")

    print("\n== 점검 질의: 중복 등록과의 관계")
    check(list(inf.query(DUPLICATE_AUDIT)) == [], "너트 · 와셔를 더해도 같은 규격의 중복은 없다 (피치 · 재료가 달라 둘씩 다른 규격)")

    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
