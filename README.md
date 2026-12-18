# WP Surface Check Agent — traced with Sentry Agent Tracing

A small AI agent that passively checks the public surface of a WordPress
site **you own or are authorised to test**, instrumented end-to-end with
[Sentry Agent Tracing](https://docs.sentry.io/product/agents/) using manual
`gen_ai.*` spans (`sentry-sdk` 3.1.0, Python 3.12).

Built for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)
(DEV / MLH). The DEV submission draft is in [`DEV-POST.md`](DEV-POST.md).

## What the agent does

Two model turns (plan → analyse) around seven passive tools. Every tool is
a plain GET; the agent never logs in, brute-forces, or exploits anything,
and it stores only status codes, headers, and tiny evidence snippets.

| Tool | Checks |
|---|---|
| `fetch_homepage` | status, `Server` / `X-Powered-By`, generator meta (version leak) |
| `check_security_headers` | HSTS, CSP, X-Content-Type-Options, X-Frame-Options, Referrer-Policy, Permissions-Policy |
| `check_wp_json` | REST index reachable, site name |
| `check_users_endpoint` | `/wp-json/wp/v2/users` status only (user list is **not** stored) |
| `check_xmlrpc` | `xmlrpc.php` enabled |
| `check_readme` | `readme.html` readable + version inside |
| `check_robots` | `robots.txt` presence |

Findings are decided by deterministic rules from the evidence (severity +
concrete fix); the model plans the run and narrates the analysis.

## How it is traced

| Span | `sentry.op` | Key attributes |
|---|---|---|
| `invoke_agent WP Surface Check` | `gen_ai.invoke_agent` | `gen_ai.agent.name`, total `gen_ai.usage.*_tokens`, `wp_check.tool_calls`, `wp_check.cache_hits`, `wp_check.findings` |
| `chat <model>` | `gen_ai.chat` | `gen_ai.request.model`, `gen_ai.input.messages`, `gen_ai.output.messages`, `gen_ai.usage.input_tokens` / `output_tokens` / `total_tokens` |
| `execute_tool <tool>` | `gen_ai.execute_tool` | `gen_ai.tool.name`, `gen_ai.tool.call.id`, `gen_ai.tool.call.arguments`, `gen_ai.tool.call.result`; failed fetches set span status `error` + `error.type=tool_fetch_failed` |

A conversation id (`wp-check-<id>`) is set via
`sentry_sdk.ai.set_conversation_id(...)`, so runs appear in Sentry's
Conversations view as well as Dashboards → AI Agents and Explore → Traces.

SDK 3.x notes that bit during development:

- `send_default_pii` no longer exists — passing it raises `TypeError`.
  Prompt/output capture is now `data_collection={"gen_ai": {"inputs": True, "outputs": True}}`.
- `start_span()` takes `name=` + `attributes={...}`; the operation goes in
  the `sentry.op` attribute (constants in `sentry_sdk.consts.OP`).
- `default_integrations=False` keeps manual spans from being double-counted
  by auto-instrumentation and keeps `http.client` spans out of the waterfall.

## Quick start (offline demo, zero keys)

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# terminal 1: a fake WordPress site with classic surface issues
.venv/bin/python examples/demo_server.py

# terminal 2: run the agent against it
.venv/bin/python -m wp_surface_agent.agent http://127.0.0.1:8765
```

Without `SENTRY_DSN` the spans are created locally and dropped; without a
model API key the agent uses a deterministic offline planner
(`local-rule-planner-v1`) whose token counts are chars/4 **estimates**,
flagged `gen_ai.usage.estimated=true` on the span. Nothing is faked as
provider-reported usage.

## Send real traces to Sentry

1. Create a free Sentry account (Developer plan includes Agent Tracing),
   create a **Python** project, copy its DSN.
2. Export it — never commit it:

   ```bash
   export SENTRY_DSN="https://<key>@<org>.ingest.sentry.io/<project>"
   # optional real model (real token counts):
   export GEMINI_API_KEY="..."        # or OPENAI_API_KEY (+ OPENAI_MODEL / OPENAI_BASE_URL)
   ```

3. Generate the before/after/broken traces used in the post:

   ```bash
   bash examples/run_demo_traces.sh
   ```

4. In Sentry: **Dashboards → AI Agents** (Overview / Models / Tools),
   **Explore → Traces** for the waterfall, **Conversations** for the
   multi-turn view.

## The bug the traces caught: naive vs fixed mode

`--mode naive` reproduces v1: every check re-fetched the homepage and the
full homepage HTML was pasted into the model context. `--mode fixed`
(default) caches GETs per URL and sends only truncated structured evidence.

Measured locally against the demo site (offline planner, estimated tokens —
see `runs/` from a local run; regenerate with the commands above):

| Mode | Tool calls | Cache hits | Input tokens (est.) | Findings |
|---|---|---|---|---|
| naive | 14 | 0 | 2,320 | 11 |
| fixed | 7 | 1 | 358 | 11 |

Same 11 findings, half the tool calls, ~6.5× fewer input tokens. The waste
bought nothing — and it was invisible until each tool call and model call
had its own span.

## Checking a real site

```bash
.venv/bin/python -m wp_surface_agent.agent https://your-site.example --i-own-this-site
```

Non-localhost targets require `--i-own-this-site`. Only run this against
sites you own or are authorised to test.

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Four offline tests: findings + span shape (root/chat/tool ops, token
totals, conversation id propagation, cache hit), naive-vs-fixed waste,
broken-tool-call spans marked `error`, and a clean-site fixture.

## Layout

```
wp_surface_agent/agent.py   agent loop, tools, model backends, tracing, CLI
examples/demo_server.py     fake WordPress site for the offline demo
examples/run_demo_traces.sh naive + fixed + broken trace generator
tests/test_agent.py         offline tests with captured spans
DEV-POST.md                 DEV submission draft (fill TODO placeholders)
SUBMISSION-CHECKLIST.md     step-by-step submission checklist (Vietnamese)
```

## Safety / scope

Passive surface checks only: no login attempts, no exploitation, no user
data stored (the users endpoint is checked by status code only). Secrets
come from environment variables only — see `.env.example`. No real DSN or
API key is in this repo.
