"""CAD · 설명서 연결 온톨로지 검사: SHACL 규칙, OWL 2 RL 추론, 규격 매칭 질의.

    python ontology/tests/check_manual.py

core.ttl + media.ttl + manual.ttl 위에 sample-abox.ttl + sample-manual-abox.ttl 을 얹어 돌린다.
실패가 하나라도 있으면 종료 코드 1.
"""
from __future__ import annotations

import sys
from pathlib import Path

import owlrl
from pyshacl import validate
from rdflib import Graph, Literal, Namespace, RDF, URIRef
from rdflib.namespace import OWL, SKOS

ONTO = Path(__file__).resolve().parents[1]
OPDM = Namespace("https://ontology.example.com/onto-pdm/core#")
CLS = Namespace("https://ontology.example.com/onto-pdm/class/")
MAT = Namespace("https://ontology.example.com/onto-pdm/material/")
PART = Namespace("https://ontology.example.com/onto-pdm/part/")
CAD = Namespace("https://ontology.example.com/onto-pdm/cad/")
CHK = Namespace("https://ontology.example.com/onto-pdm/chunk/")
MEN = Namespace("https://ontology.example.com/onto-pdm/mention/")
PL = Namespace("https://ontology.example.com/onto-pdm/passagelink/")
SH = Namespace("http://www.w3.org/ns/shacl#")

PREFIXES = """PREFIX opdm: <https://ontology.example.com/onto-pdm/core#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
"""

passed = failed = 0


def check(cond: bool, label: str) -> None:
    global passed, failed
    passed += bool(cond)
    failed += not cond
    print(("PASS " if cond else "FAIL ") + label)


def short(n) -> str:
    return str(n).rsplit("/", 1)[-1]


def load(*names: str) -> Graph:
    g = Graph()
    for n in names:
        g.parse(ONTO / n)
    return g


def messages(report: Graph) -> str:
    return " | ".join(str(report.value(r, SH.resultMessage)) for r in report.subjects(RDF.type, SH.ValidationResult))


# ---------------------------------------------------------------------
# 규격 매칭 (설계 문서 5장). 질의는 이 파일의 것을 그대로 문서에 싣는다.
# ---------------------------------------------------------------------
def compatible(g: Graph, a: URIRef, b: URIRef, cls: URIRef) -> bool:
    """a 와 b 가 같은 규격일 수 있는가: 필수 일치 속성이 같고, 둘 다 아는 비교 속성이 서로 충돌하지 않는다.
    값이 계열과 등급이면(스테인리스강 ↔ SUS304) 충돌이 아니다."""
    q = PREFIXES + f"""
    ASK {{
      <{cls}> opdm:blockingProperty ?bp .
      {a.n3()} ?bp ?v . {b.n3()} ?bp ?v2 . FILTER (?v = ?v2)
      FILTER NOT EXISTS {{
        <{cls}> opdm:matchKeyProperty ?p .
        {a.n3()} ?p ?x . {b.n3()} ?p ?y .
        FILTER (?x != ?y)
        FILTER NOT EXISTS {{ ?x a ?y }}
        FILTER NOT EXISTS {{ ?y a ?x }}
      }}
    }}"""
    return bool(g.query(q).askAnswer)


def resolve(g: Graph, node: URIRef, use_manual: bool = True) -> tuple[list[URIRef], str]:
    """CAD 노드 → 같은 규격일 수 있는 등록 품목. (후보, 근거) 근거: name_only | with_manual"""
    cls = g.value(node, OPDM.inferredClass)
    if cls is None:
        return [], "no_class"
    base = sorted(i for i in set(g.subjects(RDF.type, cls)) if compatible(g, node, i, cls))
    if use_manual:
        mentions = [m for m in g.subjects(RDF.type, OPDM.SpecMention) if compatible(g, node, m, cls)]
        refined = sorted({i for m in mentions for i in base if compatible(g, m, i, cls)})
        if refined:
            return refined, "with_manual"
    return base, "name_only"


DUPLICATE_AUDIT = PREFIXES + """
SELECT DISTINCT ?a ?b WHERE {
  ?cls opdm:blockingProperty ?bp .
  ?a a ?cls . ?b a ?cls . FILTER (STR(?a) < STR(?b))
  ?a ?bp ?t . ?b ?bp ?t .
  FILTER NOT EXISTS { ?cls opdm:matchKeyProperty ?p . ?a ?p ?v . FILTER NOT EXISTS { ?b ?p ?v } }
  FILTER NOT EXISTS { ?cls opdm:matchKeyProperty ?p . ?b ?p ?v . FILTER NOT EXISTS { ?a ?p ?v } }
}"""


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    schema = load("core.ttl", "media.ttl", "manual.ttl")
    data = schema + load("examples/sample-abox.ttl", "examples/sample-manual-abox.ttl")
    shapes = load("shapes-data.ttl", "shapes-manual.ttl")

    print("== SHACL: shapes-data.ttl + shapes-manual.ttl")
    conforms, report, _ = validate(data, shacl_graph=shapes)
    check(conforms, "예시 데이터(기존 + 규격 · CAD · 설명서)가 규칙을 통과한다")
    if not conforms:
        print("    ", messages(report))

    bad = Graph() + data
    bad.set((CAD["31-R00-M4x10"], OPDM.assetRevision, Literal("R00")))
    bad.remove((CAD["31-R00-Bracket_L"], OPDM.assetRevision, None))                  # 리비전 없는 CAD 노드
    bad.remove((CHK["101"], OPDM.chunkId, None))                                      # Postgres 구절 번호 없는 구절
    bad.add((PL["1"], OPDM.purpose, Literal("reference")))                            # 목적 둘, 참고인데 결합 대상 있음
    bad.add((PL["2"], RDF.type, OPDM.PassageLink))
    bad.add((PL["2"], OPDM.aboutItem, PART["P-00000000001"]))
    bad.add((PL["2"], OPDM.onPassage, CHK["101"]))
    bad.add((PL["2"], OPDM.purpose, Literal("assembly")))
    bad.add((PL["2"], OPDM.mateItem, PART["P-00000000001"]))                                  # 자기 자신과 결합
    bad.set((PART["P-00000000004"], OPDM.length, Literal(-8)))                                # 음수 길이 (정수 리터럴도 걸린다)
    bad.set((PART["P-00000000004"], OPDM.threadSize, Literal("3mm")))                         # M 형식이 아님
    bad.set((CAD["31-R00-M3x8"], OPDM.specSource, Literal("guess")))                 # 목록에 없는 출처
    conforms, report, _ = validate(bad, shacl_graph=shapes)
    text = messages(report)
    check(not conforms, "망가뜨린 데이터는 거부된다")
    for needle in ["파일 리비전", "구절 번호", "결합 대상은 대상 품목과 다른", "길이는 mm", "M3, M4.5", "규격 출처"]:
        check(needle in text, f"  위반으로 잡힘: {needle}")
    focus = {short(report.value(r, SH.focusNode)) for r in report.subjects(RDF.type, SH.ValidationResult)}
    check({"1", "2"} <= focus, "  위반으로 잡힘: 목적이 둘 · 참고인데 결합 대상 있음(연결 1), 자기 자신과 결합(연결 2)")

    print("\n== OWL 2 RL 추론")
    inf = Graph() + data
    owlrl.DeductiveClosure(owlrl.OWLRL_Semantics).expand(inf)
    check((PART["P-00000000002"], OPDM.matesWith, PART["P-00000000010"]) in inf, "속성 사슬: 조립 구절의 두 품목이 matesWith")
    check((PART["P-00000000010"], OPDM.matesWith, PART["P-00000000002"]) in inf, "matesWith 는 대칭이다 (방향 없는 결합)")
    nodes_as_items = [n for n in inf.subjects(RDF.type, OPDM.CadNode) if (n, RDF.type, OPDM.Item) in inf]
    mentions_as_items = [m for m in inf.subjects(RDF.type, OPDM.SpecMention) if (m, RDF.type, OPDM.Item) in inf]
    check(not nodes_as_items and not mentions_as_items, "추론이 CAD 노드 · 설명서 언급을 품목으로 만들지 않는다 (규격 속성에 domain 없음)")
    check((PART["P-00000000001"], OPDM.specMaterial, MAT.M000001) in inf, "품목의 hasMaterial 이 specMaterial 로도 읽힌다 (CAD 노드와 같은 속성으로 비교)")
    check((PART["P-00000000020"], OPDM.hasComponentTransitive, PART["P-00000000001"]) in inf, "기존 BOM 추론은 그대로 동작한다")
    check(not [1 for s, o in inf.subject_objects(OWL.sameAs) if s != o], "추론이 개체를 합치지 않는다")

    print("\n== 규격 매칭")
    m3x8, m4x10 = CAD["31-R00-M3x8"], CAD["31-R00-M4x10"]
    cands, how = resolve(inf, m3x8, use_manual=False)
    check(cands == [PART["P-00000000001"], PART["P-00000000004"]], "M3x8: CAD 이름만으로는 후보가 둘 (스테인리스 · 아연도금 강)")
    cands, how = resolve(inf, m3x8)
    check(cands == [PART["P-00000000001"]] and how == "with_manual", "M3x8: 설명서의 'SUS304 M3x8'이 재료를 채워 P-00000000001 하나로 좁혀진다")

    cands, how = resolve(inf, m4x10)
    check(cands == [], "M4x10: 같은 규격의 등록 품목이 없다 → 등록 요청 제안 대상")

    fam = Graph() + inf                                                              # 계열 수준 언급: "스테인리스 볼트"
    fam.add((MEN["9"], RDF.type, OPDM.SpecMention))
    fam.add((MEN["9"], OPDM.inPassage, CHK["101"]))
    fam.add((MEN["9"], OPDM.threadSize, Literal("M3")))
    fam.add((MEN["9"], OPDM.specMaterial, CLS.M0111))
    fam.remove((MEN["1"], None, None))
    cands, how = resolve(fam, m3x8)
    check(cands == [PART["P-00000000001"]], "'스테인리스(계열)'라는 언급도 SUS304 품목만 남긴다 (등급 ⊂ 계열, 강 계열은 제외)")

    conflict = Graph() + inf                                                         # 언급이 CAD와 충돌하면 후보를 건드리지 않는다
    conflict.set((MEN["1"], OPDM.length, Literal(12.0)))
    cands, how = resolve(conflict, m3x8)
    check(cands == [PART["P-00000000001"], PART["P-00000000004"]] and how == "name_only", "CAD와 충돌하는 언급(길이 12)은 무시한다")

    print("\n== 뷰어 패널: 노드 → 설명서 · 결합 절차")
    mentions = [m for m in inf.subjects(RDF.type, OPDM.SpecMention) if compatible(inf, m3x8, m, CLS.C0101)]
    chunks = sorted({inf.value(m, OPDM.inPassage) for m in mentions})
    check(chunks == [CHK["101"]], "M3x8 을 언급한 설명서 구절 = 구절 101 (등록 품목이 없어도 규격으로 찾는다)")
    rows = sorted((short(a), short(b)) for l in inf.subjects(OPDM.onPassage, chunks[0])
                  for a in inf.objects(l, OPDM.aboutItem) for b in inf.objects(l, OPDM.mateItem))
    check(rows == [("P-00000000002", "P-00000000010")], "그 구절이 설명하는 결합 절차 = 브래킷 L ↔ 프레임 (근거 구절은 PassageLink 로 되짚는다)")
    q = PREFIXES + 'SELECT ?m WHERE { ?m skos:prefLabel|skos:altLabel ?l . FILTER (lcase(str(?l)) = "sts304") }'
    check([r.m for r in inf.query(q)] == [MAT.M000001], "설명서의 'STS304' 표기가 재료 SUS304 로 풀린다 (SKOS 동의어)")

    print("\n== 점검 질의: 같은 규격의 중복 등록")
    check(list(inf.query(DUPLICATE_AUDIT)) == [], "예시 데이터에는 같은 규격의 품목이 둘 있지 않다 (재료가 달라 M3x8 둘은 다른 규격)")
    dup = Graph() + inf
    for p in (OPDM.threadSize, OPDM.length, OPDM.specMaterial):
        for o in inf.objects(PART["P-00000000001"], p):
            dup.add((PART["P-00000000099"], p, o))
    dup.add((PART["P-00000000099"], RDF.type, CLS.C0101))
    found = [(short(r.a), short(r.b)) for r in dup.query(DUPLICATE_AUDIT)]
    check(found == [("P-00000000001", "P-00000000099")], "규격이 모두 같은 품목을 중복 후보로 잡는다")

    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
