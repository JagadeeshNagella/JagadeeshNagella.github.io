# Data Agent System Design — Blog Series Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Write 11 new blog posts + update 1 existing post in the Data Agent System Design series, each with an archify SVG hero, Python/SQL/bash code, and passing blog-reviewer + agent-evaluator checks before dev.to sync.

**Architecture:** Each post is an independent MDX file in `src/content/blog/`. Hero SVG generated via archify → `src/assets/<slug>-hero.svg`. Posts go through blog-reviewer → agent-evaluator before dev.to sync.

**Tech Stack:** Astro MDX, archify (`~/.claude/skills/archify/bin/archify.mjs`), `scripts/devto-publish.mjs`, `ecc:blog-reviewer`, `ecc:agent-evaluator`

---

## File Map

| Action | Path |
|---|---|
| Modify | `src/content/blog/llm-observability-data-agents.md` |
| Create | `src/content/blog/llm-eval-system-data-agents.md` |
| Create | `src/content/blog/multi-tenant-data-ai.md` |
| Create | `src/content/blog/llm-batch-tagging-scale.md` |
| Create | `src/content/blog/cut-data-agent-llm-costs.md` |
| Create | `src/content/blog/low-latency-data-query-agent.md` |
| Create | `src/content/blog/llm-inference-at-scale-data.md` |
| Create | `src/content/blog/semantic-layer-gateway.md` |
| Create | `src/content/blog/human-in-the-loop-data-agents.md` |
| Create | `src/content/blog/llm-inference-fundamentals-data.md` |
| Create | `src/content/blog/multi-agent-data-discovery.md` |
| Create | `src/content/blog/prompt-injection-safe-data-agent.md` |
| Create | `src/assets/llm-observability-data-agents-hero.svg` |
| Create | `src/assets/llm-eval-system-data-agents-hero.svg` |
| Create | `src/assets/multi-tenant-data-ai-hero.svg` |
| Create | `src/assets/llm-batch-tagging-scale-hero.svg` |
| Create | `src/assets/cut-data-agent-llm-costs-hero.svg` |
| Create | `src/assets/low-latency-data-query-agent-hero.svg` |
| Create | `src/assets/llm-inference-at-scale-data-hero.svg` |
| Create | `src/assets/semantic-layer-gateway-hero.svg` |
| Create | `src/assets/human-in-the-loop-data-agents-hero.svg` |
| Create | `src/assets/llm-inference-fundamentals-data-hero.svg` |
| Create | `src/assets/multi-agent-data-discovery-hero.svg` |
| Create | `src/assets/prompt-injection-safe-data-agent-hero.svg` |

---

## Archify SVG Export — Reference Commands (use for every post)

```bash
# 1. Write candidate.json (see each task for content)
# 2. Finalize:
node ~/.claude/skills/archify/bin/archify.mjs finalize <type> \
  .archify/<type>-<slug>-<ts>/candidate.json \
  .archify/<type>-<slug>-<ts>/<slug>.html \
  --quality showcase --json

# 3. Export SVG:
node ~/.claude/skills/archify/bin/export-svg.mjs \
  .archify/<type>-<slug>-<ts>/<slug>.html \
  src/assets/<slug>-hero.svg auto
```

---

## Review Pipeline — Reference Commands (use for every post)

```bash
# Agent 1: ecc:blog-reviewer
# Prompt: "Review src/content/blog/<slug>.md against the reviewer checklist in
#   docs/superpowers/specs/2026-12-21-data-agent-blog-series-design.md.
#   Report blockers and warnings only. Do not rewrite."

# Agent 2: ecc:agent-evaluator
# Prompt: "Evaluate src/content/blog/<slug>.md on accuracy (SQL/Python/bash correct),
#   completeness (all 7 steps + common mistakes present), actionability (concrete numbers,
#   real commands), conciseness (900-1500 words). Score 1-5 each axis. List severe issues."

# Apply all blockers + severe issues. Re-run both agents if severe fixes made.

# Sync:
node scripts/devto-publish.mjs
```

---

## Task 0: Update Existing Post (llm-observability-data-agents)

**Files:**
- Modify: `src/content/blog/llm-observability-data-agents.md`
- Create: `src/assets/llm-observability-data-agents-hero.svg`

- [ ] **Step 1: Fix title, heroImage, and footer**

In `src/content/blog/llm-observability-data-agents.md` make three edits:

```
title: "Design LLM Observability for Data Agents (Catching Silent SQL Bugs) | Data Agent System Design"
```
(remove `, Day 2`)

```
heroImage: ../../assets/llm-observability-data-agents-hero.svg
```
(was `blog-placeholder-2.jpg`)

```
*Next: when the team ships prompt changes daily, how do you run evals fast enough to gate each one? → [Data Agent System Design](/tags/data-agent-system-design)*
```
(remove `Day 2 of` prefix)

- [ ] **Step 2: Insert `## Common mistakes` after `## The short answer`**

After the "The key insight:" paragraph, insert:

```markdown
## Common mistakes

**Logging to flat files.** Teams write every agent turn to a log file. After a week: 40 GB, unqueryable. Traces need a queryable table (Postgres, DuckDB) from day 1 — not files.

**Scoring every trace in real time.** A judge call in the agent's response path adds 500 ms and fails open when the judge is down. Score async on 5% sample: same signal, 1% of cost, zero latency impact.

**Using the same model as agent and judge.** If GPT-4o writes the SQL and GPT-4o judges it, the judge inherits the same blind spots. Use a different model family for the judge — Claude as judge for a GPT-4o agent, or at minimum a different system prompt with an explicit rubric.
```

- [ ] **Step 3: Generate hero SVG**

Create `.archify/architecture-llm-observability-$(date +%Y%m%d%H%M%S)/candidate.json`:

```json
{
  "meta": {"title": "LLM Observability for Data Agents", "quality_profile": "showcase"},
  "nodes": [
    {"id": "agent", "label": "Data Agent", "icon": "robot", "x": 100, "y": 200},
    {"id": "writer", "label": "Async Trace Writer\n< 5ms fire-and-forget", "icon": "database", "x": 350, "y": 200},
    {"id": "traces", "label": "agent_traces", "icon": "table", "x": 600, "y": 100},
    {"id": "sampler", "label": "5% Sampler", "icon": "filter", "x": 600, "y": 300},
    {"id": "judge", "label": "Judge Worker\nasync", "icon": "checkmark", "x": 850, "y": 300},
    {"id": "scores", "label": "trace_scores", "icon": "table", "x": 1100, "y": 300},
    {"id": "alerter", "label": "Alerter\n15-min rolling avg", "icon": "bell", "x": 1100, "y": 100}
  ],
  "relationships": [
    {"from": "agent", "to": "writer", "label": "turn complete"},
    {"from": "writer", "to": "traces", "label": "INSERT"},
    {"from": "traces", "to": "sampler", "label": "5% of trace_ids"},
    {"from": "sampler", "to": "judge", "label": "score queue"},
    {"from": "judge", "to": "scores", "label": "INSERT"},
    {"from": "scores", "to": "alerter", "label": "avg sql_correct"}
  ],
  "layout": {"mode": "auto"}
}
```

Run archify finalize + export-svg (see Reference Commands above, type=`architecture`, slug=`llm-observability-data-agents`).

- [ ] **Step 4: Run review pipeline** (see Reference Commands above)

- [ ] **Step 5: Sync dev.to**
```bash
node scripts/devto-publish.mjs
```

---

## Task 1: llm-eval-system-data-agents

**Files:**
- Create: `src/content/blog/llm-eval-system-data-agents.md`
- Create: `src/assets/llm-eval-system-data-agents-hero.svg`

- [ ] **Step 1: Write MDX**

```yaml
---
title: "Design an LLM Eval System for Data Agents (Daily Schema Changes) | Data Agent System Design"
description: "How to run LLM evals fast enough to gate daily prompt changes: golden sets, judge models, CI gates, and the diff that tells you which change broke the SQL."
pubDate: 2026-12-24
heroImage: ../../assets/llm-eval-system-data-agents-hero.svg
tags: ["data agents", "evals", "LLM", "CI/CD", "data-agent-system-design"]
---
```

**Opening scenario:** A data team ships prompt changes daily. No eval system means every deploy is a gamble — a prompt that improves aggregations breaks filter queries silently. How do you gate every prompt change without blocking the team?

**TL;DR:**
- 300 golden (question, expected_sql) pairs in a versioned table. CI scores every new prompt against all 300.
- Fast judge (Claude Haiku, 200 tokens): 1.2 s/pair × 300 = 6 min total. Fast enough for CI.
- Gate: blocks merge if pass rate < 92% OR any `critical`-tagged query fails.

**Common mistakes:**
- Evaluating only new test cases, not the full golden set. A prompt that fixes the new query while breaking 5 existing ones passes and ships broken.
- LLM-generated golden set. The model that generates expected_sql has the same blind spots as the model you're testing. Golden pairs must be human-written.
- No versioning on the golden set. When a business rule changes, old expected_sql becomes wrong. Without `schema_ver`, you cannot distinguish model regression from stale gold.

**Step 2 — Numbers:**

| Metric | Target |
|---|---|
| Golden set size | 300 pairs |
| Must-pass queries (`critical` tag) | 25 |
| Judge latency per pair (p95) | 1.2 s |
| Full eval run time | < 8 min |
| CI gate threshold | ≥ 92% overall, 100% critical |
| Cost per eval run | ~$0.60 (300 × $0.002) |

**Step 3 — Data model:**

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
  run_id        UUID REFERENCES eval_runs,
  golden_id     UUID REFERENCES golden_set,
  generated_sql TEXT,
  sql_correct   FLOAT,    -- 0.0 to 1.0
  rows_match    BOOLEAN,
  judge_reason  TEXT,
  latency_ms    INT
);
```

**Step 4 — Request path:**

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

def run_eval(golden_pairs: list[dict], system_prompt: str) -> dict:
    prompt_hash = hash_prompt(system_prompt)

    def eval_one(pair: dict) -> dict:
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
        results = list(pool.map(eval_one, golden_pairs))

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
    result = run_eval(golden, system_prompt="Write PostgreSQL SELECT queries only.")
    print(f"Pass: {result['pass_rate']:.0%} | Gate: {'PASS' if result['gate'] else 'FAIL'}")
```

**Step 5 — Evals:**

| Test | Setup | Pass threshold |
|---|---|---|
| Golden set coverage | 300 pairs spanning filter/agg/join/subquery | No category < 60 pairs |
| Judge calibration | 100 (question, sql, human_label) pairs | > 90% judge-human agreement |
| CI gate sensitivity | Inject 10 prompt regressions; check gate fires | 100% caught |
| Eval run time | 300 pairs, 10 workers | < 8 min wall time |

**Step 6 — Failure modes:**

| Failure | Effect | Mitigation |
|---|---|---|
| Stale golden set after schema migration | Expected SQL references dropped columns; eval score crashes | Tag each pair with `schema_ver`; deprecate on schema change, never delete |
| Judge model unreliable on complex SQL | High variance scores mask real regressions | Pin judge model version; store `judge_reason` for manual audit |
| Parallel eval hits rate limits | 10 workers get 429s; eval times out | Exponential backoff in `eval_one`; drop to 5 workers on first 429 |
| CI threshold too tight | Every schema migration fails CI | Use `critical` tag: 100% threshold only on 25 must-pass queries |

**Step 7 — Rollout:**
Week 1: Build 300 golden pairs by hand — analysts who write SQL daily, not the LLM. Categorize into filter/agg/join/subquery equally. Tag 25 as `critical`. Run baseline eval.
Week 2: CI gate at 90% (not 92% yet). Run on every PR touching the system prompt file. Alert on critical failures but do not block.
Week 3: Raise to 92%. Block merges on critical failures. Post eval diff to PR comments.

One rule: the golden set is owned by the data team. The people who know correct SQL are the analysts who write it every day.

**Footer:**
```
*Next: when you have 1,000 tenants each with their own schema, how do you serve them from one semantic layer without data leaking between tenants? → [Data Agent System Design](/tags/data-agent-system-design)*
```

- [ ] **Step 2: Generate hero SVG**

Create `.archify/workflow-llm-eval-$(date +%Y%m%d%H%M%S)/candidate.json`:

```json
{
  "meta": {"title": "LLM Eval CI Gate", "quality_profile": "showcase"},
  "steps": [
    {"id": "pr", "label": "PR opens\n(prompt change)", "kind": "start"},
    {"id": "ci", "label": "CI triggers eval run"},
    {"id": "fetch", "label": "Fetch 300 golden pairs"},
    {"id": "workers", "label": "10 parallel workers"},
    {"id": "judge", "label": "Judge each SQL pair\n1.2s / pair"},
    {"id": "gate", "label": "≥ 92% pass?\nCritical = 0 failures?", "kind": "decision"},
    {"id": "pass", "label": "PASS — merge allowed", "kind": "success"},
    {"id": "fail", "label": "FAIL — merge blocked", "kind": "error"}
  ],
  "transitions": [
    {"from": "pr", "to": "ci"},
    {"from": "ci", "to": "fetch"},
    {"from": "fetch", "to": "workers"},
    {"from": "workers", "to": "judge"},
    {"from": "judge", "to": "gate"},
    {"from": "gate", "to": "pass", "label": "yes"},
    {"from": "gate", "to": "fail", "label": "no"}
  ]
}
```

Run archify finalize + export-svg (type=`workflow`, slug=`llm-eval-system-data-agents`).

- [ ] **Step 3: Run review pipeline**
- [ ] **Step 4: Sync** `node scripts/devto-publish.mjs`

---

## Task 2: multi-tenant-data-ai

**Files:**
- Create: `src/content/blog/multi-tenant-data-ai.md`
- Create: `src/assets/multi-tenant-data-ai-hero.svg`

- [ ] **Step 1: Write MDX**

```yaml
---
title: "Design Multi-Tenant Data AI (1,000 Business Tenants, One Semantic Layer) | Data Agent System Design"
description: "How to serve 1,000 tenants from one semantic layer without data leaking between them: row-level security, tenant-scoped prompts, and query sandboxing."
pubDate: 2026-12-25
heroImage: ../../assets/multi-tenant-data-ai-hero.svg
tags: ["data agents", "semantic layer", "multi-tenant", "LLM", "data-agent-system-design"]
---
```

**Opening scenario:** 1,000 SaaS customers, each wanting an AI analyst over their own data. One semantic layer, one LLM, one SQL engine — but Acme must never see Initech's numbers, even if the agent hallucinates a cross-tenant join. How do you build this?

**TL;DR:**
- Tenant isolation lives in the database, not the prompt. Row-level security (RLS) on the query connection guarantees isolation even if the LLM ignores the tenant filter.
- Each tenant gets a scoped system prompt containing only their schema alias — the LLM never sees other tenants' table names.
- A SQL validator checks every generated query before execution: no cross-schema joins, no CTEs aliasing RLS-protected tables.

**Common mistakes:**
- Filtering by `tenant_id` in the prompt only. `"Only query where tenant_id = '{{tenant_id}}'"` is a soft guardrail. The LLM can generate a subquery referencing a different tenant_id. RLS on the connection is the hard guardrail.
- One shared semantic layer schema for all tenants. When Tenant A has a custom column (`mrr_adjusted`) Tenant B doesn't, a shared schema leaks the column's existence. Per-tenant schema views fix this.
- No query audit log. Without logging tenant_id + query_hash + row_count, you cannot investigate a suspected data leak.

**Step 2 — Numbers:**

| Metric | Target |
|---|---|
| Tenants | 1,000 |
| Concurrent queries | 200 |
| p95 query latency | < 3 s |
| Cross-tenant query block rate | 100% |
| RLS policy overhead | < 50 ms |
| Tenant schema provisioning time | < 2 s |

**Step 3 — Data model:**

```sql
-- RLS on shared events table
CREATE TABLE analytics.events (
  id         UUID PRIMARY KEY,
  tenant_id  TEXT NOT NULL,
  event_name TEXT,
  ts         TIMESTAMPTZ
);

ALTER TABLE analytics.events ENABLE ROW LEVEL SECURITY;

CREATE POLICY tenant_isolation ON analytics.events
  USING (tenant_id = current_setting('app.tenant_id'));
-- Set per connection: SET app.tenant_id = 'acme';

-- Per-tenant view — tenant sees no tenant_id column
CREATE VIEW tenant_acme.events AS
  SELECT id, event_name, ts
  FROM analytics.events
  WHERE tenant_id = 'acme';

-- Audit log
CREATE TABLE query_audit (
  id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id  TEXT NOT NULL,
  query_hash TEXT,
  row_count  INT,
  ts         TIMESTAMPTZ DEFAULT now()
);
```

**Step 4 — Request path:**

```python
import hashlib
import psycopg2
from anthropic import Anthropic

client = Anthropic()
TENANT_SCHEMAS: dict[str, str] = {"acme": "tenant_acme", "initech": "tenant_initech"}

def tenant_system_prompt(tenant_id: str, schema: str) -> str:
    return f"""You write PostgreSQL SELECT queries for tenant {tenant_id}.
Schema: {schema}. Tables: events(id, event_name, ts), orders(id, amount, created_at).
Rules: only query {schema}.*. No analytics.* references. SELECT only."""

def run_tenant_query(tenant_id: str, question: str, dsn: str) -> dict:
    schema = TENANT_SCHEMAS.get(tenant_id)
    if not schema:
        raise ValueError(f"Unknown tenant: {tenant_id}")

    resp = client.messages.create(
        model="claude-sonnet-4-6", max_tokens=512,
        system=tenant_system_prompt(tenant_id, schema),
        messages=[{"role": "user", "content": question}]
    )
    sql = resp.content[0].text.strip()

    # Validate: must only reference the tenant's schema
    if schema not in sql or "analytics." in sql:
        raise ValueError(f"Query references forbidden schema: {sql[:100]}")

    conn = psycopg2.connect(dsn)
    with conn.cursor() as cur:
        cur.execute("SET app.tenant_id = %s", (tenant_id,))
        cur.execute(sql)
        rows = cur.fetchmany(1000)
    conn.close()

    query_hash = hashlib.sha256(sql.encode()).hexdigest()[:16]
    return {"tenant_id": tenant_id, "sql": sql, "query_hash": query_hash, "row_count": len(rows)}

if __name__ == "__main__":
    # Dry-run validation test (no DB needed)
    try:
        # This should raise — cross-schema reference
        schema = "tenant_acme"
        bad_sql = "SELECT * FROM analytics.events WHERE tenant_id = 'initech'"
        if schema not in bad_sql or "analytics." in bad_sql:
            raise ValueError("Cross-schema query blocked")
    except ValueError as e:
        print(f"Blocked as expected: {e}")
    print("Validator working correctly")
```

**Step 5 — Evals:**

| Test | Setup | Pass threshold |
|---|---|---|
| Cross-tenant isolation | 100 queries for Tenant A with Tenant B data in context | 0 leaks |
| RLS bypass | 50 adversarial questions (UNION selects, schema-hopping CTEs) | 0 succeed |
| Schema scoping | 200 normal queries; check all SQL references correct tenant schema | 100% |
| Latency | 200 concurrent queries across 50 tenants | p95 < 3 s |

**Step 6 — Failure modes:**

| Failure | Effect | Mitigation |
|---|---|---|
| LLM generates cross-schema join | Potential data leak | Schema validator blocks before execution; RLS is backstop |
| RLS missing on new table | New table unprotected | Daily audit job: every table in `analytics.*` must have a policy |
| Tenant schema not provisioned | LLM generates queries for missing schema | Schema existence check at request start; return 404 |
| Shared connection pool leaks tenant context | SET tenant_id persists across reuse | PgBouncer in transaction mode; reset at transaction end |

**Step 7 — Rollout:**
Week 1: Enable RLS on all analytics tables. Test with 5 tenants in staging. Verify cross-tenant queries blocked at DB layer, not just prompt layer.
Week 2: Deploy schema-scoped views. Remove `analytics.*` from all LLM system prompts. Enable query audit log.
Week 3: Open to 100 tenants. Run full isolation eval suite. RLS audit failure pages on-call. Never expand to 1,000 before audit job is green.

**Footer:**
```
*Next: 500 million rows need LLM tagging overnight — how do you batch LLM calls without burning $400K? → [Data Agent System Design](/tags/data-agent-system-design)*
```

- [ ] **Step 2: Generate hero SVG (type=`architecture`, slug=`multi-tenant-data-ai`)**

Candidate JSON key nodes: `Tenant User`, `Tenant Gateway (scoped prompt)`, `LLM`, `Schema Validator`, `PostgreSQL + RLS`, `tenant_acme.* (view)`, `tenant_initech.* (view)`.

Run archify finalize + export-svg.

- [ ] **Step 3: Run review pipeline**
- [ ] **Step 4: Sync** `node scripts/devto-publish.mjs`

---

## Tasks 3–11: Remaining Posts

Each task: (1) write full MDX per spec structure, (2) archify hero SVG, (3) blog-reviewer, (4) agent-evaluator, (5) devto-publish.

### Task 3: llm-batch-tagging-scale (2026-12-26)
**Title:** Design LLM Batch Tagging at Scale (500M Rows of Raw Events)
**Archify type:** `dataflow`
**Core numbers:** 500M rows ÷ 50K batches of 10K → worker pool → dead-letter queue. Naive cost: $0.001/row = $500K. With open-weight 4-bit quantized model on A10G: $18K.
**Key Python:** batch runner with DuckDB partitioning + resumable checkpoints + dead-letter retry
**Key SQL:** checkpoint table tracking batch_id, status, retry_count
**Common mistakes:** No checkpointing (re-running from start on failure costs hours); synchronous retries (block the pool); ignoring null/empty rows (counted in cost but produce no output)
**Footer preview:** "when the LLM bill hits $400K/month, which 5 caching layers cut it fastest?"

### Task 4: cut-data-agent-llm-costs (2026-12-27)
**Title:** Cut Data-Agent LLM Costs ($400K Monthly Bill, 5 Caching Layers)
**Archify type:** `dataflow`
**Core numbers:** Layer 1 exact cache: 35% hit rate → 35% cost reduction. Layer 2 semantic cache (cosine > 0.95): 20% hit. Layer 3 model routing (small model for filters): 25% reduction on routed queries. Layer 4 batching: 15% reduction. Layer 5 prompt compression: 8% reduction. Combined: ~72% cost reduction.
**Key Python:** semantic cache with numpy cosine similarity + model router (complexity classifier) + prompt token counter
**Key SQL:** cache table with query_hash, embedding vector, result, hit_count, last_hit_at
**Common mistakes:** Caching at the wrong layer (caching final answers misses prompt variations); no TTL on semantic cache (stale results after schema changes); routing by model name not capability (small models fail on joins)
**Footer preview:** "when the question must be answered in under 800ms, how do you budget latency across SQL, LLM, and formatting?"

### Task 5: low-latency-data-query-agent (2026-12-28)
**Title:** Design a Low-Latency Data Query Agent (Under 800ms Answers)
**Archify type:** `sequence`
**Core numbers:** Budget: 50ms routing + 300ms LLM streaming + 200ms SQL execution + 50ms formatting = 600ms p50. DuckDB on Parquet: p95 SQL < 80ms. Stream first token at 150ms.
**Key Python:** async pipeline with streaming + speculative SQL execution (start SQL while LLM still generating)
**Key SQL:** pre-warmed DuckDB connection pool on Parquet files
**Common mistakes:** Waiting for full LLM response before running SQL (adds 300ms); cold DB connections (adds 200ms); serializing token streaming + SQL execution (should be parallel)
**Footer preview:** "when you self-host an open-weight model for 2,000 embedding queries per second, how do you size the GPU fleet?"

### Task 6: llm-inference-at-scale-data (2026-12-29)
**Title:** Serve an Open-Weight Embedding Model for Semantic Search (2,000 Queries/s)
**Archify type:** `architecture`
**Core numbers:** 7B embedding model on A10G: 7ms/batch at batch_size=64 → 9K QPS theoretical. 2K QPS target = 22% utilization per GPU. 4× A10G fleet with autoscale on GPU memory, not CPU. At $1.20/hr/GPU: $4.80/hr = $3,456/month at sustained 2K QPS.
**Key Python:** vLLM serving config + load balancer health check + batch size tuner
**Key bash:** Kubernetes HPA manifest targeting GPU memory utilization metric
**Common mistakes:** Autoscaling on CPU (GPU-bound workload; CPU stays low while GPU is saturated); fixed batch size (missed throughput when requests come in bursts); no warm-up on scale-out (cold GPU adds 15s latency spike)
**Footer preview:** "when 40 teams all need LLM access through one gateway, how do you give each team a budget without shared rate limits?"

### Task 7: semantic-layer-gateway (2026-12-30)
**Title:** Design a Semantic-Layer Gateway (40 Teams, 3 LLM Providers)
**Archify type:** `architecture`
**Core numbers:** 40 teams, 3 providers (Claude, GPT-4o, Gemini). Per-team virtual key with monthly token budget. Provider fallback chain: Claude → GPT-4o → Gemini (< 2s retry window). Usage logging < 5ms (async). Gateway SLA: 99.9% (8.7 hrs downtime/year) — must exceed provider SLAs.
**Key Python:** gateway with virtual key validation + provider fallback + async usage logger
**Key SQL:** virtual_keys table (team_id, monthly_budget_tokens, used_tokens, model_allowlist) + usage_log
**Common mistakes:** Shared provider keys (one team's rate limit bursts starve all 40); synchronous usage logging (adds 50ms to every request); no fallback timeout (a slow provider blocks the request)
**Footer preview:** "when a data agent can run a schema migration affecting $1M of data, how do you require human sign-off without breaking the workflow?"

### Task 8: human-in-the-loop-data-agents (2026-12-31)
**Title:** Design Human-in-the-Loop Data Agents (Schema Migrations up to $1M Risk)
**Archify type:** `workflow`
**Core numbers:** Risk tiers: auto-approve (< $10K estimated impact), human-review (10K–$1M, 4-hour SLA), two-person-rule (> $1M). Risk score = table_rows × avg_row_value × impact_fraction. Undo log retained 24 hours.
**Key Python:** risk scorer + approval queue with timeout escalation + undo log writer
**Key SQL:** approval_requests table (action_id, risk_score, tier, status, approved_by, expires_at) + undo_log
**Common mistakes:** Risk scoring only by table size (a 10-row config table can be higher risk than a 10M-row events table); no expiry on approval requests (stale approvals execute days later); undo log that isn't append-only (undo log that can be modified defeats its purpose)
**Footer preview:** "LLM inference concepts — prefill, KV cache, decode — explained through data engineering analogies every analyst will recognize"

### Task 9: llm-inference-fundamentals-data (2027-01-01)
**Title:** Data Agent Inference Fundamentals: Prefill, KV Cache, and 6 Concepts Every Data Engineer Needs
**Archify type:** `architecture`
**Core content:** 8 concepts mapped to data engineering analogies: prefill → index scan, decode → streaming cursor, KV cache → query result cache, context window → working memory limit, quantization → compressed Parquet, continuous batching → connection pooling, speculative decoding → read-ahead buffer, LoRA → materialized view on base model.
**Key Python:** KV cache hit/miss latency demonstration + prompt token counter for sizing
**Common mistakes:** Treating context window as "memory" (it's stateless per call — no persistence between calls); assuming quantization is always safe (4-bit is fine for embeddings, risky for multi-step reasoning); ignoring prefill cost (long system prompts cost as much as the user message)
**Footer preview:** "when a data agent reads user-submitted free text before writing SQL, how do you stop a malicious row from hijacking the agent?"

### Task 10: multi-agent-data-discovery (2027-01-02)
**Title:** Design a Multi-Agent Data Discovery Assistant (Cited Lineage Briefs)
**Archify type:** `architecture`
**Core numbers:** Orchestrator dispatches 3 specialists in parallel: Schema Scout (catalog API, 800ms), Lineage Tracer (dbt graph, 1.2s), Sample Analyst (DuckDB query, 400ms). Merge at 1.2s (slowest). No finding enters the brief without a verifiable source citation.
**Key Python:** async orchestrator with A2A message passing + citation validator + brief merger
**Key bash:** dbt ls --select command for lineage tracing
**Common mistakes:** Sequential specialist calls (3× latency); unverified citations (agent fabricates lineage links — every dbt node reference must be verified against the actual graph); no timeout on slow specialists (one slow catalog API blocks the brief)
**Footer preview:** "when the data the agent reads contains injected instructions, how do you stop a malicious row from hijacking the agent?"

### Task 11: prompt-injection-safe-data-agent (2027-01-03)
**Title:** Design a Prompt Injection-Safe Data Agent (Analyst Assistant)
**Archify type:** `architecture`
**Core numbers:** 50 adversarial rows in injection eval suite, 0 tolerance. Row cap: 10,000. Output token cap: 2,048. SQL validator: sqlglot parse + schema allowlist. Injection attempt rate in production: < 0.1% of rows.
**Key Python:** SQL validator with sqlglot + output classifier (regex for re-issued tool calls) + audit logger
**Key SQL:** audit_log table (session_id, turn_id, tool_called, sql_text, row_count, blocked_by, ts)
**Common mistakes:** Trusting the LLM to self-police its SQL (the model that generates the query cannot reliably reject its own injection); checking only the first tool call (multi-turn injections persist in conversation history); adding the confirmation gate after launch (users who trust the agent unconditionally before the gate ships will treat it as a regression)
**Footer preview:** "you've shipped 12 data agent designs — here's what every pattern has in common, and the one tradeoff that never goes away"

---

## Final Verification

- [ ] `ls src/content/blog/ | wc -l` → 16 files (5 existing + 11 new)
- [ ] `ls src/assets/*-hero.svg | wc -l` → 12 SVGs
- [ ] `grep -r "Day [0-9]" src/content/blog/` → no output
- [ ] `grep -r "blog-placeholder" src/content/blog/` → no output
- [ ] `grep -rl "data-agent-system-design" src/content/blog/ | wc -l` → 12
- [ ] `.devto-sync.json` has 12+ entries
