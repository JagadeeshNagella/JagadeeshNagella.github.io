---
title: "Design an LLM Eval System for Data Agents (Gate Daily Prompt Changes) | Data Agent System Design"
description: "How to run LLM evals fast enough to gate daily prompt changes: golden sets, judge models, CI gates, and the diff that tells you which change broke the SQL."
pubDate: 2026-12-24
heroImage: ../../assets/llm-eval-system-data-agents-hero.svg
tags: ["data agents", "evals", "LLM", "CI/CD", "data-agent-system-design"]
---

> **TL;DR**
> - 300 golden (question, expected_sql) pairs in a versioned table. CI scores every new prompt against all 300.
> - Fast judge (Claude Haiku, 200 tokens): 1.2 s/pair × 300 = 6 min total. Fast enough for CI.
> - Gate: blocks merge if pass rate < 92% OR any `critical`-tagged query fails.

A data team ships prompt changes daily. Last Tuesday they improved aggregation queries — AVG and COUNT accuracy jumped. Wednesday morning, three finance dashboards returned wrong numbers. A filter query that had worked for months now missed a date boundary. The prompt change that fixed aggregations quietly broke filters. Nobody caught it because the only test was the one new case they wrote. How do you gate every prompt change without blocking the team?

## The short answer

- 300 human-written golden pairs covering filter, aggregation, join, and subquery patterns.
- CI scores every PR against all 300. One judge model, 10 parallel workers, under 8 minutes.
- 25 queries tagged `critical` require 100% pass. Everything else gates at 92%.
- Store `judge_reason` for every failure. The diff between two eval runs shows exactly which queries regressed.

## Common mistakes

**Evaluating only new test cases.** A prompt that fixes the new query while breaking 5 existing ones passes and ships broken. The full golden set must run on every PR, not just the cases the author wrote.

**LLM-generated golden pairs.** The model that generates `expected_sql` has the same blind spots as the model you're testing. If your agent misunderstands a date range boundary, the generator likely writes the same wrong SQL. Golden pairs must be human-written — specifically by the analysts who write that SQL every day.

**No versioning on the golden set.** When a business rule changes, old `expected_sql` becomes wrong. Without `schema_ver`, a crashing eval score looks like model regression when it's actually a stale gold pair. You cannot fix what you cannot distinguish.

## Step 1 — Scope

One eval system, one purpose: gate system prompt changes before they reach production. Not benchmarking, not A/B testing models, not catching schema drift (that is a separate problem). The system prompt file is the gating trigger. Every PR that touches it runs the full eval.

Scope the golden set to match your actual query distribution. If 60% of production queries are filters, 60% of the golden set should be filters. A golden set skewed toward joins will pass prompts that break filters.

## Step 2 — Numbers

| Metric | Target |
|---|---|
| Golden set size | 300 pairs |
| Must-pass queries (`critical` tag) | 25 |
| Judge latency per pair (p95) | 1.2 s |
| Full eval run time | < 8 min |
| CI gate threshold | ≥ 92% overall, 100% critical |
| Cost per eval run | ~$0.60 (300 × $0.002) |

300 pairs × 1.2 s / 10 workers = 36 s of wall time for the generation phase. Add judge calls and overhead: 6–8 minutes total. That fits in CI without blocking PRs.

## Step 3 — Data model

```sql
CREATE TABLE golden_set (
  id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  question     TEXT NOT NULL,
  expected_sql TEXT NOT NULL,
  expected_rows INT,              -- NULL = row count not checked
  tags         TEXT[] DEFAULT '{}', -- ['critical', 'aggregation', 'filter', 'join']
  schema_ver   TEXT NOT NULL,     -- e.g. '2026-12-01' — deprecate on schema change
  created_at   TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE eval_runs (
  run_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  prompt_hash     TEXT NOT NULL,  -- SHA-256 of system prompt
  model_ver       TEXT NOT NULL,
  started_at      TIMESTAMPTZ DEFAULT now(),
  finished_at     TIMESTAMPTZ,
  total           INT,
  passed          INT,
  critical_failed INT DEFAULT 0,
  status          TEXT CHECK (status IN ('running', 'passed', 'failed'))
);

CREATE TABLE eval_results (
  result_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id        UUID NOT NULL REFERENCES eval_runs,
  golden_id     UUID NOT NULL REFERENCES golden_set,
  generated_sql TEXT,
  sql_correct   FLOAT,    -- 0.0 to 1.0
  rows_match    BOOLEAN,
  judge_reason  TEXT,
  latency_ms    INT
);
```

`prompt_hash` lets you compare two eval runs directly: same hash means same prompt, different scores means the golden set changed. Different hashes means a prompt change — that is what you are gating.

`schema_ver` on `golden_set` pairs with your database migration log. When a column drops, deprecate all pairs tagged with that `schema_ver` before the next eval run, or the score crash is a false alarm.

## Step 4 — Request path

```python
import hashlib, json, time, uuid
from concurrent.futures import ThreadPoolExecutor
from anthropic import Anthropic

client = Anthropic()

def hash_prompt(system_prompt: str) -> str:
    return hashlib.sha256(system_prompt.encode()).hexdigest()[:16]

def judge_sql(question: str, expected_sql: str, generated_sql: str) -> dict:
    resp = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=200,
        messages=[{"role": "user", "content": f"""Question: {question}
Expected SQL: {expected_sql}
Generated SQL: {generated_sql}

Does generated SQL correctly answer the question? Reply JSON only:
{{"correct": true, "reason": "one sentence"}}"""}]
    )
    return json.loads(resp.content[0].text)

def run_scoring(golden_pairs: list[dict], system_prompt: str) -> dict:
    prompt_hash = hash_prompt(system_prompt)

    def score_one(pair: dict) -> dict:
        t0 = time.monotonic()
        resp = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=512,
            system=system_prompt,
            messages=[{"role": "user", "content": pair["question"]}]
        )
        sql = resp.content[0].text.strip()
        judgment = judge_sql(pair["question"], pair["expected_sql"], sql)
        return {
            "golden_id": pair["id"],
            "sql_correct": 1.0 if judgment["correct"] else 0.0,
            "judge_reason": judgment["reason"],
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "critical": "critical" in pair.get("tags", []),
        }

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(score_one, golden_pairs))

    passed = sum(1 for r in results if r["sql_correct"] >= 0.5)
    critical_failed = sum(1 for r in results if r["critical"] and r["sql_correct"] < 0.5)
    pass_rate = passed / len(results) if results else 0

    return {
        "prompt_hash": prompt_hash,
        "total": len(results),
        "passed": passed,
        "pass_rate": pass_rate,
        "critical_failed": critical_failed,
        "gate": pass_rate >= 0.92 and critical_failed == 0,
    }

if __name__ == "__main__":
    golden = [
        {"id": "1", "question": "Total revenue last 7 days",
         "expected_sql": "SELECT SUM(amount) FROM orders WHERE created_at >= NOW() - INTERVAL '7 days'",
         "tags": ["critical", "aggregation"]},
        {"id": "2", "question": "Orders from California",
         "expected_sql": "SELECT * FROM orders WHERE state = 'CA'",
         "tags": ["filter"]},
    ]
    result = run_scoring(golden, system_prompt="Write PostgreSQL SELECT queries only.")
    print(f"Pass: {result['pass_rate']:.0%} | Gate: {'PASS' if result['gate'] else 'FAIL'}")
```

Run it:

```bash
uv run python scorer.py
# Pass: 100% | Gate: PASS
```

The `ThreadPoolExecutor` with 10 workers is the latency lever. Drop to 5 on first rate limit hit; raise to 15 if your API tier allows. The judge uses Haiku at 200 tokens — cheaper than Sonnet, fast enough, and you are not asking it to generate SQL, only to compare two strings.

## Step 5 — Evals

| Test | Setup | Pass threshold |
|---|---|---|
| Golden set coverage | 300 pairs spanning filter/agg/join/subquery | No category < 60 pairs |
| Judge calibration | 100 (question, sql, human_label) pairs | > 90% judge-human agreement |
| CI gate sensitivity | Inject 10 prompt regressions; check gate fires | 100% caught |
| Scoring run time | 300 pairs, 10 workers | < 8 min wall time |

Judge calibration deserves its own run before you go live. Take 100 pairs where you have a human label (correct / incorrect), run the judge over them, and measure agreement. Below 90% the judge is adding noise, not signal. Pin the judge model version after calibration — a model update should trigger re-calibration, not silent behavior change.

## Step 6 — Failure modes

| Failure | Effect | Mitigation |
|---|---|---|
| Stale golden set after schema migration | Expected SQL references dropped columns; score crashes | Tag each pair with `schema_ver`; deprecate on schema change, never delete |
| Judge model unreliable on complex SQL | High variance scores mask real regressions | Pin judge model version; store `judge_reason` for manual audit |
| Parallel scoring hits rate limits | 10 workers get 429s; run times out | Exponential backoff in `score_one`; drop to 5 workers on first 429 |
| CI threshold too tight | Every schema migration fails CI | Use `critical` tag: 100% threshold only on 25 must-pass queries |

The last row matters: a 92% threshold on 300 pairs means 24 failures are acceptable. That sounds loose, but it means a prompt can fix 30 aggregation queries while breaking 24 edge-case filters and still pass. The `critical` tag is the real gate. Put your most important finance, compliance, and audit queries there.

## Step 7 — Rollout

**Week 1:** Build 300 golden pairs by hand. Analysts who write SQL daily, not the LLM. Categorize into filter, aggregation, join, subquery — aim for 60–80 per category. Tag 25 as `critical`. Run the baseline score against the current production prompt. Record the baseline. If it is below 85%, fix the prompt before moving to Week 2.

**Week 2:** CI gate at 90% (not 92% yet). Run on every PR touching the system prompt file. Alert on critical failures but do not block merges. Watch for false positives — if the gate fires on a PR that is clearly correct, that is a stale golden pair or a judge calibration problem. Fix those before raising the threshold.

**Week 3:** Raise threshold to 92%. Block merges on critical failures. Post the scoring diff to PR comments — which queries passed before and fail now. That diff is the value. It tells the prompt author exactly which change broke which queries, without them having to run anything locally.

One rule: the golden set is owned by the data team. The people who know correct SQL are the analysts who write it every day. When a business rule changes, they update the expected SQL. When a new query pattern ships, they add it. The golden set is not a one-time artifact — it is the living definition of what correct means for your data agent.

---

*Next: when you have 1,000 tenants each with their own schema, how do you serve them from one semantic layer without data leaking between tenants? → [Data Agent System Design](/tags/data-agent-system-design)*
