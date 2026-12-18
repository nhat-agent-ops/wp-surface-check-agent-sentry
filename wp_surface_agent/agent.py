"""WP Surface Check Agent.

A small AI agent that passively checks the public surface of a WordPress
site *you own or are authorised to test*: security headers, version
exposure (generator meta / readme.html), xmlrpc.php, the REST index and
the public users endpoint status, and robots.txt. It never logs in, never
brute-forces, and never exploits anything — every tool is a plain GET and
only status codes / headers / tiny evidence snippets are kept.

The whole run is instrumented with Sentry Agent Tracing using manual
``gen_ai.*`` spans (sentry-sdk 3.x):

* ``invoke_agent WP Surface Check``  (gen_ai.invoke_agent) — root span
* ``chat <model>``                   (gen_ai.chat)         — model calls,
  with gen_ai.usage.input_tokens / output_tokens / total_tokens
* ``execute_tool <tool>``            (gen_ai.execute_tool) — tool calls,
  with gen_ai.tool.call.arguments / gen_ai.tool.call.result

A conversation id is set so multi-turn runs show up in Sentry's
Conversations view.

Model backends (first match wins):
  1. GEMINI_API_KEY  -> Gemini generateContent REST API (real usage counts)
  2. OPENAI_API_KEY  -> OpenAI-compatible chat completions (real usage)
  3. otherwise       -> deterministic offline "local-rule-planner-v1".
     Token counts are then *estimates* (chars/4) and are flagged with
     ``gen_ai.usage.estimated=true`` on the span. This keeps the demo and
     the tests runnable with zero keys, and the estimate is never passed
     off as a provider-reported count.

Modes:
  --mode fixed (default): homepage fetched once and cached, tool evidence
      truncated before it goes into the model context.
  --mode naive: reproduces the first version's waste — every check
      re-fetches the homepage and the full HTML is pasted into the model
      context on every turn. Same findings, far more tool calls and
      input tokens. This is the before/after pair the traces compare.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urlparse

import sentry_sdk
from sentry_sdk import ai as sentry_ai
from sentry_sdk.consts import OP

AGENT_NAME = "WP Surface Check"
USER_AGENT = "wp-surface-check-agent/0.1 (+passive check of own site)"
MAX_EVIDENCE_CHARS = 600
SECURITY_HEADERS = [
    "strict-transport-security",
    "content-security-policy",
    "x-content-type-options",
    "x-frame-options",
    "referrer-policy",
    "permissions-policy",
]


# --------------------------------------------------------------------------
# Sentry setup
# --------------------------------------------------------------------------

def init_sentry(dsn: str | None = None, before_send_span: Callable | None = None) -> bool:
    """Initialise Sentry from SENTRY_DSN. Returns True if a DSN was set.

    With no DSN the SDK still creates spans locally (they are dropped by
    the transport), so the agent and tests run offline with zero config.
    """
    dsn = dsn if dsn is not None else os.environ.get("SENTRY_DSN") or None
    kwargs: dict[str, Any] = dict(
        dsn=dsn,
        traces_sample_rate=1.0,
        environment=os.environ.get("SENTRY_ENVIRONMENT", "development"),
        release="wp-surface-check-agent@0.1.0",
        # sentry-sdk 3.x: send_default_pii is gone; data_collection is the
        # opt-in for prompt/output capture on gen_ai spans.
        data_collection={"gen_ai": {"inputs": True, "outputs": True}},
        # Manual spans only: no auto-instrumentation double-counting model
        # calls, and no surprise http.client spans drowning the waterfall.
        default_integrations=False,
    )
    if before_send_span is not None:
        kwargs["before_send_span"] = before_send_span
    sentry_sdk.init(**kwargs)
    return dsn is not None


# --------------------------------------------------------------------------
# HTTP tool layer (passive GETs only)
# --------------------------------------------------------------------------

@dataclass
class FetchResult:
    url: str
    status: int | None
    headers: dict[str, str]
    body: str
    error: str | None = None
    elapsed_ms: float = 0.0


def http_get(url: str, timeout: float = 10.0) -> FetchResult:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method="GET")
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(512_000).decode("utf-8", errors="replace")
            return FetchResult(
                url=url,
                status=resp.status,
                headers={k.lower(): v for k, v in resp.headers.items()},
                body=body,
                elapsed_ms=(time.perf_counter() - start) * 1000,
            )
    except urllib.error.HTTPError as e:  # 4xx/5xx is evidence, not a crash
        body = e.read(512_000).decode("utf-8", errors="replace") if e.fp else ""
        return FetchResult(
            url=url,
            status=e.code,
            headers={k.lower(): v for k, v in (e.headers or {}).items()},
            body=body,
            elapsed_ms=(time.perf_counter() - start) * 1000,
        )
    except Exception as e:  # DNS, TLS, timeout -> broken tool call
        return FetchResult(
            url=url,
            status=None,
            headers={},
            body="",
            error=f"{type(e).__name__}: {e}",
            elapsed_ms=(time.perf_counter() - start) * 1000,
        )


class ToolBox:
    """The agent's tools. In fixed mode GETs are cached per URL; in naive
    mode every tool re-fetches, which is exactly the waste the traces
    exposed in v1."""

    def __init__(self, base_url: str, mode: str = "fixed"):
        self.base = base_url.rstrip("/")
        self.mode = mode
        self._cache: dict[str, FetchResult] = {}
        self.tool_calls = 0
        self.cache_hits = 0

    def _get(self, path: str) -> FetchResult:
        url = self.base + path
        if self.mode == "fixed" and url in self._cache:
            self.cache_hits += 1
            return self._cache[url]
        result = http_get(url)
        self._cache[url] = result
        return result

    # -- individual tools: each returns small, structured evidence -------
    def fetch_homepage(self) -> dict[str, Any]:
        r = self._get("/")
        gen = re.search(
            r'<meta[^>]+name=["\']generator["\'][^>]+content=["\']([^"\']+)',
            r.body, re.I,
        )
        return {
            "status": r.status, "error": r.error, "elapsed_ms": round(r.elapsed_ms, 1),
            "server": r.headers.get("server"), "x_powered_by": r.headers.get("x-powered-by"),
            "generator_meta": gen.group(1) if gen else None,
            "html_bytes": len(r.body.encode()),
            "_html": r.body,  # internal: naive mode pastes this into context
        }

    def check_security_headers(self) -> dict[str, Any]:
        r = self._get("/")
        present = {h: r.headers[h] for h in SECURITY_HEADERS if h in r.headers}
        return {
            "status": r.status, "error": r.error,
            "present": sorted(present),
            "missing": [h for h in SECURITY_HEADERS if h not in r.headers],
        }

    def check_wp_json(self) -> dict[str, Any]:
        r = self._get("/wp-json/")
        name = None
        if r.status == 200:
            try:
                name = json.loads(r.body).get("name")
            except Exception:
                pass
        return {"status": r.status, "error": r.error, "site_name": name}

    def check_users_endpoint(self) -> dict[str, Any]:
        # Status only. We deliberately do not store the user list.
        r = self._get("/wp-json/wp/v2/users")
        return {"status": r.status, "error": r.error,
                "publicly_listed": r.status == 200}

    def check_xmlrpc(self) -> dict[str, Any]:
        r = self._get("/xmlrpc.php")
        return {"status": r.status, "error": r.error,
                "enabled": r.status == 200 and "XML-RPC" in r.body}

    def check_readme(self) -> dict[str, Any]:
        r = self._get("/readme.html")
        version = None
        if r.status == 200:
            m = re.search(r"Version\s+([0-9]+\.[0-9]+(?:\.[0-9]+)?)", r.body)
            version = m.group(1) if m else None
        return {"status": r.status, "error": r.error, "exposed_version": version}

    def check_robots(self) -> dict[str, Any]:
        r = self._get("/robots.txt")
        return {"status": r.status, "error": r.error,
                "disallow_lines": r.body.count("Disallow:") if r.status == 200 else 0}

    TOOLS = (
        "fetch_homepage", "check_security_headers", "check_wp_json",
        "check_users_endpoint", "check_xmlrpc", "check_readme", "check_robots",
    )

    def run_tool(self, name: str) -> dict[str, Any]:
        """Run one tool inside a gen_ai.execute_tool span."""
        self.tool_calls += 1
        call_id = f"call_{uuid.uuid4().hex[:12]}"
        with sentry_sdk.start_span(
            name=f"execute_tool {name}",
            attributes={
                "sentry.op": OP.GEN_AI_EXECUTE_TOOL,
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.tool.name": name,
                "gen_ai.tool.call.id": call_id,
                "gen_ai.tool.call.arguments": json.dumps({"base_url": self.base}),
            },
        ) as span:
            result = getattr(self, name)()
            public = {k: v for k, v in result.items() if not k.startswith("_")}
            span.set_attribute(
                "gen_ai.tool.call.result",
                json.dumps(public)[:MAX_EVIDENCE_CHARS],
            )
            if result.get("error"):
                # Broken tool call: mark the span so it is findable in
                # Sentry instead of silently looking like a clean check.
                span.status = "error"
                span.set_attribute("error.type", "tool_fetch_failed")
            return result


# --------------------------------------------------------------------------
# Model layer
# --------------------------------------------------------------------------

@dataclass
class ModelReply:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    estimated: bool = False


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


class LocalPlanner:
    """Deterministic offline planner. Not an LLM — it exists so the demo
    and tests run with no key. Token counts are chars/4 estimates and are
    flagged as such on the span."""

    model = "local-rule-planner-v1"

    def complete(self, system: str, user: str) -> ModelReply:
        if "PLAN" in user:
            text = json.dumps({"plan": list(ToolBox.TOOLS)})
        else:
            text = "Analysis drafted from tool evidence (see findings)."
        return ModelReply(
            text=text, model=self.model,
            input_tokens=_estimate_tokens(system + user),
            output_tokens=_estimate_tokens(text),
            estimated=True,
        )


class GeminiModel:
    def __init__(self):
        self.key = os.environ["GEMINI_API_KEY"]
        self.model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")

    def complete(self, system: str, user: str) -> ModelReply:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent"
        )
        payload = json.dumps({
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"parts": [{"text": user}]}],
        }).encode()
        req = urllib.request.Request(
            url, data=payload, method="POST",
            headers={"Content-Type": "application/json", "x-goog-api-key": self.key},
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode())
        text = "".join(
            p.get("text", "")
            for p in data["candidates"][0]["content"]["parts"]
        )
        usage = data.get("usageMetadata", {})
        return ModelReply(
            text=text, model=self.model,
            input_tokens=usage.get("promptTokenCount", 0),
            output_tokens=usage.get("candidatesTokenCount", 0),
        )


class OpenAICompatibleModel:
    def __init__(self):
        self.key = os.environ["OPENAI_API_KEY"]
        self.model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
        self.base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")

    def complete(self, system: str, user: str) -> ModelReply:
        payload = json.dumps({
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }).encode()
        req = urllib.request.Request(
            f"{self.base}/chat/completions", data=payload, method="POST",
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {self.key}"},
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode())
        usage = data.get("usage", {})
        return ModelReply(
            text=data["choices"][0]["message"]["content"], model=self.model,
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
        )


def pick_model() -> Any:
    if os.environ.get("GEMINI_API_KEY"):
        return GeminiModel()
    if os.environ.get("OPENAI_API_KEY"):
        return OpenAICompatibleModel()
    return LocalPlanner()


SYSTEM_PROMPT = (
    "You are a passive WordPress surface-check agent. You only use the "
    "evidence from your tools, you never suggest exploiting anything, and "
    "you report findings with severity and a concrete fix."
)


def model_call(model: Any, user_prompt: str, totals: dict[str, int]) -> ModelReply:
    """One model call inside a gen_ai.chat span, with token usage."""
    with sentry_sdk.start_span(
        name=f"chat {model.model}",
        attributes={
            "sentry.op": OP.GEN_AI_CHAT,
            "gen_ai.operation.name": "chat",
            "gen_ai.request.model": model.model,
            "gen_ai.input.messages": json.dumps([
                {"role": "system", "parts": [{"type": "text", "content": SYSTEM_PROMPT}]},
                {"role": "user", "parts": [{"type": "text", "content": user_prompt[:4000]}]},
            ]),
        },
    ) as span:
        try:
            reply = model.complete(SYSTEM_PROMPT, user_prompt)
        except Exception as e:
            span.status = "error"
            span.set_attribute("error.type", type(e).__name__)
            raise
        span.set_attribute("gen_ai.usage.input_tokens", reply.input_tokens)
        span.set_attribute("gen_ai.usage.output_tokens", reply.output_tokens)
        span.set_attribute(
            "gen_ai.usage.total_tokens", reply.input_tokens + reply.output_tokens
        )
        if reply.estimated:
            span.set_attribute("gen_ai.usage.estimated", True)
        span.set_attribute("gen_ai.output.messages", json.dumps([
            {"role": "assistant",
             "parts": [{"type": "text", "content": reply.text[:2000]}]},
        ]))
        totals["input_tokens"] += reply.input_tokens
        totals["output_tokens"] += reply.output_tokens
        totals["model_calls"] += 1
        return reply


# --------------------------------------------------------------------------
# Findings (deterministic, from evidence — the model narrates, rules decide)
# --------------------------------------------------------------------------

def build_findings(ev: dict[str, dict[str, Any]], base_url: str) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []

    def add(sev: str, title: str, evidence: str, fix: str):
        findings.append({"severity": sev, "title": title,
                         "evidence": evidence, "fix": fix})

    home = ev.get("fetch_homepage", {})
    if home.get("error"):
        add("error", "Homepage unreachable", str(home["error"]),
            "Check DNS/TLS/hosting before anything else.")
        return findings
    if home.get("generator_meta"):
        add("low", "WordPress version exposed in generator meta",
            home["generator_meta"],
            "Remove the generator tag (theme/plugin) — it hands attackers "
            "an exact version to match against known CVEs.")
    if home.get("x_powered_by"):
        add("low", "X-Powered-By header exposed", home["x_powered_by"],
            "Disable expose_php / strip the header at the server.")

    headers = ev.get("check_security_headers", {})
    for h in headers.get("missing", []):
        sev = "medium" if h in ("strict-transport-security",
                                "content-security-policy") else "low"
        add(sev, f"Missing security header: {h}", "not present on /",
            f"Add {h} at the web server or via a headers plugin.")

    if ev.get("check_users_endpoint", {}).get("publicly_listed"):
        add("medium", "REST users endpoint publicly lists users",
            "GET /wp-json/wp/v2/users -> 200",
            "Restrict the users endpoint to authenticated requests so "
            "usernames are not enumerable.")
    if ev.get("check_xmlrpc", {}).get("enabled"):
        add("medium", "xmlrpc.php enabled", "GET /xmlrpc.php -> 200",
            "Disable XML-RPC if unused; it is a classic brute-force / "
            "amplification surface.")
    readme = ev.get("check_readme", {})
    if readme.get("status") == 200:
        add("low", "readme.html publicly readable",
            f"version in file: {readme.get('exposed_version')}",
            "Block /readme.html at the server; it discloses the version.")
    host = urlparse(base_url).hostname or ""
    if base_url.startswith("http://") and host not in ("127.0.0.1", "localhost", "::1"):
        add("high", "Site served over plain HTTP", base_url,
            "Force HTTPS and add HSTS.")
    if not findings:
        add("info", "No surface issues found by passive checks",
            "headers present, no version leak, xmlrpc/users/readme closed",
            "Keep WordPress, themes and plugins updated.")
    order = {"high": 0, "error": 0, "medium": 1, "low": 2, "info": 3}
    return sorted(findings, key=lambda f: order.get(f["severity"], 9))


# --------------------------------------------------------------------------
# Agent loop
# --------------------------------------------------------------------------

@dataclass
class RunReport:
    base_url: str
    mode: str
    model: str
    conversation_id: str
    findings: list[dict[str, str]]
    evidence: dict[str, Any]
    totals: dict[str, int]
    tool_calls: int
    cache_hits: int
    duration_ms: float
    sentry_dsn_configured: bool
    trace_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}


def run_agent(base_url: str, mode: str = "fixed", model: Any | None = None,
              conversation_id: str | None = None) -> RunReport:
    model = model or pick_model()
    conversation_id = conversation_id or f"wp-check-{uuid.uuid4().hex[:12]}"
    tools = ToolBox(base_url, mode=mode)
    totals = {"input_tokens": 0, "output_tokens": 0, "model_calls": 0}
    start = time.perf_counter()

    sentry_sdk.new_trace()
    sentry_ai.set_conversation_id(conversation_id)
    trace_id = None
    with sentry_sdk.start_span(
        name=f"invoke_agent {AGENT_NAME}",
        attributes={
            "sentry.op": OP.GEN_AI_INVOKE_AGENT,
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.agent.name": AGENT_NAME,
            "gen_ai.request.model": model.model,
            "wp_check.base_url": base_url,
            "wp_check.mode": mode,
        },
    ) as root:
        trace_id = root.trace_id

        # Turn 1 — plan.
        plan_reply = model_call(
            model,
            f"PLAN: list the passive checks to run against {base_url}. "
            f"Available tools: {', '.join(ToolBox.TOOLS)}",
            totals,
        )
        planned = list(ToolBox.TOOLS)
        try:
            parsed = json.loads(plan_reply.text)
            names = [n for n in parsed.get("plan", []) if n in ToolBox.TOOLS]
            if names:
                planned = names
        except Exception:
            pass  # fall back to the full tool list

        # Tool calls.
        evidence: dict[str, dict[str, Any]] = {}
        for name in planned:
            evidence[name] = tools.run_tool(name)
        # Naive mode also re-ran the homepage fetch inside every check in
        # v1; reproduce that duplicate work so the trace shows it.
        if mode == "naive":
            for _ in planned:
                tools.run_tool("fetch_homepage")

        findings = build_findings(evidence, base_url)

        # Turn 2 — analyse. Naive mode pastes the full homepage HTML into
        # the context; fixed mode sends only truncated structured evidence.
        public_evidence = {
            k: {kk: vv for kk, vv in v.items() if not kk.startswith("_")}
            for k, v in evidence.items()
        }
        context = json.dumps(public_evidence)
        if mode == "naive":
            context += "\nFULL HOMEPAGE HTML:\n" + evidence.get(
                "fetch_homepage", {}).get("_html", "")
        model_call(
            model,
            "ANALYSE this tool evidence and summarise the findings with "
            f"fixes:\n{context}",
            totals,
        )

        root.set_attribute("gen_ai.usage.input_tokens", totals["input_tokens"])
        root.set_attribute("gen_ai.usage.output_tokens", totals["output_tokens"])
        root.set_attribute(
            "gen_ai.usage.total_tokens",
            totals["input_tokens"] + totals["output_tokens"],
        )
        root.set_attribute("wp_check.tool_calls", tools.tool_calls)
        root.set_attribute("wp_check.cache_hits", tools.cache_hits)
        root.set_attribute("wp_check.findings", len(findings))

    return RunReport(
        base_url=base_url, mode=mode, model=model.model,
        conversation_id=conversation_id, findings=findings,
        evidence={k: {kk: vv for kk, vv in v.items() if not kk.startswith("_")}
                  for k, v in evidence.items()},
        totals=totals, tool_calls=tools.tool_calls,
        cache_hits=tools.cache_hits,
        duration_ms=round((time.perf_counter() - start) * 1000, 1),
        sentry_dsn_configured=bool(os.environ.get("SENTRY_DSN")),
        trace_id=trace_id,
    )


def render_markdown(report: RunReport) -> str:
    lines = [
        f"# WP Surface Check — {report.base_url}",
        "",
        f"- Mode: `{report.mode}` · Model: `{report.model}` · "
        f"Duration: {report.duration_ms} ms",
        f"- Model calls: {report.totals['model_calls']} · "
        f"Tool calls: {report.tool_calls} (cache hits: {report.cache_hits})",
        f"- Tokens: {report.totals['input_tokens']} in / "
        f"{report.totals['output_tokens']} out",
        f"- Conversation: `{report.conversation_id}` · "
        f"Trace: `{report.trace_id}`",
        "",
        "## Findings",
        "",
    ]
    for f in report.findings:
        lines += [
            f"### [{f['severity'].upper()}] {f['title']}",
            f"- Evidence: {f['evidence']}",
            f"- Fix: {f['fix']}",
            "",
        ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Passive WordPress surface-check agent with Sentry tracing. "
                    "Only run it against sites you own or may test.")
    parser.add_argument("url", help="Base URL, e.g. http://127.0.0.1:8765")
    parser.add_argument("--mode", choices=["fixed", "naive"], default="fixed")
    parser.add_argument("--i-own-this-site", action="store_true",
                        help="Required for non-localhost targets.")
    parser.add_argument("--json", action="store_true", help="Print JSON report.")
    parser.add_argument("--out", help="Also write the markdown report here.")
    args = parser.parse_args(argv)

    host = urlparse(args.url).hostname or ""
    if host not in ("127.0.0.1", "localhost", "::1") and not args.i_own_this_site:
        print("Refusing: pass --i-own-this-site to confirm you own or are "
              "authorised to test this site.", file=sys.stderr)
        return 2

    dsn_set = init_sentry()
    report = run_agent(args.url, mode=args.mode)
    sentry_sdk.flush(timeout=5)

    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(render_markdown(report))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(render_markdown(report))
    if not dsn_set:
        print("\n(note: SENTRY_DSN not set — spans were created locally "
              "and dropped. Set SENTRY_DSN to send traces to Sentry.)",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
