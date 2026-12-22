---
title: "Design a Semantic-Layer Gateway (40 Teams, 3 LLM Providers) | Data Agent System Design"
description: "How to route 40 teams through one LLM gateway with per-team budgets, provider fallback, and async usage logging under 5ms."
pubDate: 2026-12-30
heroImage: ../../assets/semantic-layer-gateway-hero.svg
tags: ["data agents", "semantic layer", "MCP", "LLM", "data-agent-system-design"]
---

> **TL;DR**
> - Virtual keys: each team gets a key mapped to a monthly token budget. Gateway validates the key, checks the budget, picks the provider, and logs usage async — all before forwarding the request.
> - Fallback chain: Claude → GPT-4o → Gemini. If the primary provider returns 429 or 503, retry on the next provider within a 2s window. The team's budget is charged regardless of which provider answers.
> - Usage logging is async with a 5ms budget. If the log write takes longer, it completes in the background — it never blocks the LLM response.

40 engineering and analytics teams, all calling LLMs through shared API keys. One team's batch job exhausts the monthly Claude budget on a Sunday night. By Monday morning, 39 other teams are rate-limited. How do you give each team a virtual key with its own budget and fallback chain?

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
| Per-team monthly token budget | configurable per key |
| Provider fallback timeout | 2s per attempt |
| Usage log write latency | < 5ms (async) |
| Gateway overhead (non-LLM) | < 10ms p95 |
| Gateway SLA | 99.9% (8.7 hrs/year downtime) |

## Step 3 — Data model

```sql
CREATE TABLE virtual_keys (
  key_id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  team_id           TEXT NOT NULL UNIQUE,
  api_key_hash      TEXT NOT NULL UNIQUE,     -- SHA-256 of the virtual key
  monthly_budget    BIGINT NOT NULL,           -- tokens
  used_tokens       BIGINT NOT NULL DEFAULT 0,
  budget_period     TEXT NOT NULL DEFAULT 'monthly',
  model_allowlist   TEXT[] DEFAULT '{}',       -- empty = all models allowed
  primary_provider  TEXT NOT NULL DEFAULT 'anthropic',
  fallback_chain    TEXT[] DEFAULT ARRAY['anthropic','openai','google'],
  created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE usage_log (
  log_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  key_id        UUID NOT NULL REFERENCES virtual_keys,
  provider      TEXT NOT NULL,
  model         TEXT NOT NULL,
  input_tokens  INT NOT NULL,
  output_tokens INT NOT NULL,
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

PROVIDERS = {
    "anthropic": "https://api.anthropic.com/v1/messages",
    "openai": "https://api.openai.com/v1/chat/completions",
    "google": "https://generativelanguage.googleapis.com/v1beta/models/gemini-pro:generateContent",
}
PROVIDER_TIMEOUT = 2.0

@dataclass
class GatewayResponse:
    text: str
    provider: str
    input_tokens: int
    output_tokens: int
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
        return None  # over budget
    return {"key_id": str(key_id), "team_id": team_id, "fallback_chain": fallback}

async def call_provider(provider: str, prompt: str, api_key: str) -> dict:
    url = PROVIDERS[provider]
    t0 = time.monotonic()
    async with httpx.AsyncClient(timeout=PROVIDER_TIMEOUT) as http:
        resp = await http.post(url, json={"prompt": prompt}, headers={"Authorization": f"Bearer {api_key}"})
        resp.raise_for_status()
    return {"text": resp.json().get("content", ""), "latency_ms": int((time.monotonic() - t0) * 1000)}

async def route_request(api_key: str, prompt: str, dsn: str) -> GatewayResponse:
    key_info = validate_key(api_key, dsn)
    if not key_info:
        raise PermissionError("Invalid or over-budget key")

    last_error: Exception | None = None
    for provider in key_info["fallback_chain"]:
        try:
            result = await call_provider(provider, prompt, api_key)
            # Log usage async — do not await
            asyncio.create_task(_log_usage(key_info["key_id"], provider, result["latency_ms"], dsn))
            return GatewayResponse(
                text=result["text"], provider=provider,
                input_tokens=0, output_tokens=0, latency_ms=result["latency_ms"],
            )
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
    h = hashlib.sha256(b"test-key").hexdigest()
    assert len(h) == 64
    print(f"Key hash OK: {h[:16]}...")
```

## Step 5 — Evals

| Test | Setup | Pass threshold |
|---|---|---|
| Budget enforcement | Set budget=100 tokens; send 101 token request | Request blocked at 101 |
| Fallback chain | Primary returns 429; check fallback fires | Fallback within 2.1s |
| Usage log latency | 1,000 requests; measure log write time | p95 < 5ms |
| Gateway overhead | 500 requests; measure non-LLM latency | p95 < 10ms |
| Concurrent teams | 40 teams, 5 concurrent requests each | No cross-team budget bleed |

## Step 6 — Failure modes

| Failure | Effect | Mitigation |
|---|---|---|
| All 3 providers down | Request fails | Return 503 immediately; do not hang for 6s (3 × 2s timeout) |
| DB down during key validation | Gateway blocks all requests | Cache valid keys in-memory with 60s TTL; allow requests on cache hit |
| Async log task fails | Usage not recorded; budget not decremented | Retry queue for failed log writes; alert if queue depth > 1,000 |
| Budget counter out of sync | Team exceeds budget | Use `used_tokens + input_tokens <= monthly_budget` check before each call |

## Step 7 — Rollout

**Week 1:** Deploy gateway with 5 pilot teams. No budget enforcement yet — log usage only. Establish baseline token consumption per team.

**Week 2:** Set per-team budgets at 2× their observed Week 1 usage. Enable enforcement. Watch for teams hitting limits during batch jobs.

**Week 3:** Enable fallback chain. Test provider failover in staging with a simulated Claude outage. All 40 teams route through gateway.

**One rule:** never share provider API keys across teams. One key per team per provider — or virtual keys with hard gateway enforcement. A shared key means one team's rate limit is everyone's problem.

---
*Next: when a data agent can run a schema migration affecting $1M of data, how do you require human sign-off without breaking the workflow? → [Data Agent System Design](/tags/data-agent-system-design)*
