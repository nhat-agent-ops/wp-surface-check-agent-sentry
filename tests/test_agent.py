"""Offline tests: local fake WP site + captured Sentry spans.

Run:  python -m unittest discover -s tests -v
No DSN, no API keys, no network beyond 127.0.0.1.
"""

import os
import sys
import threading
import unittest
from http.server import HTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "examples"))

os.environ.pop("SENTRY_DSN", None)
os.environ.pop("GEMINI_API_KEY", None)
os.environ.pop("OPENAI_API_KEY", None)

import sentry_sdk  # noqa: E402
from demo_server import Handler  # noqa: E402
from wp_surface_agent.agent import (  # noqa: E402
    LocalPlanner, build_findings, init_sentry, run_agent,
)

CAPTURED: list[dict] = []


def capture_span(span, hint):
    CAPTURED.append(span)
    return span


class AgentTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        init_sentry(dsn="https://public@o0.ingest.sentry.io/0",
                    before_send_span=capture_span)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        CAPTURED.clear()

    def spans_by_op(self, op):
        sentry_sdk.flush(timeout=2)
        return [s for s in CAPTURED
                if s.get("attributes", {}).get("sentry.op") == op]

    def test_fixed_run_findings_and_spans(self):
        report = run_agent(self.base, mode="fixed", model=LocalPlanner())
        titles = " | ".join(f["title"] for f in report.findings)
        self.assertIn("generator meta", titles)
        self.assertIn("users endpoint", titles)
        self.assertIn("xmlrpc", titles)
        self.assertIn("readme.html", titles)
        self.assertIn("Missing security header", titles)

        roots = self.spans_by_op("gen_ai.invoke_agent")
        chats = self.spans_by_op("gen_ai.chat")
        tools = self.spans_by_op("gen_ai.execute_tool")
        self.assertEqual(len(roots), 1)
        self.assertEqual(len(chats), 2)
        self.assertEqual(len(tools), 7)
        # token usage on every chat span + root totals
        for c in chats:
            attrs = c["attributes"]
            self.assertGreater(attrs["gen_ai.usage.input_tokens"], 0)
            self.assertEqual(
                attrs["gen_ai.usage.total_tokens"],
                attrs["gen_ai.usage.input_tokens"]
                + attrs["gen_ai.usage.output_tokens"])
            self.assertTrue(attrs["gen_ai.usage.estimated"])
        self.assertEqual(
            roots[0]["attributes"]["gen_ai.usage.input_tokens"],
            report.totals["input_tokens"])
        # conversation id propagates to child spans
        self.assertTrue(all(
            s["attributes"].get("gen_ai.conversation.id")
            == report.conversation_id for s in chats + tools))
        # homepage fetched once, then served from cache
        self.assertGreaterEqual(report.cache_hits, 1)

    def test_naive_mode_wastes_tool_calls_and_tokens(self):
        fixed = run_agent(self.base, mode="fixed", model=LocalPlanner())
        naive = run_agent(self.base, mode="naive", model=LocalPlanner())
        self.assertGreater(naive.tool_calls, fixed.tool_calls)
        self.assertGreater(naive.totals["input_tokens"],
                           fixed.totals["input_tokens"] * 2)
        # same findings either way — the waste bought nothing
        self.assertEqual([f["title"] for f in naive.findings],
                         [f["title"] for f in fixed.findings])

    def test_broken_tool_call_is_marked_error(self):
        report = run_agent("http://127.0.0.1:9", mode="fixed",
                           model=LocalPlanner())
        self.assertEqual(report.findings[0]["severity"], "error")
        tools = self.spans_by_op("gen_ai.execute_tool")
        errored = [t for t in tools if t.get("status") == "error"]
        self.assertTrue(errored, "failed tool spans must be marked error")
        self.assertTrue(all(
            t["attributes"].get("error.type") == "tool_fetch_failed"
            for t in errored))

    def test_clean_site_has_no_medium_findings(self):
        ev = {
            "fetch_homepage": {"error": None, "generator_meta": None,
                               "x_powered_by": None},
            "check_security_headers": {"missing": []},
            "check_users_endpoint": {"publicly_listed": False},
            "check_xmlrpc": {"enabled": False},
            "check_readme": {"status": 404},
        }
        findings = build_findings(ev, "https://example.test")
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], "info")


if __name__ == "__main__":
    unittest.main()
