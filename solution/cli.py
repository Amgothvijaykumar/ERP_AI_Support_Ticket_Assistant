import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

from .core import predict, prediction_error, viewer_output
from .groq import GroqError, load_dotenv, validate_model_available
from .retrieval import ROOT, build_documents, load_index, write_index

LOGGER = logging.getLogger("solution")
INDEX_PATH = ROOT / "index/knowledge.json"


def _read_jsonl(path):
    with Path(path).open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            yield line_number, json.loads(line)


def _analyze_one(ticket, documents):
    started = time.perf_counter()
    try:
        return predict(ticket, documents)
    except (GroqError, ValueError, KeyError, TypeError) as exc:
        LOGGER.error("Ticket %s: %s", ticket.get("ticket_id", "unknown"), exc)
        failed = prediction_error(ticket)
        failed["telemetry"]["latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
        return failed


def command_index(args):
    documents = build_documents(args.tickets)
    write_index(args.output, documents)
    print(f"Indexed {len(documents)} sources at {args.output}")


def command_predict(args):
    documents = load_index(args.index)
    if not os.environ.get("GROQ_API_KEY"):
        LOGGER.warning("GROQ_API_KEY is not set; predictions will use local fallback analysis.")
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as output:
        for line_number, ticket in _read_jsonl(args.input):
            try:
                prediction = _analyze_one(ticket, documents)
            except json.JSONDecodeError as exc:
                LOGGER.error("Input line %d is invalid JSON: %s", line_number, exc)
                prediction = prediction_error({"ticket_id": "unknown"})
            output.write(json.dumps(prediction, ensure_ascii=False) + "\n")
    print(f"Wrote predictions to {output_path}")


def _f1(predicted, actual):
    true_positive = sum(p and a for p, a in zip(predicted, actual))
    false_positive = sum(p and not a for p, a in zip(predicted, actual))
    false_negative = sum(not p and a for p, a in zip(predicted, actual))
    denominator = 2 * true_positive + false_positive + false_negative
    if denominator == 0:
        return 1.0
    return 2 * true_positive / denominator


def command_evaluate(args):
    documents = load_index(args.index)
    validate_model_available()
    if not os.environ.get("GROQ_API_KEY"):
        LOGGER.warning("GROQ_API_KEY is not set; evaluating the local fallback analysis.")
    gold_items = json.loads(Path(args.gold).read_text(encoding="utf-8"))
    predictions = [_analyze_one(item["input"], documents) for item in gold_items]
    failed = [
        prediction["ticket_id"]
        for prediction in predictions
        if prediction["telemetry"]["model"] == "error"
    ]
    if failed:
        raise RuntimeError(
            "Groq analysis failed for ticket(s) "
            + ", ".join(failed)
            + "; metrics were not updated."
        )
    solvability = [
        prediction["solvable_by_ai"]["value"] == item["gold"]["solvable_by_ai"]
        for prediction, item in zip(predictions, gold_items)
    ]
    predicted_unclear = [not prediction["clarity"]["is_clear"] for prediction in predictions]
    gold_unclear = [not item["gold"]["is_clear"] for item in gold_items]
    predicted_technical = [prediction["requires_technical_team"] for prediction in predictions]
    gold_technical = [item["gold"]["requires_technical_team"] for item in gold_items]
    citation_items = [
        (prediction, item["gold"]["relevant_source_ids"])
        for prediction, item in zip(predictions, gold_items)
        if item["gold"]["relevant_source_ids"]
    ]
    citation_hit_rate = (
        sum(bool({citation["id"] for citation in prediction["citations"]} & set(source_ids))
            for prediction, source_ids in citation_items) / len(citation_items)
        if citation_items
        else 0
    )
    metrics = {
        "solvability_accuracy": round(sum(solvability) / len(gold_items), 4),
        "clarity_f1": round(_f1(predicted_unclear, gold_unclear), 4),
        "technical_routing_f1": round(_f1(predicted_technical, gold_technical), 4),
        "citation_hit_rate": round(citation_hit_rate, 4),
        "avg_cost_usd_per_ticket": round(
            sum(prediction["telemetry"]["cost_usd"] for prediction in predictions)
            / len(predictions),
            4,
        ),
    }
    result = {
        "schema_version": "1.0",
        "candidate_name": os.environ.get("CANDIDATE_NAME", "Candidate"),
        "dataset": Path(args.gold).name,
        "n_tickets": len(gold_items),
        "metrics": metrics,
    }
    output_path = Path(args.out)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


def command_view(args):
    predictions = {}
    for _, prediction in _read_jsonl(args.predictions):
        predictions[prediction["ticket_id"]] = prediction
    if args.ticket_id not in predictions:
        raise ValueError(f"Ticket {args.ticket_id} was not found in {args.predictions}")
    view = viewer_output(
        predictions[args.ticket_id],
        role=args.role,
        user=args.user,
        assigned_to=args.assigned_to,
    )
    print(json.dumps(view, indent=2, ensure_ascii=False))


def build_parser():
    parser = argparse.ArgumentParser(prog="python -m solution")
    subparsers = parser.add_subparsers(dest="command", required=True)

    index = subparsers.add_parser("index", help="Build the local knowledge index")
    index.add_argument("--tickets", default="data/tickets/past_tickets.json")
    index.add_argument("--output", default=str(INDEX_PATH))
    index.set_defaults(func=command_index)

    prediction = subparsers.add_parser("predict", help="Analyze ticket JSONL")
    prediction.add_argument("--input", required=True)
    prediction.add_argument("--output", required=True)
    prediction.add_argument("--index", default=str(INDEX_PATH))
    prediction.set_defaults(func=command_predict)

    evaluate = subparsers.add_parser("evaluate", help="Evaluate against labeled tickets")
    evaluate.add_argument("--gold", default="data/tickets/practice_tickets.json")
    evaluate.add_argument("--out", default="submission/metrics.json")
    evaluate.add_argument("--index", default=str(INDEX_PATH))
    evaluate.set_defaults(func=command_evaluate)

    view = subparsers.add_parser("view", help="Render a prediction for a specific viewer")
    view.add_argument("--predictions", required=True)
    view.add_argument("--ticket-id", required=True)
    view.add_argument("--role", required=True, choices=("client", "support", "functional", "developer"))
    view.add_argument("--user")
    view.add_argument("--assigned-to")
    view.set_defaults(func=command_view)
    return parser


def main(argv=None):
    load_dotenv(ROOT / ".env")
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except (GroqError, RuntimeError, OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
