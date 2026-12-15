import json
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
from anthropic import Anthropic
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from pydantic import ValidationError
from rdflib import Graph, RDF
from rdflib.namespace import DCTERMS, OWL

from agent.__main__ import main, save_result
from agent.documents import load_assets, load_documents
from agent.graph import build_graph, design_with_claude
from agent.models import Asset, Draft
from agent.ontology import BASE, OPDM, ROOT, export_graph, load_tbox, validate_draft

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"
EXAMPLES = ROOT / "agent/examples"


def sample():
    ev = [{"chunk_id": "pdm-101", "quote": "MOTOR-01은 REDUCER-01을 구동한다."}]
    cls = BASE + "class/C_reducer"
    relation = BASE + "relation/R_drives"
    return Draft.model_validate({
        "classes": [{"iri": cls, "parent_iri": str(OPDM.Item), "label_ko": "감속기",
                     "label_en": "Reducer", "definition": "회전 속도를 줄이고 토크를 전달하는 부품",
                     "evidence": [{"chunk_id": "pdm-101", "quote": "감속기는 모터의 회전 속도를 줄이고 토크를 전달하는 기계 부품이다."}]}],
        "relations": [{"iri": relation, "label_ko": "구동한다", "definition": "회전 동력을 전달하여 구동한다",
                       "domain_iri": str(OPDM.Item), "range_iri": str(OPDM.Item), "evidence": ev}],
        "entities": [{"id": "motor", "label": "MOTOR-01", "class_iri": str(OPDM.Item), "evidence": ev},
                     {"id": "reducer", "label": "REDUCER-01", "class_iri": cls, "evidence": ev}],
        "facts": [{"subject_id": "motor", "relation_iri": relation, "object_id": "reducer", "evidence": ev}],
        "asset_links": [
            {"entity_id": "reducer", "asset_id": "cad-reducer", "evidence": [{"chunk_id": "pdm-101", "quote": "CAD 파일 31의 R00 리비전에서 노드 /J1/REDUCER-01은 감속기 REDUCER-01이다."}]},
            {"entity_id": "reducer", "asset_id": "image-reducer", "evidence": [{"chunk_id": "pdm-101", "quote": "이미지 파일 32의 R00 리비전은 감속기 REDUCER-01의 사진이다."}]},
        ],
    })


class AgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.chunks = load_documents([EXAMPLES / "robot-doc-chunks.json"])
        cls.assets = load_assets(EXAMPLES / "assets.json")
        cls.tbox = load_tbox()

    def state(self):
        return {"run_id": str(uuid4()), "model": "test-model", "chunks": self.chunks,
                "assets": self.assets, "tbox": self.tbox, "attempts": 0}

    def validate(self, draft):
        return validate_draft(draft, self.chunks, self.assets, self.tbox)

    def test_valid_proposal_and_shared_cad_image_entity(self):
        self.assertTrue(self.validate(sample())["valid"])
        graph = export_graph(sample(), self.chunks, self.assets, str(uuid4()))
        subjects = set(graph.subjects(OPDM.hasRepresentation, None))
        self.assertEqual(len(subjects), 1)
        self.assertEqual(len(list(graph.objects(next(iter(subjects)), OPDM.hasRepresentation))), 2)
        self.assertTrue(list(graph.subjects(RDF.type, RDF.Statement)))
        self.assertTrue(list(graph.triples((None, DCTERMS.source, None))))
        self.assertEqual(len(graph), len(Graph().parse(data=graph.serialize(format="turtle"), format="turtle")))

    def test_evidence_must_exist_and_match_exact_quote(self):
        for change in ({"chunk_id": "missing"}, {"quote": "invented sentence"}):
            draft = sample()
            draft.facts[0].evidence[0] = draft.facts[0].evidence[0].model_copy(update=change)
            self.assertFalse(self.validate(draft)["valid"])

    def test_relation_domain_range_and_unknown_references(self):
        for field, value in [("range_iri", str(OPDM.Material)), ("domain_iri", BASE + "missing")]:
            draft = sample()
            setattr(draft.relations[0], field, value)
            self.assertFalse(self.validate(draft)["valid"])
        draft = sample()
        draft.facts[0].object_id = "missing"
        self.assertFalse(self.validate(draft)["valid"])

    def test_cannot_redefine_core_or_use_new_parent(self):
        for field, value in [("iri", str(OPDM.Item)), ("parent_iri", BASE + "class/missing"),
                             ("parent_iri", BASE + "class/C_reducer")]:
            draft = sample()
            setattr(draft.classes[0], field, value)
            self.assertFalse(self.validate(draft)["valid"])

    def test_duplicate_class_relation_and_entity(self):
        for field in ("classes", "relations", "entities"):
            draft = sample()
            getattr(draft, field).append(getattr(draft, field)[0])
            self.assertFalse(self.validate(draft)["valid"])
        draft = sample()
        draft.classes.append(draft.classes[0].model_copy(update={"iri": BASE + "class/C_other"}))
        self.assertFalse(self.validate(draft)["valid"])

    def test_no_unknown_asset_or_material_representation(self):
        draft = sample()
        draft.asset_links[0].asset_id = "invented"
        self.assertFalse(self.validate(draft)["valid"])
        draft = sample()
        draft.entities[1].class_iri = str(OPDM.Material)
        self.assertFalse(self.validate(draft)["valid"])

    def test_spec_name_produces_review_warning(self):
        draft = sample()
        draft.classes[0].label_ko = "M3 볼트"
        result = self.validate(draft)
        self.assertTrue(result["valid"])
        self.assertTrue(result["warnings"])

    def test_repair_once_and_stop_on_failure(self):
        calls = []

        def broken(state):
            calls.append(state)
            draft = sample()
            draft.facts[0].evidence[0].quote = "made up"
            return draft

        graph = build_graph(InMemorySaver(), broken)
        result = graph.invoke(self.state(), {"configurable": {"thread_id": "failure"}})
        self.assertEqual(len(calls), 2)
        self.assertEqual(result["status"], "validation_failed")
        self.assertNotIn("__interrupt__", result)
        self.assertTrue(calls[1]["validation"]["errors"])

    def test_schema_error_is_repaired(self):
        calls = []

        def designer(state):
            calls.append(state)
            return {"unexpected": True} if len(calls) == 1 else sample()

        result = build_graph(InMemorySaver(), designer).invoke(self.state(), {"configurable": {"thread_id": "repair"}})
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(result["status"], "pending_review")
        self.assertTrue(result["__interrupt__"])

    def test_sqlite_resume_across_graph_instances(self):
        for decision, status in [("accept", "accepted"), ("reject", "rejected")]:
            with self.subTest(decision=decision), tempfile.TemporaryDirectory() as temp:
                db = str(Path(temp) / "state.sqlite")
                config = {"configurable": {"thread_id": "review"}}
                state = self.state()
                with SqliteSaver.from_conn_string(db) as saver:
                    result = build_graph(saver, lambda _: sample()).invoke(state, config)
                    self.assertEqual(result["status"], "pending_review")
                with SqliteSaver.from_conn_string(db) as saver:
                    def never_call(_):
                        self.fail("Review must not call the model again")
                    graph = build_graph(saver, never_call)
                    result = graph.invoke(Command(resume={"decision": decision, "reviewer": "tester", "note": "checked"}), config)
                    self.assertEqual(result["status"], status)
                    self.assertFalse(graph.get_state(config).next)
                    directory = save_result(result, Path(temp))
                    self.assertTrue((directory / "proposal.ttl").is_file())
                    self.assertEqual(json.loads((directory / "result.json").read_text(encoding="utf-8"))["status"], status)

    def test_cli_rejects_unknown_review(self):
        with tempfile.TemporaryDirectory() as temp, patch("agent.__main__.load_dotenv"):
            self.assertEqual(main(["--store", temp, "show", str(uuid4())]), 1)

    def test_cli_run_show_review_and_refuse_second_review(self):
        with tempfile.TemporaryDirectory() as temp, patch("agent.__main__.load_dotenv"), \
                patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-only"}), \
                patch("agent.__main__.build_graph", side_effect=lambda saver: build_graph(saver, lambda _: sample())), \
                patch("sys.stdout", new_callable=io.StringIO), patch("sys.stderr", new_callable=io.StringIO):
            prefix = ["--store", temp]
            self.assertEqual(main([*prefix, "run", str(EXAMPLES / "robot-doc-chunks.json"),
                                   "--assets", str(EXAMPLES / "assets.json")]), 0)
            result_path = next(Path(temp).glob("*/result.json"))
            result = json.loads(result_path.read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "pending_review")
            run_id = result["run_id"]
            self.assertEqual(main([*prefix, "show", run_id]), 0)
            review = [*prefix, "review", run_id, "--decision", "accept", "--reviewer", "tester", "--note", "checked"]
            self.assertEqual(main(review), 0)
            self.assertEqual(main(review), 1)
            self.assertEqual(json.loads(result_path.read_text(encoding="utf-8"))["status"], "accepted")

    def test_failed_validation_does_not_export_turtle(self):
        state = {**self.state(), "draft": sample().model_dump(), "status": "validation_failed",
                 "validation": {"valid": False, "errors": ["invalid"]}}
        with tempfile.TemporaryDirectory() as temp:
            directory = save_result(state, Path(temp))
            self.assertFalse((directory / "proposal.ttl").exists())

    def test_asset_identifiers_are_revision_specific(self):
        first = export_graph(sample(), self.chunks, self.assets, "test")
        changed = [{**a, "revision": "R01"} for a in self.assets]
        second = export_graph(sample(), self.chunks, changed, "test")
        self.assertTrue(set(first.subjects(RDF.type, OPDM.CadNode)).isdisjoint(second.subjects(RDF.type, OPDM.CadNode)))

    def test_asset_bounds_and_cad_node_validation(self):
        for change in ({"bbox": [0.9, 0, 0.2, 1]}, {"bbox": [0, 0, float("nan"), 1]}, {"node_id": "bad"}):
            with self.assertRaises(ValidationError):
                Asset.model_validate({**self.assets[1], **change})
        with self.assertRaises(ValidationError):
            Asset.model_validate({**self.assets[0], "node_id": None})

    def test_document_ids_page_and_chunk_limit(self):
        self.assertEqual(self.chunks[0]["id"], "pdm-101")
        self.assertEqual(self.chunks[0]["page"], 1)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "spec.txt"
            path.write_text("가나다 " * 2000, encoding="utf-8")
            chunks = load_documents([path])
            self.assertGreater(len(chunks), 1)
            self.assertEqual(chunks, load_documents([path]))
            with self.assertRaises(ValueError):
                load_documents([path, path])
            path.write_text("x" * 130000, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "120,000"):
                load_documents([path])
            path.write_text("", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_documents([path])

    def test_blank_pdf_requires_ocr(self):
        from pypdf import PdfWriter
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "scan.pdf"
            writer = PdfWriter()
            writer.add_blank_page(width=200, height=200)
            writer.write(path)
            with self.assertRaisesRegex(ValueError, "OCR"):
                load_documents([path])

    def test_pdf_preserves_page_evidence(self):
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "spec.pdf"
            writer = PdfWriter()
            for text in ("Motor drives reducer.", "Reducer transfers torque."):
                page = writer.add_blank_page(width=200, height=200)
                font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                         NameObject("/Subtype"): NameObject("/Type1"),
                                         NameObject("/BaseFont"): NameObject("/Helvetica")})
                page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
                stream = DecodedStreamObject()
                stream.set_data(f"BT /F1 10 Tf 10 100 Td ({text}) Tj ET".encode())
                page[NameObject("/Contents")] = writer._add_object(stream)
            writer.write(path)
            chunks = load_documents([path])
            self.assertEqual([c["page"] for c in chunks], [1, 2])
            self.assertIn("Motor drives reducer.", chunks[0]["text"])

    def test_invalid_pdm_json_and_duplicate_asset_ids(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "input.json"
            for payload in (["bad row"], [{"id": -1, "document_file_id": 2, "body": "bad"}]):
                path.write_text(json.dumps(payload), encoding="utf-8")
                with self.assertRaises(ValidationError):
                    load_documents([path])
            path.write_text(json.dumps([self.assets[0], self.assets[0]]), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "unique"):
                load_assets(path)

    def test_official_sdk_structured_output_with_mock_http(self):
        def handler(request):
            body = json.loads(request.content)
            self.assertEqual(body["output_config"]["format"]["type"], "json_schema")
            self.assertNotIn("tool_choice", body)
            return httpx.Response(200, json={
                "id": "msg_test", "type": "message", "role": "assistant", "model": "test-model",
                "content": [{"type": "text", "text": sample().model_dump_json()}],
                "stop_reason": "end_turn", "stop_sequence": None,
                "usage": {"input_tokens": 10, "output_tokens": 10},
            })
        client = Anthropic(api_key="test-only", http_client=httpx.Client(transport=httpx.MockTransport(handler)))
        with patch("anthropic.Anthropic", return_value=client):
            self.assertEqual(design_with_claude(self.state()), sample())


if __name__ == "__main__":
    unittest.main()
