---
title: "Cut Data-Agent LLM Costs ($400K Monthly Bill, 5 Caching Layers) | Data Agent System Design"
description: "How to cut a $400K/month LLM bill to under $115K: exact-match cache, semantic cache, model routing, request batching, and prompt compression — in that order."
pubDate: 2026-12-27
heroImage: ../../assets/cut-data-agent-llm-costs-hero.svg
tags: ["data agents", "platform", "LLM", "cost optimization", "data-agent-system-design"]
---

> **TL;DR**
> - Layer 1 (exact cache) hits 35% of queries. Layer 2 (semantic cache at cosine > 0.95) hits another 20%. Together they cut 55% of LLM calls before routing.
> - Model routing sends filter-only queries to claude-haiku (25% of volume, 10× cheaper). Batching and prompt compression close the gap.
> - Combined effect: $400K → ~$112K. The order matters — exact cache must run before semantic cache or you double-compute embeddings.

The Vercel bill for LLM API calls hit $400K in October. The engineering lead asked for a 70% cut by end of quarter without touching query quality. Five caching layers, applied in order. How do you stack them without breaking the agent?

## The short answer

Cache the LLM call, not the business result. Apply layers cheapest-first: exact hash match, then semantic similarity, then model routing, then batching, then prompt compression. Each layer reduces the input to the next. If you apply them out of order, you pay embedding costs on cache hits.

## Common mistakes

**Caching final answers instead of prompt→response pairs.** Schema changes or stale data make cached answers wrong. Cache the LLM call, not the business result.

**No TTL on the semantic cache.** A query cached before a schema migration returns SQL referencing dropped columns. TTL of 24 hours; invalidate on schema change events.

**Routing by model name, not task complexity.** "Use haiku for short questions" is wrong — a 5-word aggregation query is harder than a 20-word filter. Route by SQL complexity (number of joins, subqueries), not question length.

## Step 1 — Scope

The agent handles natural-language-to-SQL for a multi-tenant analytics platform. Each query costs one LLM call. Volume is ~200K queries/day; average prompt is 800 tokens; average response is 300 tokens. The five layers all target the same chokepoint: the `call_llm` function that every query routes through.

## Step 2 — Numbers

| Metric | Baseline | After 5 layers |
|---|---|---|
| Monthly LLM spend | $400K | ~$112K |
| Layer 1 exact cache hit rate | 0% | 35% |
| Layer 2 semantic cache hit rate | 0% | 20% |
| Layer 3 model routing savings | 0% | 25% of volume at 10× cheaper |
| Layer 4 batching savings | 0% | 8% |
| Layer 5 prompt compression savings | 0% | 5% |
| p95 latency impact | baseline | +12ms (embedding lookup) |
| Cache storage cost | $0 | ~$800/month (Postgres + pgvector) |

## Step 3 — Data model

```sql
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE llm_cache (
  cache_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  prompt_hash   TEXT NOT NULL UNIQUE,         -- SHA-256 of normalized prompt
  prompt_text   TEXT NOT NULL,
  embedding     vector(1536),                 -- text-embedding-3-small
  response_text TEXT NOT NULL,
  model_ver     TEXT NOT NULL,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at    TIMESTAMPTZ NOT NULL,         -- created_at + TTL
  hit_count     INT NOT NULL DEFAULT 0,
  last_hit_at   TIMESTAMPTZ
);

-- Exact lookup index
CREATE UNIQUE INDEX llm_cache_hash_idx ON llm_cache (prompt_hash);

-- Semantic lookup index (cosine distance)
CREATE INDEX llm_cache_embedding_idx ON llm_cache
  USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);
```

One table serves both exact and semantic lookup. The `ivfflat` index requires at least 100 rows to build; rebuild it once you cross 10K rows. The `expires_at` column is the TTL handle — delete or invalidate rows here on schema change events.

## Step 4 — Request path

```python
import hashlib
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import psycopg2
from anthropic import Anthropic

client = Anthropic()
TTL_HOURS = 24
SEMANTIC_THRESHOLD = 0.95

def normalize_prompt(prompt: str) -> str:
    return " ".join(prompt.lower().split())

def prompt_hash(prompt: str) -> str:
    return hashlib.sha256(normalize_prompt(prompt).encode()).hexdigest()

def get_embedding(text: str) -> list[float]:
    # ponytail: use Anthropic embeddings when available; stub returns zeros for local testing
    return [0.0] * 1536

def cosine_similarity(a: list[float], b: list[float]) -> float:
    va, vb = np.array(a), np.array(b)
    denom = np.linalg.norm(va) * np.linalg.norm(vb)
    return float(np.dot(va, vb) / denom) if denom > 0 else 0.0

def lookup_cache(prompt: str, conn) -> str | None:
    h = prompt_hash(prompt)
    with conn.cursor() as cur:
        # Layer 1: exact match
        cur.execute(
            "SELECT response_text FROM llm_cache WHERE prompt_hash=%s AND expires_at > now()",
            (h,),
        )
        row = cur.fetchone()
        if row:
            cur.execute("UPDATE llm_cache SET hit_count=hit_count+1, last_hit_at=now() WHERE prompt_hash=%s", (h,))
            conn.commit()
            return row[0]

        # Layer 2: semantic match
        emb = get_embedding(prompt)
        cur.execute(
            "SELECT response_text, 1 - (embedding <=> %s::vector) AS sim "
            "FROM llm_cache WHERE expires_at > now() ORDER BY embedding <=> %s::vector LIMIT 1",
            (emb, emb),
        )
        row = cur.fetchone()
        if row and row[1] >= SEMANTIC_THRESHOLD:
            return row[0]
    return None

def route_model(question: str) -> str:
    # Layer 3: route simple filter queries to haiku
    complexity_signals = ["join", "subquery", "group by", "having", "window", "cte", "with "]
    if any(s in question.lower() for s in complexity_signals):
        return "claude-sonnet-4-6"
    return "claude-haiku-4-5-20251001"

def call_llm_cached(prompt: str, dsn: str) -> str:
    conn = psycopg2.connect(dsn)
    cached = lookup_cache(prompt, conn)
    if cached:
        conn.close()
        return cached

    model = route_model(prompt)
    resp = client.messages.create(
        model=model, max_tokens=512,
        messages=[{"role": "user", "content": prompt}],
    )
    response = resp.content[0].text

    h = prompt_hash(prompt)
    emb = get_embedding(prompt)
    expires = datetime.now(timezone.utc) + timedelta(hours=TTL_HOURS)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO llm_cache (prompt_hash, prompt_text, embedding, response_text, model_ver, expires_at) "
            "VALUES (%s, %s, %s::vector, %s, %s, %s) ON CONFLICT (prompt_hash) DO NOTHING",
            (h, prompt, emb, response, model, expires),
        )
    conn.commit()
    conn.close()
    return response

if __name__ == "__main__":
    h1 = prompt_hash("total revenue last 7 days")
    h2 = prompt_hash("Total Revenue Last 7 Days")
    assert h1 == h2, "Normalization failed"
    m = route_model("show me revenue by region with joins")
    assert m == "claude-sonnet-4-6", f"Wrong model: {m}"
    m2 = route_model("orders from California")
    assert m2 == "claude-haiku-4-5-20251001", f"Wrong model: {m2}"
    print("OK")
```

Layers 4 (batching) and 5 (prompt compression) sit above this function. Batching collects requests over a 50ms window and sends them in a single API call. Prompt compression strips repeated schema context using a shared prefix cache. Neither changes the cache logic.

## Step 5 — Evals

| Test | Setup | Pass threshold |
|---|---|---|
| Exact cache hit rate | 1,000 real queries; replay same set | ≥ 35% cache hits |
| Semantic cache precision | 200 paraphrase pairs; check cached response quality | < 2% wrong responses served |
| Model routing accuracy | 100 labeled queries (simple/complex) | ≥ 90% correct routing |
| Latency overhead | 500 cached queries; measure lookup time | p95 < 15ms added |
| TTL invalidation | Inject schema change event; verify cache cleared | 100% stale entries removed |

## Step 6 — Failure modes

| Failure | Effect | Mitigation |
|---|---|---|
| Embedding service down | Semantic cache skipped; falls through to LLM | Log miss reason; Layer 1 exact cache still active |
| Stale semantic cache after schema change | Wrong SQL served from cache | Publish schema_change event; DELETE FROM llm_cache WHERE expires_at > now() |
| pgvector index not built | Semantic lookup does full scan; p95 latency spikes | Monitor query plan; rebuild ivfflat index on > 10K rows |
| Model router misclassifies complex query | Haiku generates wrong SQL | Log model_ver per request; alert if haiku error rate > 5% |

## Step 7 — Rollout

**Week 1:** Deploy exact cache only (Layer 1). No embeddings, no routing — just SHA-256 hash lookup. Measure actual hit rate against the 35% estimate.

**Week 2:** Add semantic cache (Layer 2) and model router (Layer 3). Monitor semantic cache precision — a precision drop below 98% means the threshold (0.95) is too low.

**Week 3:** Add batching (Layer 4) and prompt compression (Layer 5). Measure total bill reduction. If the combined savings fall short of 70%, raise the semantic threshold and tighten the routing classifier before adding more layers.

**One rule:** measure each layer's hit rate and latency before enabling the next. Stacking all 5 at once makes it impossible to attribute a quality regression to the right layer.

---
*Next: when the question must be answered in under 800ms, how do you budget latency across SQL, LLM, and formatting? → [Data Agent System Design](/tags/data-agent-system-design)*
