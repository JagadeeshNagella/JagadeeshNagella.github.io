# Data Agent System Design — Blog Series Spec
*2026-12-21*

## Goal

Produce 12 blog posts in the same structure as Priyanka Vergadia's "Forward Deployed in 30 Days" series, adapted to Jagadeesh's data platform / agentic data engineering domain. One existing post needs updating. 11 new posts.

---

## Post Structure (every post)

```
---
title: "Design [X] ([specific numbers]) | Data Agent System Design"
description: "..."
pubDate: YYYY-MM-DD
heroImage: ../../assets/<slug>-hero.svg   ← archify-generated SVG
tags: ["data agents", "<pillar>", ..., "data-agent-system-design"]
---

> **TL;DR**
> - bullet 1
> - bullet 2
> - bullet 3

[Opening scenario paragraph — concrete situation, ends with the design question]

## The short answer
[3-4 bullets of core design decisions]

## Common mistakes
[2-3 bad designs people reach for first; why each fails]

## Step 1 — Scope
## Step 2 — Numbers          ← table: metric | target
## Step 3 — Data model       ← SQL DDL with comments
## Step 4 — Request path     ← Python + bash flow
## Step 5 — Evals            ← table + Python eval snippet
## Step 6 — Failure modes    ← table: failure | effect | mitigation
## Step 7 — Rollout          ← Week 1 / 2 / 3 + one non-negotiable rule

---
*Next: [preview] → [Data Agent System Design](/tags/data-agent-system-design)*
```

---

## Hero Diagram

- **Tool:** archify (`workflow`, `architecture`, `sequence`, or `dataflow` per post)
- **Output:** `src/assets/<slug>-hero.svg`
- **Quality:** `"showcase"`, readable at blog hero size
- **1 diagram per post** — replaces placeholder JPG

---

## Code Standards

- **Python:** runnable, `uv`-compatible, stdlib preferred, typed
- **SQL:** PostgreSQL DDL with inline comments
- **Bash/CLI:** exact commands, no pseudocode
- Critic agent validates all code blocks

---

## Per-Post Pipeline

```
1. Write MDX (all 7 steps + common mistakes + code)
2. archify hero SVG → src/assets/<slug>-hero.svg
3. ecc:blog-reviewer → fix all blockers + warnings
4. ecc:agent-evaluator (critic) → fix all severe issues
5. scripts/devto-publish.mjs → sync dev.to
```

---

## Posts

### Update required

| File | Change |
|---|---|
| `llm-observability-data-agents.md` | Remove "Day 2" from title + footer; add `## Common mistakes`; replace hero JPG with archify SVG |

### New posts (11)

| Slug | Title | Pillar | pubDate |
|---|---|---|---|
| `llm-eval-system-data-agents` | Design an LLM Eval System for Data Agents (Daily Schema Changes) | agentic data eng | 2026-12-24 |
| `multi-tenant-data-ai` | Design Multi-Tenant Data AI (1,000 Business Tenants, One Semantic Layer) | semantic layer | 2026-12-25 |
| `llm-batch-tagging-scale` | Design LLM Batch Tagging at Scale (500M Rows of Raw Events) | agentic data eng | 2026-12-26 |
| `cut-data-agent-llm-costs` | Cut Data-Agent LLM Costs ($400K Monthly Bill, 5 Caching Layers) | platform | 2026-12-27 |
| `low-latency-data-query-agent` | Design a Low-Latency Data Query Agent (Under 800ms Answers) | open lakehouse | 2026-12-28 |
| `llm-inference-at-scale-data` | Serve an Open-Weight Embedding Model for Semantic Search (2,000 Queries/s) | open lakehouse | 2026-12-29 |
| `semantic-layer-gateway` | Design a Semantic-Layer Gateway (40 Teams, 3 LLM Providers) | semantic layer + MCP | 2026-12-30 |
| `human-in-the-loop-data-agents` | Design Human-in-the-Loop Data Agents (Schema Migrations up to $1M Risk) | security & payments | 2026-12-31 |
| `llm-inference-fundamentals-data` | Data Agent Inference Fundamentals: Prefill, KV Cache, and 6 Concepts Every Data Engineer Needs | foundational | 2027-01-01 |
| `multi-agent-data-discovery` | Design a Multi-Agent Data Discovery Assistant (Cited Lineage Briefs) | multi-agent A2A+MCP | 2027-01-02 |
| `prompt-injection-safe-data-agent` | Design a Prompt Injection-Safe Data Agent (Analyst Assistant) | security | 2027-01-03 |

---

## Reviewer Checklist (ecc:blog-reviewer)

- [ ] 7-step structure present and complete
- [ ] `## Common mistakes` section present
- [ ] No "Day N" anywhere in title, body, or footer
- [ ] Numbers in title appear in body with context
- [ ] Hero references `../../assets/<slug>-hero.svg` (not JPG placeholder)
- [ ] All code blocks syntactically valid
- [ ] tags include `"data-agent-system-design"`
- [ ] Footer has `*Next: ... → [Data Agent System Design](/tags/data-agent-system-design)*`
- [ ] No AI tells (curly quotes, stacked triads, reveal bridges, "notably", "comprehensive", "robust")
- [ ] Word count 900–1500

## Critic Checklist (ecc:agent-evaluator)

- [ ] SQL DDL valid PostgreSQL
- [ ] Python code runnable (no undefined variables, no missing imports)
- [ ] Numbers internally consistent (title metric ↔ Step 2 table ↔ body)
- [ ] Failure modes table covers the 3 most likely production failures
- [ ] Rollout has concrete Week 1 / Week 2 / Week 3
- [ ] Common mistakes names the actual mistake, not a vague anti-pattern

---

## Constraints

- No "interview" framing
- No "Day N" numbering
- Public data + public specs only (CLAUDE.md)
- Python 3.12, uv, ruff
