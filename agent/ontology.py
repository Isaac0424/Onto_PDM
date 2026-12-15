import hashlib
import json
import re
from pathlib import Path

from pyshacl import validate
from rdflib import BNode, Graph, Literal, Namespace, RDF, URIRef
from rdflib.namespace import DCTERMS, OWL, PROV, RDFS, SH, SKOS

from .models import Draft

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://ontology.example.com/onto-pdm/"
OPDM = Namespace(BASE + "core#")


def load_tbox(paths=()) -> str:
    graph = Graph()
    for path in [ROOT / "ontology/core.ttl", ROOT / "ontology/media.ttl", *paths]:
        graph.parse(path, format="turtle")
    text = graph.serialize(format="turtle")
    if len(text) > 120_000:
        raise ValueError("TBox exceeds 120,000 characters; provide a relevant taxonomy subset")
    return text


def is_subclass(graph: Graph, child, parent) -> bool:
    return URIRef(parent) in graph.transitive_objects(URIRef(child), RDFS.subClassOf)


def tbox_delta(draft: Draft) -> Graph:
    graph = Graph()
    graph.bind("opdm", OPDM)
    graph.bind("skos", SKOS)
    for cls in draft.classes:
        node = URIRef(cls.iri)
        graph.add((node, RDF.type, OWL.Class))
        graph.add((node, RDFS.subClassOf, URIRef(cls.parent_iri)))
        graph.add((node, SKOS.prefLabel, Literal(cls.label_ko, lang="ko")))
        graph.add((node, SKOS.prefLabel, Literal(cls.label_en, lang="en")))
        graph.add((node, SKOS.definition, Literal(cls.definition, lang="ko")))
    for rel in draft.relations:
        node = URIRef(rel.iri)
        graph.add((node, RDF.type, OWL.ObjectProperty))
        graph.add((node, SKOS.prefLabel, Literal(rel.label_ko, lang="ko")))
        graph.add((node, SKOS.definition, Literal(rel.definition, lang="ko")))
        graph.add((node, RDFS.domain, URIRef(rel.domain_iri)))
        graph.add((node, RDFS.range, URIRef(rel.range_iri)))
    return graph


def validate_draft(draft: Draft, chunks: list[dict], assets: list[dict], tbox: str) -> dict:
    base = Graph().parse(data=tbox, format="turtle")
    merged = base + tbox_delta(draft)
    errors, warnings = [], []
    chunk_map = {c["id"]: c["text"] for c in chunks}
    asset_ids = {a["id"] for a in assets}
    entities = {e.id: e for e in draft.entities}

    for label, values in [("class/relation IRI", [x.iri for x in [*draft.classes, *draft.relations]]),
                          ("entity ID", [e.id for e in draft.entities])]:
        if len(values) != len(set(values)):
            errors.append(f"Duplicate {label}")
    for proposal in [*draft.classes, *draft.relations, *draft.entities, *draft.facts, *draft.asset_links]:
        for ev in proposal.evidence:
            if ev.chunk_id not in chunk_map or ev.quote not in chunk_map[ev.chunk_id]:
                errors.append(f"Evidence must quote the exact source text: {ev.chunk_id}")
    for cls in draft.classes:
        if not re.fullmatch(re.escape(BASE) + r"class/[A-Za-z0-9_-]+", cls.iri):
            errors.append(f"New class must use the class/ namespace: {cls.iri}")
        if (URIRef(cls.iri), None, None) in base:
            errors.append(f"Cannot redefine an existing class: {cls.iri}")
        if (URIRef(cls.parent_iri), RDF.type, OWL.Class) not in base or not any(
            is_subclass(base, cls.parent_iri, root) for root in (OPDM.Item, OPDM.Material)
        ):
            errors.append(f"Parent must be an existing Item/Material class: {cls.parent_iri}")
    relation_labels = {}
    for rel in base.subjects(RDF.type, OWL.ObjectProperty):
        for label in [*base.objects(rel, SKOS.prefLabel), *base.objects(rel, SKOS.altLabel)]:
            relation_labels[str(label).strip().casefold()] = str(rel)
    for rel in draft.relations:
        if not re.fullmatch(re.escape(BASE) + r"relation/[A-Za-z0-9_-]+", rel.iri):
            errors.append(f"New relation must use the relation/ namespace: {rel.iri}")
        if (URIRef(rel.iri), None, None) in base:
            errors.append(f"Cannot redefine an existing relation: {rel.iri}")
        key = rel.label_ko.casefold()
        if key in relation_labels:
            errors.append(f"Reuse the relation with this label: {relation_labels[key]}")
        relation_labels[key] = rel.iri
        for endpoint in (rel.domain_iri, rel.range_iri):
            if (URIRef(endpoint), RDF.type, OWL.Class) not in merged:
                errors.append(f"Unknown relation domain/range: {endpoint}")
    for entity in draft.entities:
        if (URIRef(entity.class_iri), RDF.type, OWL.Class) not in merged or not any(
            is_subclass(merged, entity.class_iri, root) for root in (OPDM.Item, OPDM.Material, OPDM.Product)
        ):
            errors.append(f"Entity requires an Item, Material or Product class: {entity.id}")
    for fact in draft.facts:
        prop = URIRef(fact.relation_iri)
        if fact.subject_id not in entities or fact.object_id not in entities:
            errors.append("Fact references an unknown entity")
            continue
        if (prop, RDF.type, OWL.ObjectProperty) not in merged:
            errors.append(f"Unknown object relation: {prop}")
            continue
        for parent in merged.transitive_objects(prop, RDFS.subPropertyOf):
            for predicate, entity_id in [(RDFS.domain, fact.subject_id), (RDFS.range, fact.object_id)]:
                for required in merged.objects(parent, predicate):
                    if not is_subclass(merged, entities[entity_id].class_iri, required):
                        errors.append(f"Relation domain/range mismatch: {entity_id}, {prop}, {required}")
    for link in draft.asset_links:
        if link.asset_id not in asset_ids or link.entity_id not in entities:
            errors.append("Asset link references an unknown asset/entity")
        elif not is_subclass(merged, entities[link.entity_id].class_iri, OPDM.Item):
            errors.append("Only Item instances can have CAD/image representations")
    if not any([draft.classes, draft.relations, draft.entities, draft.facts, draft.asset_links]):
        warnings.append("No grounded ontology proposals were found")
    _, report, _ = validate(merged, shacl_graph=str(ROOT / "ontology/shapes-taxonomy.ttl"),
                            inference="none", allow_warnings=True)
    for result in report.subjects(RDF.type, SH.ValidationResult):
        target = warnings if report.value(result, SH.resultSeverity) == SH.Warning else errors
        target.append(str(report.value(result, SH.resultMessage)))
    return {"valid": not errors, "errors": sorted(set(errors)), "warnings": sorted(set(warnings))}


def export_graph(draft: Draft, chunks: list[dict], assets: list[dict], run_id: str) -> Graph:
    graph = tbox_delta(draft)
    run = URIRef(f"urn:onto-pdm:run:{run_id}")
    graph.add((run, RDF.type, PROV.Activity))
    chunk_nodes = {c["id"]: URIRef(f"urn:onto-pdm:chunk:{c['id']}") for c in chunks}
    for chunk in chunks:
        node = chunk_nodes[chunk["id"]]
        graph.add((node, RDF.type, OPDM.DocumentChunk))
        graph.add((node, RDF.value, Literal(chunk["text"])))
        graph.add((node, DCTERMS.source, Literal(chunk["source"])))
        graph.add((node, DCTERMS.isPartOf, Literal(chunk["document_id"])))
        if chunk["page"] is not None:
            graph.add((node, OPDM.pageNumber, Literal(chunk["page"])))

    def evidence(node, refs):
        graph.add((node, PROV.wasGeneratedBy, run))
        for ref in refs:
            quote = BNode()
            graph.add((node, DCTERMS.source, quote))
            graph.add((quote, DCTERMS.source, chunk_nodes[ref.chunk_id]))
            graph.add((quote, RDF.value, Literal(ref.quote)))

    def assertion(subject, predicate, obj, refs):
        graph.add((subject, predicate, obj))
        statement = BNode()
        for p, value in [(RDF.type, RDF.Statement), (RDF.subject, subject),
                         (RDF.predicate, predicate), (RDF.object, obj)]:
            graph.add((statement, p, value))
        evidence(statement, refs)

    for proposal in [*draft.classes, *draft.relations]:
        evidence(URIRef(proposal.iri), proposal.evidence)
    entity_nodes = {e.id: URIRef(f"urn:onto-pdm:run:{run_id}:entity:{e.id}") for e in draft.entities}
    for entity in draft.entities:
        node = entity_nodes[entity.id]
        graph.add((node, SKOS.prefLabel, Literal(entity.label)))
        assertion(node, RDF.type, URIRef(entity.class_iri), entity.evidence)
    for fact in draft.facts:
        assertion(entity_nodes[fact.subject_id], URIRef(fact.relation_iri),
                  entity_nodes[fact.object_id], fact.evidence)
    asset_nodes = {}
    for asset in assets:
        identity = {k: v for k, v in asset.items() if k not in {"id", "label"}}
        digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        node = asset_nodes[asset["id"]] = URIRef(f"urn:onto-pdm:asset:{digest}")
        graph.add((node, RDF.type, OPDM.CadNode if asset["kind"] == "cad" else OPDM.ImageRegion))
        graph.add((node, SKOS.prefLabel, Literal(asset["label"])))
        graph.add((node, OPDM.documentFileId, Literal(asset["document_file_id"])))
        graph.add((node, OPDM.assetRevision, Literal(asset["revision"])))
        if asset["node_id"]:
            graph.add((node, OPDM.nodeId, Literal(asset["node_id"])))
        if asset["bbox"] is not None:
            graph.add((node, OPDM.boundingBox, Literal(json.dumps(asset["bbox"]))))
    for link in draft.asset_links:
        assertion(entity_nodes[link.entity_id], OPDM.hasRepresentation,
                  asset_nodes[link.asset_id], link.evidence)
    return graph
