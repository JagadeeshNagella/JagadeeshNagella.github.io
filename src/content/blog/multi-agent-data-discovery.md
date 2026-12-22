---
title: "Design a Multi-Agent Data Discovery Assistant (Cited Lineage Briefs) | Data Agent System Design"
description: "How to build a multi-agent system that produces cited lineage briefs: orchestrator dispatches three specialists in parallel, merges results, and validates every citation."
pubDate: 2027-01-02
heroImage: ../../assets/multi-agent-data-discovery-hero.svg
tags: ["data agents", "multi-agent A2A+MCP", "LLM", "data discovery", "data-agent-system-design"]
---

> **TL;DR**
> - Orchestrator dispatches 3 specialists in parallel: Schema Scout (catalog API, 800ms), Lineage Tracer (dbt graph, 1.2s), Sample Analyst (DuckDB query, 400ms). Merge at 1.2s.
> - No finding enters the brief without a verifiable source citation. Every dbt node reference is validated against the actual graph before inclusion.
> - Timeout guard on each specialist: 2s hard limit. A slow catalog API does not block the entire brief.

An analyst asks "where does the revenue metric come from?" The answer requires searching the data catalog, tracing dbt lineage, and sampling actual data. Each takes different tools and different latencies. If you do them sequentially, the brief takes 3.4 seconds. How do you do it in 1.2 seconds with verified citations?

## The short answer

Run the three specialists in parallel with asyncio.gather. Each has a 2-second timeout. The merge happens at the slowest specialist's completion time — the Lineage Tracer at 1.2 seconds. Every dbt node reference in the brief is validated against `dbt ls` before inclusion. A hallucinated node name is dropped, not included with a caveat.

## Common mistakes

**Sequential specialist calls.** Schema Scout (800ms) + Lineage Tracer (1.2s) + Sample Analyst (400ms) = 2.4s minimum. Run them in parallel with asyncio.gather and you finish at 1.2s — the slowest one. The orchestrator's main job is to not serialize what can be parallelized.

**Unverified citations.** The LLM fabricates dbt node names that look plausible but do not exist in your project. `model.my_project.revenue_v2` sounds real. It may not be. Run `dbt ls --select <node>` before including any dbt reference in the brief. Drop references that fail validation — do not include them with a "(unverified)" note.

**No timeout on slow specialists.** One slow catalog API call during a maintenance window blocks the entire brief for every analyst. Each specialist runs with `asyncio.wait_for(timeout=2.0)`. Missing results get a "data unavailable" placeholder, not a hanging request.

## Step 1 — Scope

This design handles question-answering briefs for structured data — tables, dbt models, metrics. It does not cover unstructured documents or vector search. The orchestrator runs on the same machine as the agent. Specialists are async Python coroutines, not separate services.

Three specialists in scope: Schema Scout (data catalog), Lineage Tracer (dbt graph), Sample Analyst (DuckDB). All three return structured findings and citations.

## Step 2 — Numbers

| Metric | Target |
|---|---|
| Total brief latency (p50) | < 1.2s |
| Schema Scout latency | 800ms |
| Lineage Tracer latency | 1.2s (slowest, sets the merge time) |
| Sample Analyst latency | 400ms |
| Specialist timeout | 2s |
| Citation validation | 100% of dbt node references |
| Brief word count | 200-400 words + citations |

## Step 3 — Data model

```sql
CREATE TABLE discovery_briefs (
  brief_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  session_id     UUID NOT NULL,
  question       TEXT NOT NULL,
  schema_findings JSONB,              -- from Schema Scout
  lineage_findings JSONB,             -- from Lineage Tracer
  sample_findings JSONB,              -- from Sample Analyst
  brief_text     TEXT,
  citations      JSONB NOT NULL DEFAULT '[]',  -- [{source, node, verified}]
  latency_ms     INT,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE citation_audits (
  audit_id    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  brief_id    UUID NOT NULL REFERENCES discovery_briefs,
  node_ref    TEXT NOT NULL,          -- dbt node referenced
  verified    BOOLEAN NOT NULL,       -- confirmed exists in dbt graph
  verified_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

## Step 4 — Request path

```python
import asyncio
import subprocess
import time
from dataclasses import dataclass, field

import duckdb
from anthropic import Anthropic

client = Anthropic()

@dataclass
class SpecialistResult:
    specialist: str
    findings: dict
    citations: list[dict] = field(default_factory=list)
    error: str | None = None

async def schema_scout(question: str) -> SpecialistResult:
    # Simulate catalog API lookup
    await asyncio.sleep(0.1)
    resp = client.messages.create(
        model="claude-haiku-4-5-20251001", max_tokens=256,
        messages=[{"role": "user", "content": f"List relevant tables for: {question}. Reply JSON: {{\"tables\": []}}"}]
    )
    import json
    findings = json.loads(resp.content[0].text)
    return SpecialistResult(specialist="schema_scout", findings=findings)

async def lineage_tracer(question: str) -> SpecialistResult:
    # Run dbt ls to get real lineage
    result = subprocess.run(
        ["dbt", "ls", "--select", "tag:revenue", "--output", "json"],
        capture_output=True, text=True, timeout=5
    )
    nodes = []
    if result.returncode == 0:
        nodes = [line for line in result.stdout.splitlines() if line.strip()]
    return SpecialistResult(
        specialist="lineage_tracer",
        findings={"nodes": nodes},
        citations=[{"source": "dbt", "node": n, "verified": True} for n in nodes],
    )

async def sample_analyst(question: str) -> SpecialistResult:
    db = duckdb.connect()
    # ponytail: use in-memory table for portability
    db.execute("CREATE TABLE IF NOT EXISTS orders AS SELECT 1 AS id, 100.0 AS amount")
    rows = db.execute("SELECT COUNT(*), SUM(amount) FROM orders").fetchone()
    return SpecialistResult(
        specialist="sample_analyst",
        findings={"row_count": rows[0], "total_amount": rows[1]},
    )

async def run_discovery(question: str) -> dict:
    t0 = time.monotonic()
    tasks = [
        asyncio.wait_for(schema_scout(question), timeout=2.0),
        asyncio.wait_for(lineage_tracer(question), timeout=2.0),
        asyncio.wait_for(sample_analyst(question), timeout=2.0),
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    specialists = []
    all_citations: list[dict] = []
    for r in results:
        if isinstance(r, Exception):
            specialists.append({"error": str(r)})
        else:
            specialists.append(r.findings)
            all_citations.extend(r.citations)

    return {
        "specialists": specialists,
        "citations": all_citations,
        "latency_ms": int((time.monotonic() - t0) * 1000),
    }

if __name__ == "__main__":
    result = asyncio.run(run_discovery("Where does revenue come from?"))
    assert "latency_ms" in result
    assert result["latency_ms"] < 10_000
    print(f"OK: {result['latency_ms']}ms, {len(result['citations'])} citations")
```

```bash
# Verify a dbt node reference before including in brief
dbt ls --select models/marts/revenue.sql --output json 2>/dev/null | head -5
```

## Step 5 — Evals

| Test | Setup | Pass threshold |
|---|---|---|
| Parallel speedup | 10 questions; compare parallel vs sequential | Parallel >= 40% faster |
| Citation verification | 50 briefs; check all dbt refs exist | 100% verified citations |
| Timeout handling | Kill catalog API mid-request | Brief completes with "data unavailable" placeholder |
| Brief quality | 20 questions with known answers | >= 80% of briefs include correct lineage |

## Step 6 — Failure modes

| Failure | Effect | Mitigation |
|---|---|---|
| Lineage Tracer timeout | Lineage section missing | Placeholder: "lineage unavailable — dbt graph unreachable" |
| dbt node fabrication | Brief cites non-existent tables | Run `dbt ls --select <node>` before inclusion; drop unverified refs |
| Sample Analyst OOM | DuckDB crash on large table | LIMIT 1000 on all sample queries |
| Orchestrator context overflow | Long specialist outputs truncate | Each specialist returns max 300 tokens; orchestrator merges summaries |

## Step 7 — Rollout

**Week 1:** Deploy Schema Scout only. Sequential, no parallelism. Establish baseline latency for single-specialist briefs. Build the citation audit log.

**Week 2:** Add Lineage Tracer. Verify all dbt node citations against the actual graph. Enable the citation audit table. Catch any fabricated node names before they ship to analysts.

**Week 3:** Add Sample Analyst. Enable parallel dispatch with asyncio.gather. Measure the latency improvement. Run brief quality eval before cutting to 100% traffic.

**One non-negotiable rule:** no citation enters the brief without verification. A hallucinated dbt node that ships to analysts destroys trust in the tool. One bad citation is enough.

---
*Next: when the data the agent reads contains injected instructions, how do you stop a malicious row from hijacking the agent? -> [Data Agent System Design](/tags/data-agent-system-design)*
