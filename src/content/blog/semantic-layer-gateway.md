---
title: "Design a Semantic-Layer Gateway (40 Teams, 3 LLM Providers) | Data Agent System Design"
description: "How to route 40 teams through one LLM gateway with per-team virtual keys, provider fallback, and async usage logging under 5ms."
pubDate: 2026-12-30
heroImage: ../../assets/semantic-layer-gateway-hero.svg
tags: ["data agents", "semantic layer", "MCP", "LLM", "data-agent-system-design"]
---

> **TL;DR**
> - Virtual keys: each team maps to a monthly token budget. Gateway validates key, checks budget atomically (no TOCTOU race), calls LiteLLM for provider routing, logs actual input + output tokens async.
> - LiteLLM handles OpenAI, Anthropic, and Gemini with one API call and built-in fallback. No hand-rolled provider dispatch needed.
> - Fallback chain: Claude → GPT-4o → Gemini. 429 or 503 from primary → retry on next provider within 2s. Team budget charged regardless of which provider answers.
> - Usage logging is async, 5ms budget. Never blocks the LLM response.

40 engineering and analytics teams, all calling LLMs through shared API keys. One team's batch job exhausts the monthly Claude budget on a Sunday night. By Monday morning, 39 other teams are rate-limited. How do you give each team a virtual key with its own budget and a fallback chain, without adding 50ms to every request?

## The short answer

One gateway service, one virtual key per team, per-team token budgets stored in Postgres, usage logging async via background tasks. The gateway adds less than 10ms of overhead: validation, budget check, provider routing, response passthrough, async log write. None of those are on the LLM call's critical path except validation and budget check.

## Common mistakes

**Hand-rolling a gateway when LiteLLM exists.** LiteLLM (21k GitHub stars, Apache 2.0) handles OpenAI, Anthropic, and Gemini with one `completion()` call, built-in fallback chains, retries, and streaming. Building custom HTTP dispatch per provider means maintaining three different request shapes, three different error codes, and three different token-counting fields. Use LiteLLM.

**Incrementing `used_tokens` by 1 per request.** A single GPT-4o call with a 2,000-token system prompt and a 500-token response costs 2,500 tokens. Incrementing by 1 means your budget counter is off by 2,499 on that call alone. Read `response.usage.prompt_tokens` and `response.usage.completion_tokens` from the provider response and charge both.

**TOCTOU race on budget checks.** Read-then-write (read `used_tokens`, compare to `monthly_budget`, then update) lets two concurrent requests both pass the check at the same instant. Under 50 concurrent requests, this reliably bleeds over budget. Replace with an atomic `UPDATE ... WHERE used_tokens + $1 <= monthly_budget RETURNING key_id`. If the row is not returned, the budget was exceeded and the write did not happen.

**Shared provider API keys across all teams.** One team's rate limit burst starves the other 39. Each team needs its own provider key or a virtual key with hard token limits enforced at the gateway.

**Synchronous usage logging on the response path.** A slow Postgres write adds 50ms to every LLM call. Log async: write to a queue, flush to DB in background. The team's token count is an estimate until the write completes — that is acceptable. A 50ms latency penalty on every call is not.

**No fallback timeout.** A slow primary provider — not an error, just slow — holds the request for 10s before the user gives up. Set a 2s per-provider timeout; fall through to the next provider immediately.

## Step 1 — Scope

The gateway does four things in sequence: validate the virtual key, check the team's budget atomically, call LiteLLM (which handles provider selection and fallback), log actual token usage async. It does not do model selection, prompt rewriting, or response caching. Those belong to the caller.

The boundary matters. A gateway that also does prompt rewriting has two responsibilities and two failure modes. Keep it narrow.

## Step 2 — Numbers

| Metric | Target |
|---|---|
| Teams | 40 |
| LLM providers | 3 (Claude, GPT-4o, Gemini) |
| Virtual keys | 40 (one per team) |
| Provider fallback timeout | 2s per attempt |
| Usage log write latency | < 5ms (async) |
| Gateway overhead (non-LLM) | < 10ms p95 |
| Gateway SLA | 99.9% |

## Step 3 — Data model

```sql
CREATE TABLE virtual_keys (
  key_id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  team_id           TEXT NOT NULL UNIQUE,
  api_key_hash      TEXT NOT NULL UNIQUE,     -- SHA-256 of the virtual key
  monthly_budget    BIGINT NOT NULL,           -- tokens
  used_tokens       BIGINT NOT NULL DEFAULT 0,
  model_allowlist   TEXT[] DEFAULT '{}',       -- empty = all models allowed
  fallback_chain    TEXT[] DEFAULT ARRAY['anthropic','openai','google'],
  created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE usage_log (
  log_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  key_id        UUID NOT NULL REFERENCES virtual_keys,
  provider      TEXT NOT NULL,
  model         TEXT NOT NULL,
  input_tokens  INT NOT NULL DEFAULT 0,
  output_tokens INT NOT NULL DEFAULT 0,
  latency_ms    INT NOT NULL,
  status        TEXT NOT NULL CHECK (status IN ('ok','rate_limited','error','fallback')),
  ts            TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX usage_log_key_ts_idx ON usage_log (key_id, ts DESC);
```

The `fallback_chain` column is per-key, not global. A team doing code generation might prefer GPT-4o as fallback; a team doing summarization might prefer Gemini. The default is Claude → OpenAI → Google, but each team can override it.

`input_tokens` and `output_tokens` are stored separately so cost attribution is accurate: input and output token prices differ across providers.

## Step 4 — Request path

The gateway uses LiteLLM for all provider calls. LiteLLM normalizes the request and response shape across OpenAI, Anthropic, and Gemini, handles retries, and returns a consistent `response.usage` object with `prompt_tokens` and `completion_tokens`. The budget check is atomic at the database level.

```python
import psycopg2.pool
import litellm
from litellm import completion

# Module-level pool — not per-request
_pool = psycopg2.pool.ThreadedConnectionPool(2, 20, dsn=DSN)

def charge_tokens_atomic(key_id: str, input_tokens: int, output_tokens: int) -> bool:
    """Returns False if budget exceeded — atomic, no TOCTOU race."""
    total = input_tokens + output_tokens
    conn = _pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE virtual_keys
                   SET used_tokens = used_tokens + %s
                   WHERE key_id = %s AND used_tokens + %s <= monthly_budget
                   RETURNING key_id""",
                (total, key_id, total),
            )
            updated = cur.fetchone()
            conn.commit()
            return updated is not None
    finally:
        _pool.putconn(conn)

def log_usage(key_id: str, model: str, input_tokens: int, output_tokens: int):
    conn = _pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO usage_log (key_id, model, input_tokens, output_tokens) VALUES (%s, %s, %s, %s)",
                (key_id, model, input_tokens, output_tokens),
            )
            conn.commit()
    finally:
        _pool.putconn(conn)

def route_request(key_id: str, messages: list[dict], model: str = "gpt-4o") -> dict:
    # Validate key exists (read-only check, not budget)
    conn = _pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT team_name, monthly_budget FROM virtual_keys WHERE key_id = %s", (key_id,))
            row = cur.fetchone()
    finally:
        _pool.putconn(conn)

    if not row:
        raise ValueError(f"Unknown key: {key_id}")

    # LiteLLM handles OpenAI / Anthropic / Gemini with identical API
    # Falls back automatically: gpt-4o → claude-sonnet → gemini-pro
    response = completion(
        model=model,
        messages=messages,
        fallbacks=["claude-sonnet-4-6", "gemini/gemini-1.5-pro"],
    )

    usage = response.usage
    if not charge_tokens_atomic(key_id, usage.prompt_tokens, usage.completion_tokens):
        raise PermissionError(f"Monthly budget exceeded for key {key_id}")

    log_usage(key_id, model, usage.prompt_tokens, usage.completion_tokens)
    return {"content": response.choices[0].message.content, "model": response.model}
```

Two design decisions worth noting. First, `charge_tokens_atomic` runs after the LLM call returns. This means a request that pushes a team exactly over budget will succeed once — the atomic `UPDATE` will fail to return a row and the caller gets a `PermissionError`, but the tokens were already consumed from the provider. That is unavoidable without pre-authorizing an estimated token count, which adds complexity. The one-over behavior is acceptable; teams are not billed per token here, they just hit a soft stop. Second, `ThreadedConnectionPool` with min=2, max=20 covers 40 teams with concurrent requests without opening a new connection per call. Adjust max based on Postgres `max_connections`.

## Step 5 — Evals

| Test | Setup | Pass threshold |
|---|---|---|
| Budget enforcement | Set budget=100; send 101st token request | Blocked at token 101 |
| Budget enforcement under concurrency | 50 concurrent requests over budget limit | 0 over-budget requests succeed |
| Fallback fires | Primary returns 429; check fallback | Within 2.1s |
| Usage log latency | 1,000 requests; measure log write | p95 < 5ms |
| Gateway overhead | 500 requests; non-LLM latency | p95 < 10ms |
| Team isolation | 40 teams, 5 concurrent requests each | No cross-team budget bleed |

The concurrency test is the one that catches the TOCTOU race. Run it before enabling enforcement in production.

## Step 6 — Failure modes

| Failure | Effect | Mitigation |
|---|---|---|
| All 3 providers down | Request fails | LiteLLM returns error after exhausting fallback chain; total timeout = 6s max; return 503 |
| DB down during key validation | Gateway blocks all requests | Cache valid keys in-memory, 60s TTL |
| Async log task fails | Usage not recorded | Retry queue for failed writes; alert if depth > 1,000 |
| Budget counter race (unfixed) | Team exceeds budget under concurrency | Atomic `UPDATE ... WHERE used_tokens + $1 <= monthly_budget RETURNING key_id` eliminates the race |
| Token count off by request (unfixed) | Budget depleted 100-2500x faster than actual usage | Read `response.usage.prompt_tokens + completion_tokens`; never increment by 1 |
| Connection pool exhausted | Gateway queues or rejects requests | `ThreadedConnectionPool(2, 20)`; tune max to Postgres `max_connections` / expected concurrency |

## Step 7 — Rollout

**Week 1:** Deploy with 5 pilot teams. No budget enforcement — log usage only. Establish baseline token consumption per team.

**Week 2:** Set per-team budgets at 2x observed Week 1 usage. Enable enforcement with the atomic budget check. Run the 50-concurrent-requests-over-budget eval before enabling. Watch for teams hitting limits during batch jobs.

**Week 3:** Enable LiteLLM fallback chain. Test provider failover in staging with a simulated Claude outage. All 40 teams route through gateway.

**One rule:** never share provider API keys across teams. One key per team per provider — or virtual keys with hard gateway enforcement and atomic budget accounting.

---
*Next: when a data agent can run a schema migration affecting $1M of data, how do you require human sign-off without breaking the workflow? → [Data Agent System Design](/tags/data-agent-system-design)*
