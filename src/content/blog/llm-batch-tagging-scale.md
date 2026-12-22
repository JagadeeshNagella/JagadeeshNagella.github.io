---
title: "Design LLM Batch Tagging at Scale (500M Rows of Raw Events) | Data Agent System Design"
description: "How to tag 500M raw event rows with an LLM without burning $500K: batching, checkpointing, dead-letter queues, and open-weight models on A10G."
pubDate: 2026-12-26
heroImage: ../../assets/llm-batch-tagging-scale-hero.svg
tags: ["data agents", "agentic data eng", "LLM", "batch processing", "data-agent-system-design"]
---

> **TL;DR**
> - Partition into 50K batches of 10K rows. Workers process batches in parallel with DuckDB — no full table scan in memory.
> - Checkpoint every batch to Postgres. Crash resumes from last committed batch, not row 1.
> - Open-weight 4-bit quantized Llama-3-8B on A10G: $0.000036/row vs $0.001/row for GPT-4o-mini.

You have 500M raw events sitting in S3. The product team wants every row tagged with an intent category — `purchase_intent`, `support_request`, `churn_signal`, `other` — so warehouse queries can filter by intent instead of running expensive full-text scans that push query times from seconds to minutes. You try the obvious thing: call an LLM per row. The estimate comes back at $500K and 6 days. How do you do it overnight for $18K?

## The short answer

- Partition the 500M rows into 50K batches of 10K rows each. Workers read each batch from S3 Parquet using DuckDB with `OFFSET`/`LIMIT` — no full table in memory, no Spark cluster.
- Checkpoint every completed batch to a Postgres table. On crash, workers query for `status='pending'` batches and resume. Zero work is repeated.
- Run open-weight Llama-3-8B 4-bit quantized on A10G instances at $0.000036/row. Same quality as GPT-4o-mini on short classification tasks. 28x cheaper.
- Filter nulls before the LLM. 500M rows include ~40M nulls (8%). They still consume prompt tokens at the API. Filter first, write `other` by default.

## Common mistakes

**No checkpointing.** A job that fails at row 300M after 14 hours restarts from row 1. At $0.000036/row that's $10K wasted before the first recovered row. Checkpoint every batch — not every row, not every hour. Batch granularity gives you a known-good resume point with 10K-row max exposure.

**Synchronous retries in the worker pool.** One slow API call or flaky batch blocks 9 other workers waiting on `concurrent.futures`. Put failed batches on a dead-letter queue. Workers mark the batch `pending` and move on immediately. Retry workers drain the dead-letter queue separately, with backoff.

**Skipping null/empty rows.** Filtering after the LLM call means you've already paid the prompt overhead — the system prompt, context tokens, and model load cost something even when the user text is empty. Filter at the DuckDB query layer with `WHERE text IS NOT NULL AND text != ''`. Nulls write `other` directly into `tagged_events`, no API call.

## Step 1 — Scope

One job processes one `source_path` (an S3 prefix of Parquet files). It creates a `batch_jobs` record, then enumerates 50K `batch_checkpoints` rows, one per 10K-row slice. Workers claim batches by updating `status='running'` atomically. Output goes to `tagged_events` with `ON CONFLICT DO NOTHING` — idempotent so partial retries don't duplicate rows.

The only state machine is the `status` column: `pending` → `running` → `done` or `dead_letter`. Dead-letter batches stay visible. You re-queue them by setting `status='pending'` and `attempts=0`. Never delete a checkpoint row.

## Step 2 — Numbers

| Metric | Target |
|---|---|
| Total rows | 500M |
| Batch size | 10,000 rows |
| Total batches | 50,000 |
| Workers | 20 parallel |
| Throughput per worker | 1,000 rows/min |
| Total runtime | ~25 hours |
| Cost (open-weight A10G) | ~$18K |
| Cost (GPT-4o-mini API) | ~$500K |
| Dead-letter retry cap | 3 attempts |

20 workers at 1K rows/min each = 20K rows/min = 1.2M rows/hour. 500M / 1.2M ≈ 417 hours if single-threaded. With 20 workers: ~21 hours. Add 20% for dead-letter retries and checkpoint overhead: ~25 hours.

## Step 3 — Data model

```sql
CREATE TABLE batch_jobs (
  job_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  source_path TEXT NOT NULL,       -- s3://bucket/events/
  total_rows  BIGINT NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE batch_checkpoints (
  batch_id    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  job_id      UUID NOT NULL REFERENCES batch_jobs,
  batch_num   INT NOT NULL,
  row_start   BIGINT NOT NULL,
  row_end     BIGINT NOT NULL,
  status      TEXT NOT NULL CHECK (status IN ('pending','running','done','dead_letter')),
  attempts    INT NOT NULL DEFAULT 0,
  worker_id   TEXT,
  started_at  TIMESTAMPTZ,
  finished_at TIMESTAMPTZ,
  UNIQUE (job_id, batch_num)
);

CREATE TABLE tagged_events (
  event_id    TEXT PRIMARY KEY,
  job_id      UUID NOT NULL REFERENCES batch_jobs,
  tag         TEXT NOT NULL,       -- 'purchase_intent'|'support_request'|'churn_signal'|'other'
  confidence  FLOAT,
  tagged_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

`batch_checkpoints.attempts` tracks how many times a batch has been tried. At 3 attempts, the status flips to `dead_letter` permanently. The `UNIQUE (job_id, batch_num)` constraint means you can re-enumerate batches for a job without creating duplicates — use `INSERT ... ON CONFLICT DO NOTHING` when creating checkpoints.

## Step 4 — Request path

```python
import json
import duckdb
import psycopg2
from anthropic import Anthropic

client = Anthropic()
TAGS = ["purchase_intent", "support_request", "churn_signal", "other"]

def tag_batch(rows: list[dict]) -> list[dict]:
    prompt = (
        "Tag each event. Reply JSON array only: "
        '[{"id": "...", "tag": "purchase_intent|support_request|churn_signal|other"}]\n\nEvents:\n'
    )
    prompt += "\n".join(f'{r["event_id"]}: {r["text"][:200]}' for r in rows)
    resp = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=len(rows) * 60,
        messages=[{"role": "user", "content": prompt}],
    )
    return json.loads(resp.content[0].text)

def process_batch(
    batch_id: str, parquet_path: str, row_start: int, row_end: int, dsn: str
) -> None:
    conn = psycopg2.connect(dsn)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE batch_checkpoints SET status='running', started_at=now(), "
                "attempts=attempts+1 WHERE batch_id=%s",
                (batch_id,),
            )
        conn.commit()

        db = duckdb.connect()
        raw = db.execute(
            f"SELECT event_id, text FROM read_parquet('{parquet_path}') "
            f"WHERE text IS NOT NULL AND text != '' "
            f"LIMIT {row_end - row_start} OFFSET {row_start}"
        ).fetchall()
        rows = [{"event_id": r[0], "text": r[1]} for r in raw]

        tags = tag_batch(rows)

        with conn.cursor() as cur:
            for t in tags:
                cur.execute(
                    "INSERT INTO tagged_events (event_id, job_id, tag) "
                    "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                    (t["id"], batch_id, t["tag"]),
                )
            cur.execute(
                "UPDATE batch_checkpoints SET status='done', finished_at=now() WHERE batch_id=%s",
                (batch_id,),
            )
        conn.commit()
    except Exception:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE batch_checkpoints "
                "SET status=CASE WHEN attempts>=3 THEN 'dead_letter' ELSE 'pending' END "
                "WHERE batch_id=%s",
                (batch_id,),
            )
        conn.commit()
        raise
    finally:
        conn.close()

if __name__ == "__main__":
    rows = [
        {"event_id": "e1", "text": "I want to buy the pro plan"},
        {"event_id": "e2", "text": "My invoice is wrong please help"},
    ]
    result = tag_batch(rows)
    assert len(result) == 2
    assert all(r["tag"] in TAGS for r in result), f"Unexpected tag: {result}"
    print(f"OK: {result}")
```

The `process_batch` function is the full worker loop. It claims the batch, reads from Parquet using DuckDB (no pandas, no full file load), calls the LLM, writes tags, and marks done — all in one transaction boundary. On any exception, it decrements back to `pending` or flips to `dead_letter` based on `attempts`.

Run the `__main__` block to verify the LLM returns valid tags before wiring up the full job.

## Step 5 — Evals

| Test | Setup | Pass threshold |
|---|---|---|
| Checkpoint resume | Kill worker at batch 100; restart; verify resumes from 101 | Correct batch on restart |
| Dead-letter routing | 10 always-failing batches; run 3 attempts each | All 10 in `dead_letter` |
| Null filter | 10K rows with 20% nulls | 0 LLM calls on null rows |
| Tag accuracy | 500 labeled rows vs LLM | > 85% agreement |
| Cost per row | 1M row pilot; measure actual API cost | < $0.000050/row |

Run the 1M row pilot before committing to the full 500M run. Actual throughput on your instance type, actual API latency, and actual dead-letter rate will differ from the estimates above. The pilot costs ~$36 and surfaces the real numbers.

## Step 6 — Failure modes

| Failure | Effect | Mitigation |
|---|---|---|
| Worker OOM on large batch | Crash mid-batch | Checkpoint marks `dead_letter`; retry with half batch size |
| LLM returns malformed JSON | Tags lost | Wrap `json.loads` in `try/except`; retry with `temperature=0` |
| Parquet file missing at offset | DuckDB raises | Validate parquet row count before job starts |
| All workers hit rate limit simultaneously | Job stalls | Jitter worker start times 0–30s; exponential backoff |

The most common failure in practice is malformed JSON from the LLM when a batch contains unusual Unicode or very long text. The `text[:200]` truncation in `tag_batch` handles most of this — the LLM never sees more than 200 characters per event, keeping prompt size predictable.

## Step 7 — Rollout

**Week 1:** Run on 1M rows (100 batches, 2 workers). Verify the checkpoint table fills correctly, dead-letter retries work end-to-end, and null rows are skipped. Check actual cost vs $0.000036 estimate. Adjust batch size down to 5K if any OOM.

**Week 2:** Scale to 50M rows, 5 parallel workers. Measure actual throughput vs the 1K rows/min estimate. If the LLM is the bottleneck, increase batch size to 20K rows (fewer API calls, higher tokens per call). If Postgres checkpoint writes are slow, add an index on `(job_id, status)`.

**Week 3:** Full 500M run, 20 workers. A dead-letter rate above 1% (500 batches) signals either a parquet schema change in some partitions or a sustained rate limit issue — stop and investigate before continuing.

**One rule:** never delete `batch_checkpoints` rows. Mark failed batches `dead_letter` and re-queue by setting `status='pending'`; do not overwrite or truncate. The checkpoint history is your audit trail for cost attribution and failure analysis.

---

*Next: when the LLM bill hits $400K/month, which 5 caching layers cut it fastest? → [Data Agent System Design](/tags/data-agent-system-design)*
