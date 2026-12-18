---
title: "My WordPress-check agent fetched the homepage 8 times per run. Sentry Agent Tracing showed me the waste."
published: false
tags: devchallenge, sentrychallenge
---


*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)*

## What I Built

**WP Surface Check Agent** — a small Python agent that passively checks the
public surface of a WordPress site you own: missing security headers,
version leaks (generator meta, `readme.html`), `xmlrpc.php`, the REST index,
and whether `/wp-json/wp/v2/users` publicly lists users (status code only —
it never stores the user list). Every tool is a plain GET. No logins, no
brute force, no exploitation: this is the checklist I run on my own sites,
turned into an agent.

The loop is two model turns around seven tools:

1. **Plan** — the model receives the tool list and returns which checks to run.
2. **Tools** — `fetch_homepage`, `check_security_headers`, `check_wp_json`,
   `check_users_endpoint`, `check_xmlrpc`, `check_readme`, `check_robots`.
3. **Analyse** — the model gets the structured tool evidence and summarises
   findings. Severity and fixes are decided by deterministic rules from the
   evidence, so the report is reproducible; the model plans and narrates.

The harness is hand-rolled Python (no framework) on `sentry-sdk` 3.1.0. The
model backend is pluggable: Gemini (`GEMINI_API_KEY`) or any
OpenAI-compatible endpoint (`OPENAI_API_KEY`), with real provider-reported
token usage. With no key it falls back to a deterministic offline planner
(`local-rule-planner-v1`) so the demo and tests run anywhere — its token
counts are chars/4 estimates and are flagged `gen_ai.usage.estimated=true`
on the span, never passed off as provider numbers. A bundled fake
WordPress site (`examples/demo_server.py`) with the classic surface issues
makes the whole thing runnable offline.

## Demo

Clone the repo and run `bash examples/run_demo_traces.sh` with your own
`SENTRY_DSN` set — it generates the naive, fixed, and broken-tool traces
below against the bundled fake WordPress site, no keys needed.

## Code

https://github.com/nhat-agent-ops/wp-surface-check-agent-sentry

## How I Traced My Agent with Sentry

Manual instrumentation, because a hand-rolled loop has no framework for
Sentry to auto-instrument. One env var turns it on:

```python
import os
import sentry_sdk
from sentry_sdk import ai as sentry_ai
from sentry_sdk.consts import OP

sentry_sdk.init(
    dsn=os.environ.get("SENTRY_DSN"),
    traces_sample_rate=1.0,
    # sentry-sdk 3.x: send_default_pii is gone (it raises TypeError);
    # data_collection is the opt-in for gen_ai input/output capture.
    data_collection={"gen_ai": {"inputs": True, "outputs": True}},
    # Manual spans only — no auto-instrumentation double-counting model
    # calls, no http.client spans drowning the waterfall.
    default_integrations=False,
)
```

Each layer of the loop gets its own span, following the `gen_ai.*`
conventions:

- **Agent run**: root span `invoke_agent WP Surface Check`
  (`sentry.op = gen_ai.invoke_agent`, `gen_ai.agent.name`), carrying the
  run's total `gen_ai.usage.input_tokens` / `output_tokens`, plus
  `wp_check.tool_calls`, `wp_check.cache_hits`, and `wp_check.findings`.
- **Model calls**: `chat <model>` (`gen_ai.chat`) with
  `gen_ai.request.model`, `gen_ai.input.messages` /
  `gen_ai.output.messages` in the `{role, parts}` format, and
  `gen_ai.usage.input_tokens` / `output_tokens` / `total_tokens` straight
  from the provider's usage field (or flagged estimates offline).
- **Tool calls**: `execute_tool <tool>` (`gen_ai.execute_tool`) with
  `gen_ai.tool.name`, `gen_ai.tool.call.id`,
  `gen_ai.tool.call.arguments`, and `gen_ai.tool.call.result` (truncated
  evidence). A failed fetch sets the span status to `error` and
  `error.type=tool_fetch_failed` instead of silently looking like a clean
  check.

`sentry_sdk.new_trace()` gives each run its own trace, and
`sentry_ai.set_conversation_id("wp-check-<id>")` makes the two-turn run
show up in the Conversations view. In Sentry I look at **Dashboards → AI
Agents** (Overview / Models / Tools) for aggregates, the **AI Spans** view
of a trace for the waterfall, and **Conversations** for the turn-by-turn
replay.

![Trace evidence: naive vs fixed vs broken runs](https://raw.githubusercontent.com/nhat-agent-ops/wp-surface-check-agent-sentry/main/docs/traces-evidence.png)

## What the Traces Showed

### 1. How the agent performs

A fixed-mode run against the demo site is 2 model calls and 7 tool calls.
Locally (offline planner, estimated tokens) that is **358 input / 47
output tokens** and ~36 ms of tool time — the checks are plain GETs, so
latency is dominated by the model turns, which is exactly what the
`gen_ai.chat` spans separate from the `execute_tool` spans in the
waterfall.

![Trace evidence: naive vs fixed vs broken runs](https://raw.githubusercontent.com/nhat-agent-ops/wp-surface-check-agent-sentry/main/docs/traces-evidence.png)

### 2. What went wrong

The first version worked and produced correct findings — and was quietly
wasteful in two ways I could not see from the output:

- **Duplicate tool calls.** Every check fetched what it needed
  independently, so the homepage was fetched again and again: 14 tool
  calls for 7 checks.
- **Wasted input tokens.** The analyse turn pasted the *full homepage
  HTML* into the model context "for completeness", on top of the
  structured evidence the findings actually came from.

I kept that version behind `--mode naive` so the before/after is
reproducible, and the trace makes both problems obvious at a glance: a
waterfall full of repeated `execute_tool fetch_homepage` spans, and a
second `chat` span whose input tokens dwarf the first.

![Trace evidence: naive vs fixed vs broken runs](https://raw.githubusercontent.com/nhat-agent-ops/wp-surface-check-agent-sentry/main/docs/traces-evidence.png)

### 3. How I fixed it

- Cache GETs per URL inside the run (`check_security_headers` reuses the
  homepage fetch; the root span reports `wp_check.cache_hits`).
- Send the model only truncated, structured tool evidence — the same
  evidence the deterministic findings rules use. The raw HTML never enters
  the context.

Same demo site, same 11 findings:

| Mode | Tool calls | Cache hits | Input tokens (est., offline planner) | Findings |
|---|---|---|---|---|
| naive | 14 | 0 | 2,320 | 11 |
| fixed | 7 | 1 | 358 | 11 |

Half the tool calls and ~6.5× fewer input tokens, for identical output.
With a real model that input-token gap is the bill; the traces turned a
vague "the agent feels heavy" into two numbers I could drive down.

![Trace evidence: naive vs fixed vs broken runs](https://raw.githubusercontent.com/nhat-agent-ops/wp-surface-check-agent-sentry/main/docs/traces-evidence.png)

## Traces and Screenshots

![Trace evidence: naive vs fixed vs broken runs](https://raw.githubusercontent.com/nhat-agent-ops/wp-surface-check-agent-sentry/main/docs/traces-evidence.png)

![Trace evidence: naive vs fixed vs broken runs](https://raw.githubusercontent.com/nhat-agent-ops/wp-surface-check-agent-sentry/main/docs/traces-evidence.png)

Trace IDs from the real runs above (sent to my Sentry project on
2026-12-18; look them up in Explore → Traces):

- naive: `539159059e2e402185a97ba2a5e8c7f7` (conversation `wp-check-1bb3407973b4`)
- fixed: `6231ca9133dc4b0090ea64034a27b02f` (conversation `wp-check-07196e51e704`)
- broken tool call: `34368991876e4da78edf0c9ec707e3a5` (conversation `wp-check-c33ae89cb773`)

## Bonus

- **Broken tool calls**: pointing the agent at an unreachable target used
  to produce a report that looked like "no findings". Now every failed
  fetch is an `error` span with `error.type=tool_fetch_failed`, the root
  span still closes with totals, and the report says "Homepage
  unreachable" — findable in Sentry by filtering `gen_ai.execute_tool`
  spans with error status. There is a unit test that captures the spans
  and asserts the error marking.
- **Wasted tokens**: the naive/fixed pair above — 2,320 → 358 estimated
  input tokens for identical findings, found by comparing the two `chat`
  spans' `gen_ai.usage.input_tokens`.
- **Conversations**: each run sets a conversation id, so the plan turn,
  tool calls, and analyse turn replay as one conversation instead of
  disconnected spans.
- **SDK 3.x gotcha worth knowing**: `send_default_pii=True` raises
  `TypeError: Unknown option` in sentry-sdk 3.x. The replacement is
  `data_collection={"gen_ai": {"inputs": True, "outputs": True}}`. And
  with manual spans, `default_integrations=False` is what stops
  auto-instrumentation from double-counting your model calls.
