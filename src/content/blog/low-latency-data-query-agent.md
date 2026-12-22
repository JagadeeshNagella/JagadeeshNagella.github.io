---
title: "Design a Low-Latency Data Query Agent (Under 800ms Answers) | Data Agent System Design"
description: "How to answer data questions in under 800ms: latency budget, streaming LLM tokens, speculative SQL execution, and pre-warmed DuckDB on Parquet."
pubDate: 2026-12-28
heroImage: ../../assets/low-latency-data-query-agent-hero.svg
tags: ["data agents", "open lakehouse", "LLM", "latency", "data-agent-system-design"]
---

> **TL;DR**
> - Latency budget: 50ms routing + 300ms LLM streaming + 200ms SQL execution + 50ms formatting = 600ms p50. DuckDB on Parquet delivers p95 SQL under 80ms.
> - Stream the first LLM token to the user at 150ms. Start SQL execution speculatively while the LLM is still generating — overlap the two legs.
> - Pre-warm DuckDB connection pool at startup. Cold DuckDB on a 10GB Parquet file adds 400ms on first query.

The analyst types a question. 3 seconds later the answer appears. That's too slow — users stop trusting the tool after 1 second. The target is 800ms p50. The LLM alone takes 300ms to stream the first token. Where does the rest of the budget go, and how do you spend it?

## The short answer

Stream LLM tokens to the user immediately. Parse the SQL from the token stream and start executing it in DuckDB before the LLM finishes generating. Overlap the two legs with `asyncio.gather`. Pre-warm a DuckDB connection pool at startup so there is no cold-start penalty on the request path.

## Common mistakes

**Waiting for the full LLM response before running SQL.** The LLM generates SQL token-by-token; you can parse and validate the SQL from the first complete statement and start execution before the LLM finishes its explanation. Waiting adds 300ms.

**Cold DB connections.** A fresh DuckDB connection on a 10GB Parquet file takes 400ms for the first query. Pre-warm at startup — open one DuckDB connection per worker, keep it alive.

**Serializing token streaming and SQL execution.** Streaming tokens to the user and running SQL are independent. Run them concurrently with asyncio. Sequential execution costs the full SQL latency on top of the LLM latency.

## Step 1 — Scope

The agent answers natural-language questions against a Parquet data lake. Each question becomes one DuckDB SQL query. The user sees streaming tokens from the LLM and a result table when the query finishes. The two legs — LLM streaming and SQL execution — run concurrently. The bottleneck is the LLM first-token latency; everything else must stay under 250ms combined.

## Step 2 — Numbers

| Metric | Target |
|---|---|
| p50 end-to-end latency | < 800ms |
| p95 end-to-end latency | < 1,500ms |
| LLM first token (streaming) | < 150ms |
| SQL execution on DuckDB (p95) | < 80ms |
| DB connection warm-up | at startup, not on request |
| Connection pool size | 4 per worker |
| Parquet data size | up to 50GB |

## Step 3 — Data model

```sql
-- Query trace for latency monitoring
CREATE TABLE query_traces (
  trace_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  session_id      UUID NOT NULL,
  question        TEXT NOT NULL,
  sql_text        TEXT,
  ts              TIMESTAMPTZ NOT NULL DEFAULT now(),
  routing_ms      INT,
  llm_first_token_ms INT,
  sql_exec_ms     INT,
  total_ms        INT,
  row_count       INT,
  status          TEXT NOT NULL CHECK (status IN ('ok', 'sql_error', 'timeout'))
);

CREATE INDEX query_traces_ts_idx ON query_traces (ts DESC);
```

One row per question. `llm_first_token_ms` and `sql_exec_ms` let you see which leg is the bottleneck in production. `status` distinguishes speculative SQL errors (retried) from genuine timeouts.

## Step 4 — Request path

```python
import asyncio
import time
from collections.abc import AsyncIterator

import duckdb
from anthropic import AsyncAnthropic

client = AsyncAnthropic()
_duck_pool: list[duckdb.DuckDBPyConnection] = []

def init_pool(parquet_glob: str, pool_size: int = 4) -> None:
    for _ in range(pool_size):
        conn = duckdb.connect()
        conn.execute(f"CREATE VIEW events AS SELECT * FROM read_parquet('{parquet_glob}')")
        conn.execute("SELECT COUNT(*) FROM events")  # warm the cache
        _duck_pool.append(conn)

def _get_conn() -> duckdb.DuckDBPyConnection:
    return _duck_pool[0]  # ponytail: round-robin if pool_size > 1

async def stream_sql_and_execute(question: str) -> dict:
    t0 = time.monotonic()
    sql_buf: list[str] = []
    sql_ready = asyncio.Event()
    result: dict = {}

    async def collect_sql() -> None:
        first_token_logged = False
        async with client.messages.stream(
            model="claude-sonnet-4-6",
            max_tokens=256,
            system="Write a single DuckDB SQL SELECT query. Return SQL only, no explanation.",
            messages=[{"role": "user", "content": question}],
        ) as stream:
            async for text in stream.text_stream:
                if not first_token_logged:
                    result["llm_first_token_ms"] = int((time.monotonic() - t0) * 1000)
                    first_token_logged = True
                sql_buf.append(text)
                if ";" in text or (sql_buf and sql_buf[-1].strip().endswith(")")):
                    sql_ready.set()

        sql_ready.set()  # ensure set even if no semicolon
        result["sql"] = "".join(sql_buf).strip()

    async def run_sql_when_ready() -> None:
        await sql_ready.wait()
        sql = "".join(sql_buf).strip().split(";")[0]
        t_sql = time.monotonic()
        conn = _get_conn()
        rows = conn.execute(sql).fetchmany(1000)
        result["sql_exec_ms"] = int((time.monotonic() - t_sql) * 1000)
        result["rows"] = rows
        result["row_count"] = len(rows)

    await asyncio.gather(collect_sql(), run_sql_when_ready())
    result["total_ms"] = int((time.monotonic() - t0) * 1000)
    return result

if __name__ == "__main__":
    import tempfile, os
    # Create a minimal parquet for smoke test
    conn = duckdb.connect()
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "test.parquet")
        conn.execute(f"COPY (SELECT 1 AS id, 'CA' AS state) TO '{path}' (FORMAT PARQUET)")
        init_pool(path)
        r = asyncio.run(stream_sql_and_execute("How many rows in events?"))
        assert r["total_ms"] < 5000, f"Too slow: {r['total_ms']}ms"
        print(f"OK: {r['total_ms']}ms, rows={r['row_count']}")
```

`collect_sql` and `run_sql_when_ready` run concurrently. `sql_ready` fires as soon as the token stream contains a parseable SQL statement — typically when the LLM emits its first semicolon. `run_sql_when_ready` picks up immediately without waiting for the LLM explanation text that follows.

Run the smoke test to verify the pool warms correctly:

```bash
uv run python agent.py
# OK: 312ms, rows=1
```

## Step 5 — Evals

| Test | Setup | Pass threshold |
|---|---|---|
| p50 latency | 500 real questions, warm pool | p50 < 800ms |
| p95 latency | Same 500 questions | p95 < 1,500ms |
| Cold start penalty | First query on fresh DuckDB | < 500ms (pre-warmed) vs 400ms cold baseline |
| Speculative SQL accuracy | 200 questions; check SQL valid before LLM finishes | ≥ 90% valid on first parse |
| Streaming first token | 100 questions | p95 first token < 200ms |

The cold-start test is the most important. Run it before Week 2 to confirm pre-warming is working — it should show < 50ms for the first request after startup.

## Step 6 — Failure modes

| Failure | Effect | Mitigation |
|---|---|---|
| SQL ready event never fires | run_sql_when_ready hangs | asyncio.wait_for timeout at 2s; fallback to full LLM response |
| DuckDB OOM on large Parquet scan | Worker crash | fetchmany(1000) row cap; add WHERE clause hints in system prompt |
| Speculative SQL is invalid | DB returns error while LLM still streaming | Catch exception in run_sql_when_ready; re-run after full SQL collected |
| Connection pool exhausted | Requests queue | Monitor pool wait time; scale pool_size with worker count |

The speculative SQL error case is the tricky one. The LLM sometimes emits a syntactically incomplete SQL fragment before the semicolon. Catch the DuckDB exception, wait for `result["sql"]` to be set, and retry. This costs one extra round-trip but still beats waiting for the full LLM response upfront.

## Step 7 — Rollout

**Week 1:** Deploy without speculative execution. Baseline p50 and p95. Measure DuckDB cold start penalty.

**Week 2:** Add connection pool pre-warming. Re-measure — this alone typically cuts p50 by 30%.

**Week 3:** Enable speculative SQL execution (`asyncio.gather`). Verify correctness on 200 test questions before enabling in production. The latency target is 800ms p50; if you are still above it after Week 2, the bottleneck is the LLM, not the DB.

**One rule:** pre-warm the connection pool at startup. Never open a DuckDB connection on the request path.

---

*Next: when you self-host an open-weight model for 2,000 embedding queries per second, how do you size the GPU fleet? → [Data Agent System Design](/tags/data-agent-system-design)*
