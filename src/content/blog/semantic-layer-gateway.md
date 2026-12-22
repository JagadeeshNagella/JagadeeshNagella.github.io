---
title: "Design a Semantic-Layer Gateway (40 Teams, 3 LLM Providers) | Data Agent System Design"
description: "How to route 40 teams through one LLM gateway with per-team virtual keys, provider fallback, and async usage logging under 5ms."
pubDate: 2026-12-30
heroImage: ../../assets/semantic-layer-gateway-hero.svg
tags: ["data agents", "semantic layer", "MCP", "LLM", "data-agent-system-design"]
---

> **TL;DR**
> - Virtual keys: each team maps to a monthly token budget. Gateway validates key, checks budget, picks provider, logs usage async — all before forwarding.
> - Fallback chain: Claude → GPT-4o → Gemini. 429 or 503 from primary → retry on next provider within 2s. Team budget charged regardless of which provider answers.
> - Usage logging is async, 5ms budget. Never blocks the LLM response.

40 engineering and analytics teams, all calling LLMs through shared API keys. One team's batch job exhausts the monthly Claude budget on a Sunday night. By Monday morning, 39 other teams are rate-limited. How do you give each team a virtual key with its own budget and a fallback chain, without adding 50ms to every request?

## The short answer

One gateway service, one virtual key per team, per-team token budgets stored in Postgres, usage logging async via background tasks. The gateway adds less than 10ms of overhead — validation, budget check, provider routing, response passthrough, async log write — none of those are on the LLM call's critical path except validation and budget check.

## Common mistakes

**Shared provider API keys across all teams.** One team's rate limit burst starves the other 39. Each team needs its own provider key or a virtual key with hard token limits enforced at the gateway. Sharing one key means one team's Sunday batch job is everyone's Monday problem.

**Synchronous usage logging on the response path.** A slow Postgres write adds 50ms to every LLM call. Log async: write to a queue, flush to DB in background. The team's token count is an estimate until the write completes — that's acceptable. A 50ms latency penalty on every call is not.

**No fallback timeout.** A slow primary provider — not an error, just slow — holds the request for 10s before the user gives up. Set a 2s per-provider timeout; fall through to the next provider immediately. Without this, one slow Claude response becomes a 10s hang.

## Step 1 — Scope

The gateway does four things in sequence: validate the virtual key, check the team's budget, pick and call a provider (with fallback), log usage async. It does not do model selection, prompt rewriting, or response caching. Those belong to the caller.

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

## Step 4 — Request path

```python
import asyncio
import hashlib
import time
from dataclasses import dataclass

import httpx
import psycopg2

PROVIDER_TIMEOUT = 2.0

@dataclass
class GatewayResponse:
    text: str
    provider: str
    latency_ms: int

def validate_key(api_key: str, dsn: str) -> dict | None:
    h = hashlib.sha256(api_key.encode()).hexdigest()
    conn = psycopg2.connect(dsn)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT key_id, team_id, monthly_budget, used_tokens, fallback_chain "
            "FROM virtual_keys WHERE api_key_hash=%s",
            (h,),
        )
        row = cur.fetchone()
    conn.close()
    if not row:
        return None
    key_id, team_id, budget, used, fallback = row
    if used >= budget:
        return None
    return {"key_id": str(key_id), "team_id": team_id, "fallback_chain": fallback}

async def call_provider(provider: str, prompt: str) -> str:
    urls = {
        "anthropic": "https://api.anthropic.com/v1/messages",
        "openai": "https://api.openai.com/v1/chat/completions",
        "google": "https://generativelanguage.googleapis.com/v1beta/models/gemini-pro:generateContent",
    }
    async with httpx.AsyncClient(timeout=PROVIDER_TIMEOUT) as http:
        resp = await http.post(urls[provider], json={"prompt": prompt})
        resp.raise_for_status()
        return resp.json().get("content", "")

async def route_request(api_key: str, prompt: str, dsn: str) -> GatewayResponse:
    key_info = validate_key(api_key, dsn)
    if not key_info:
        raise PermissionError("Invalid or over-budget key")

    t0 = time.monotonic()
    last_error: Exception | None = None
    for provider in key_info["fallback_chain"]:
        try:
            text = await call_provider(provider, prompt)
            latency_ms = int((time.monotonic() - t0) * 1000)
            asyncio.create_task(_log_usage(key_info["key_id"], provider, latency_ms, dsn))
            return GatewayResponse(text=text, provider=provider, latency_ms=latency_ms)
        except (httpx.HTTPStatusError, httpx.TimeoutException) as e:
            last_error = e
            continue

    raise RuntimeError(f"All providers failed: {last_error}")

async def _log_usage(key_id: str, provider: str, latency_ms: int, dsn: str) -> None:
    conn = psycopg2.connect(dsn)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO usage_log (key_id, provider, model, input_tokens, output_tokens, latency_ms, status) "
            "VALUES (%s, %s, %s, 0, 0, %s, 'ok')",
            (key_id, provider, provider, latency_ms),
        )
        cur.execute(
            "UPDATE virtual_keys SET used_tokens=used_tokens+1 WHERE key_id=%s", (key_id,)
        )
    conn.commit()
    conn.close()

if __name__ == "__main__":
    h = hashlib.sha256(b"team-analytics-key").hexdigest()
    assert len(h) == 64
    print(f"Key hash OK: {h[:16]}...")
```

## Step 5 — Evals

| Test | Setup | Pass threshold |
|---|---|---|
| Budget enforcement | Set budget=100; send 101st token request | Blocked at token 101 |
| Fallback fires | Primary returns 429; check fallback | Within 2.1s |
| Usage log latency | 1,000 requests; measure log write | p95 < 5ms |
| Gateway overhead | 500 requests; non-LLM latency | p95 < 10ms |
| Team isolation | 40 teams, 5 concurrent requests each | No cross-team budget bleed |

## Step 6 — Failure modes

| Failure | Effect | Mitigation |
|---|---|---|
| All 3 providers down | Request fails | Return 503 immediately; total timeout = 6s max |
| DB down during key validation | Gateway blocks all requests | Cache valid keys in-memory, 60s TTL |
| Async log task fails | Usage not recorded | Retry queue for failed writes; alert if depth > 1,000 |
| Budget counter out of sync | Team exceeds budget | Check `used_tokens + 1 <= monthly_budget` before each call |

## Step 7 — Rollout

**Week 1:** Deploy with 5 pilot teams. No budget enforcement — log usage only. Establish baseline token consumption.

**Week 2:** Set per-team budgets at 2× observed Week 1 usage. Enable enforcement. Watch for teams hitting limits during batch jobs.

**Week 3:** Enable fallback chain. Test provider failover in staging with a simulated Claude outage. All 40 teams route through gateway.

**One rule:** never share provider API keys across teams. One key per team per provider — or virtual keys with hard gateway enforcement.

---
*Next: when a data agent can run a schema migration affecting $1M of data, how do you require human sign-off without breaking the workflow? → [Data Agent System Design](/tags/data-agent-system-design)*
