---
title: "Design LLM Observability for Data Agents (Catching Silent SQL Bugs) | Data Agent System Design"
description: "How to know when your data agent's SQL quietly got worse: traces, version tags, online scoring, and the alert that fires before users notice."
pubDate: 2026-12-23
heroImage: ../../assets/llm-observability-data-agents-hero.svg
tags: ["data agents", "observability", "LLM", "evals", "system design", "data-agent-system-design"]
---

> **TL;DR**
> - A data agent can degrade silently: SQL still runs, results look plausible, but the wrong column is filtered. No crash, no error. Users stop trusting the tool and stop saying why.
> - Observability for data agents has three layers: structured traces (what the agent did), online scoring (is the output correct?), and version tracking (which model/prompt version produced this trace?).
> - You need an alert that fires within one hour of a quality drop, not at the weekly review.

Your data agent worked last week. This week, analysts are asking fewer questions. One support ticket says "the numbers seem off." You look at the dashboard: query count is stable, error rate is 0%, latency is fine. Nothing is broken. But something is worse.

How do you detect that?

## The short answer

Three components:

1. **Structured traces.** Every agent turn is logged as a trace: prompt, tool calls, SQL text, row counts, final answer. Stored in a queryable table, not just logs.
2. **Online scoring.** A lightweight judge runs on a 5% sample of production traces and scores them for correctness — not "is this good English" but "does the SQL match the question?"
3. **Version tagging.** Every trace carries the model version and prompt hash that produced it. When a score drops, you can diff the last two versions in one query.

The key insight: a silent quality drop is undetectable without a comparison baseline. You cannot alert on "worse than last week" if you never measured last week.

## Common mistakes

**Logging to flat files.** Teams write every agent turn to a log file. After a week: 40 GB, unqueryable. Traces need a queryable table (Postgres, DuckDB) from day 1 — not files.

**Scoring every trace in real time.** A judge call in the agent's response path adds 500 ms and fails open when the judge is down. Score async on 5% sample: same signal, 1% of cost, zero latency impact.

**Using the same model as agent and judge.** If GPT-4o writes the SQL and GPT-4o judges it, the judge inherits the same blind spots. Use a different model family for the judge — Claude as judge for a GPT-4o agent, or at minimum a different system prompt with an explicit rubric.

## Step 1 — Scope

What the observability system must answer:

- Did quality drop in the last hour, day, or week?
- Which prompt version caused the drop?
- Which query category degraded (aggregation, filter, join)?
- Which tables/columns are most often involved in low-scored traces?

What it must not do:

- Score every trace in real time (too slow, too expensive)
- Block the agent response pipeline (scoring is async)
- Store raw user data beyond the retention window

## Step 2 — Numbers

| Metric | Target |
|---|---|
| Production traces per day | ~6,000 (500 sessions × 12 queries) |
| Sampling rate for online scoring | 5% → 300 traces/day scored |
| Scoring latency (async, p95) | < 30 s |
| Alert latency (quality drop detected) | < 1 hour |
| Trace retention | 30 days |
| Judge model cost per trace | ~$0.002 (GPT-4o-mini) |

300 traces/day scored at $0.002 each = $0.60/day for online scoring. That is cheap enough to run continuously without a budget gate.

## Step 3 — Data model

**Trace table:**
```sql
CREATE TABLE agent_traces (
  trace_id    UUID PRIMARY KEY,
  session_id  UUID,
  ts          TIMESTAMPTZ,
  model_ver   TEXT,          -- e.g. "gpt-4o-2024-11-20"
  prompt_hash TEXT,          -- SHA-256 of system prompt
  question    TEXT,
  sql_text    TEXT,
  row_count   INT,
  answer      TEXT,
  turn_ms     INT            -- end-to-end latency
);
```

**Score table:**
```sql
CREATE TABLE trace_scores (
  trace_id     UUID PRIMARY KEY REFERENCES agent_traces,
  scored_at    TIMESTAMPTZ NOT NULL,
  judge_model  TEXT,
  sql_correct  FLOAT,        -- 0.0 to 1.0
  answer_faithful FLOAT,
  flags        TEXT[]        -- ["wrong_filter", "missing_join", ...]
);
```

**Version table:**
```sql
CREATE TABLE agent_versions (
  prompt_hash TEXT PRIMARY KEY,
  deployed_at TIMESTAMPTZ,
  model_ver   TEXT,
  change_note TEXT
);
```

## Step 4 — Request path

The tracing pipeline runs alongside the agent, never in its critical path:

```
Agent turn completes
  → Async writer: insert trace row (< 5 ms, fire-and-forget)
  → Sampler: 5% chance → push trace_id to scoring queue
  → Judge worker (async): score trace → insert score row
  → Aggregator: every 15 min, compute avg sql_correct by prompt_hash
  → Alerter: if avg drops > 0.1 vs prior window → page on-call
```

The sampler is stateless. It does not need to know the full trace — just the trace_id. The judge worker fetches the full trace from the trace table.

The judge prompt is simpler than it looks. For SQL correctness, it only needs to answer: "Given this question and this SQL, would running the SQL answer the question?" That is a yes/no with a brief reason. A 200-token judge call costs less than 0.1% of the agent call it evaluates.

## Step 5 — Evals

The observability system itself needs tests:

| Test | Setup | Pass threshold |
|---|---|---|
| Judge calibration | 100 (question, sql, label) golden pairs; compare judge score to human label | > 90% agreement |
| Alert sensitivity | Inject 20 degraded traces into staging; check alert fires within 1 hour | 100% detection |
| Alert specificity | 500 normal traces; check false alert rate | < 2% |
| Trace completeness | 1,000 agent turns; check trace write success rate | > 99.5% |

The judge calibration eval is what most teams skip. Without it, your alerter is reacting to judge noise, not real quality changes.

## Step 6 — Failure modes

| Failure | Effect | Mitigation |
|---|---|---|
| Trace writer is in the critical path | Agent latency spikes on DB write slowness | Write async with a 50 ms timeout; drop trace on timeout, increment a lost_traces counter |
| Judge model is inconsistent | Score variance masks real drops | Pin the judge model version; never auto-upgrade the judge |
| Sampling misses a category | A degradation in JOIN queries goes undetected | Stratified sampling: ensure each query category (filter, agg, join, subquery) gets at least 10 scores/day |
| Version tag is wrong | Cannot attribute a drop to a deploy | Compute prompt_hash at agent startup, inject into every trace; never rely on the model to report its own version |
| Alert fatigue | On-call ignores pages | Alert only on 15-minute rolling average, not individual scores; require two consecutive windows below threshold |

## Step 7 — Rollout

**Week 1:** Ship trace logging only. No scoring, no alerts. Run for 7 days and verify the trace table is complete and queryable. Establish the baseline sql_correct distribution by scoring the first week of traces manually (batch, not real time).

**Week 2:** Turn on online scoring at 1% sample. Tune the judge prompt against your golden set. Do not set alerts yet — you need to understand natural score variance first.

**Week 3:** Raise sampling to 5%. Set the alert threshold at baseline_avg − 0.1. Connect to your on-call rotation. The first real alert tells you something broke; fix it, then tighten the threshold to baseline_avg − 0.05.

The temptation is to start with real-time scoring on every trace. The right start is 5% sample with a well-calibrated judge. A bad judge on 100% of traces is noisier than a good judge on 5%.

---

*Next: when the team ships prompt changes daily, how do you run evals fast enough to gate each one? → [Data Agent System Design](/tags/data-agent-system-design)*
