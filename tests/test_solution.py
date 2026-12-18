import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from solution.core import predict, viewer_output
from solution.groq import analyze
from solution.retrieval import build_documents

ROOT = Path(__file__).resolve().parents[1]


class PredictionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.documents = build_documents()

    def test_prediction_includes_only_known_citations(self):
        ticket = {
            "ticket_id": "T-99001",
            "subject": "Serial number loses zeroes",
            "description": "INV-SER-014 strips the leading zero from the uploaded serial.",
            "module": "inventory",
        }
        prediction = predict(ticket, self.documents)
        known_ids = {document["id"] for document in self.documents}
        self.assertTrue(prediction["citations"])
        self.assertTrue(all(item["id"] in known_ids for item in prediction["citations"]))
        self.assertEqual(prediction["classification"]["module"], "inventory")

    def test_technical_fix_is_only_returned_to_assigned_developer(self):
        prediction = {
            "ticket_id": "T-99002",
            "classification": {"module": "inventory"},
            "visibility": "technical_restricted",
            "requires_technical_team": True,
            "solution": {"summary": "Escalated.", "steps": [], "audience": "client"},
            "technical_solution": {
                "root_cause_hypothesis": "Private diagnosis",
                "fix_steps": ["Private repair"],
            },
        }
        for role, user, assigned_to in (
            ("client", None, None),
            ("support", None, None),
            ("developer", "dev-2", "dev-1"),
            ("developer", None, "dev-1"),
        ):
            rendered = viewer_output(prediction, role, user, assigned_to)
            self.assertNotIn("technical_solution", rendered)
            self.assertNotIn("Private repair", json.dumps(rendered))
        assigned = viewer_output(prediction, "developer", "dev-1", "dev-1")
        self.assertEqual(assigned["technical_solution"], prediction["technical_solution"])

    def test_out_of_scope_request_is_manual(self):
        ticket = {
            "ticket_id": "T-99003",
            "subject": "New feature",
            "description": "Please build a new feature for birthday coupons.",
            "module": "sales",
        }
        prediction = predict(ticket, self.documents)
        self.assertFalse(prediction["solvable_by_ai"]["value"])
        self.assertEqual(prediction["visibility"], "manual")
        self.assertIsNone(prediction["solution"])

    def test_module_inference_uses_issue_context_not_only_portal_value(self):
        practice = json.loads((ROOT / "data/tickets/practice_tickets.json").read_text())
        tickets = {item["input"]["ticket_id"]: item["input"] for item in practice}
        for ticket_id in ("T-20015", "T-20016"):
            prediction = predict(tickets[ticket_id], self.documents)
            expected = "hr_payroll" if ticket_id == "T-20015" else "other"
            self.assertEqual(prediction["classification"]["module"], expected)

    def test_ambiguous_unmatched_ticket_does_not_get_a_false_citation(self):
        ticket = {
            "ticket_id": "T-99004",
            "subject": "Statement leaves out a bill",
            "description": "FIN-STMT-733: customer statement misses one posted bill. Same customer and period, not a draft; all statuses selected.",
            "module": "finance",
        }
        prediction = predict(ticket, self.documents)
        self.assertEqual(prediction["citations"], [])


class GroqClientTests(unittest.TestCase):
    def test_client_uses_groq_chat_completions_and_reports_usage(self):
        response_body = {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "solvable_by_ai": True,
                        "is_clear": True,
                        "missing_information": [],
                        "suggested_rewrite": None,
                        "module": "inventory",
                        "requires_technical_team": False,
                    })
                }
            }],
            "usage": {"prompt_tokens": 23, "completion_tokens": 17},
        }

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps(response_body).encode()

        with patch.dict(os.environ, {"GROQ_API_KEY": "test-key", "GROQ_MODEL": "test-model"}):
            with patch("solution.groq.urllib.request.urlopen", return_value=FakeResponse()) as urlopen:
                result = analyze({"ticket_id": "T-99005"}, [])

        self.assertEqual(urlopen.call_args.args[0].full_url, "https://api.groq.com/openai/v1/chat/completions")
        self.assertEqual(urlopen.call_args.args[0].get_header("User-agent"), "erp-support-assistant/1.0")
        request_payload = json.loads(urlopen.call_args.args[0].data)
        self.assertEqual(request_payload["reasoning_effort"], "low")
        self.assertEqual(request_payload["reasoning_format"], "hidden")
        self.assertEqual(result["module"], "inventory")
        self.assertEqual(result["_usage"]["input_tokens"], 23)
        self.assertEqual(result["_usage"]["output_tokens"], 17)


if __name__ == "__main__":
    unittest.main()
