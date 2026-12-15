import argparse
import json
import os
import sys
from pathlib import Path
from uuid import UUID, uuid4

from dotenv import load_dotenv
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from .documents import load_assets, load_documents
from .graph import build_graph
from .models import Draft, Review
from .ontology import ROOT, export_graph, load_tbox


def save_result(state: dict, store: Path) -> Path:
    directory = store / str(UUID(state["run_id"]))
    directory.mkdir(parents=True, exist_ok=True)
    result = {key: value for key, value in state.items() if key != "tbox"}
    files = {"result.json": json.dumps(result, ensure_ascii=False, indent=2),
             "tbox-snapshot.ttl": state["tbox"]}
    if state.get("validation", {}).get("valid") and state.get("draft") is not None:
        files["proposal.ttl"] = export_graph(Draft.model_validate(state["draft"]),
                                             state["chunks"], state["assets"], state["run_id"]).serialize(format="turtle")
    for name, content in files.items():
        temporary = directory / (name + ".tmp")
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(directory / name)
    return directory


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Document → ontology proposal → human review (local files only)")
    parser.add_argument("--store", type=Path, default=ROOT / "agent/.runs")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Read documents and create an ontology proposal")
    run.add_argument("documents", nargs="+", type=Path)
    run.add_argument("--assets", type=Path, help="CAD/image anchor manifest JSON")
    run.add_argument("--taxonomy", type=Path, action="append", default=[], help="Additional existing TBox TTL (repeatable)")
    run.add_argument("--model", help="Claude model; defaults to ONTOLOGY_MODEL")
    for name in ("show", "review"):
        command = commands.add_parser(name)
        command.add_argument("run_id", type=lambda value: str(UUID(value)))
        if name == "review":
            command.add_argument("--decision", choices=["accept", "reject"], required=True)
            command.add_argument("--reviewer", required=True)
            command.add_argument("--note", required=True)
    args = parser.parse_args(argv)
    load_dotenv(ROOT / ".env")
    os.environ.setdefault("LANGSMITH_HIDE_INPUTS", "true")
    os.environ.setdefault("LANGSMITH_HIDE_OUTPUTS", "true")

    try:
        if args.command == "run":
            state = {"run_id": str(uuid4()), "model": args.model or os.getenv("ONTOLOGY_MODEL", "claude-opus-5-5"),
                     "chunks": load_documents(args.documents), "assets": load_assets(args.assets),
                     "tbox": load_tbox(args.taxonomy), "attempts": 0, "status": "running"}
            if not os.getenv("ANTHROPIC_API_KEY"):
                raise ValueError("ANTHROPIC_API_KEY is required in the environment or root .env")
            run_id = state["run_id"]
        else:
            run_id = args.run_id
            if not (args.store / "checkpoints.sqlite").is_file():
                raise ValueError("No checkpoint store found")
        args.store.mkdir(parents=True, exist_ok=True)
        # shortcut: SQLite is a local single-user review store; use Postgres + PDM auth for a service.
        with SqliteSaver.from_conn_string(str(args.store / "checkpoints.sqlite")) as saver:
            graph = build_graph(saver)
            config = {"configurable": {"thread_id": run_id}, "recursion_limit": 12,
                      "metadata": {"agent_run_id": run_id}, "run_name": "onto-pdm-ontology"}
            if args.command == "run":
                print(f"run_id: {run_id}", flush=True)
                graph.invoke(state, config)
            else:
                snapshot = graph.get_state(config)
                if not snapshot.values:
                    raise ValueError("Unknown run_id")
                if args.command == "review":
                    if snapshot.values.get("status") != "pending_review" or snapshot.next != ("human_review",):
                        raise ValueError("Only a validated proposal awaiting review can be reviewed")
                    review = Review(decision=args.decision, reviewer=args.reviewer, note=args.note)
                    graph.invoke(Command(resume=review.model_dump()), config)
            result = graph.get_state(config).values
            directory = save_result(result, args.store)
        print(f"status: {result['status']}\noutput: {directory}")
        return 2 if result["status"] == "validation_failed" else 0
    except (ValueError, OSError, KeyError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    from anthropic import APIError

    try:
        sys.exit(main())
    except APIError as exc:
        # Provider response bodies may contain document text; report only safe metadata.
        print(f"Claude request failed: {type(exc).__name__} (status={getattr(exc, 'status_code', None)})", file=sys.stderr)
        sys.exit(1)
