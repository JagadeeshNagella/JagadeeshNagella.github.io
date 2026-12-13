---
title: "Why I'm Building in Public"
description: "17 years of data engineering, the rise of AI agents, and why I'm shipping proofs-of-concept in the open."
pubDate: 2026-12-14
draft: true
---

I've spent 17 years in data engineering — Hadoop clusters that filled entire racks, Spark jobs that consumed a small nation's electricity budget, Kafka pipelines that handled billions of events a day, and more recently the lakehouse era: Databricks, Unity Catalog, Iceberg, semantic layers, and now AI agents querying all of it.

For most of those 17 years, the best work I did happened behind a corporate firewall. The interesting problems — why a Genie agent returns subtly wrong numbers, how an MCP server should expose metric views to a downstream orchestrator, what "trust" actually means when an A2A workflow is making financial decisions — stayed inside. The internet got the sanitised version.

That changes now.

## What "build in public" means here

Every 2 weeks I will ship a proof-of-concept. Real code. Public data. Reproducible results. Not a blog post about a thing I might build — an actual artefact: a GitHub repo with a `make demo`, tests running in CI, and a `docs/lessons.md` that says what surprised me. Numbers over adjectives. Specific over general.

The posts here are the write-up after the code exists, not before.

## The five pillars I'll be exploring

My work over the next several months rotates through five areas where I think the intersection of data engineering and AI agents is least understood and most consequential:

**1. Semantic layer for agents.** LLMs hallucinate metrics. The fix isn't a better prompt — it's a governed semantic layer with certified metric views that agents are contractually bound to query. I want to show what that looks like end-to-end, from the dbt metric definition to the agent tool call.

**2. Multi-agent A2A and MCP.** Agent-to-agent protocols (Google's A2A spec) and the Model Context Protocol (Anthropic/open) are converging. Enterprise data platforms need an MCP server that exposes capabilities safely — rate-limited, audited, scoped by persona. I'll build one.

**3. Agentic data engineering.** What happens when the pipeline that ingests your data, validates it, and pages you at 3am is itself an agent? Not a workflow with LLM nodes bolted on, but an agent that reasons about schema drift and decides whether to auto-heal or escalate. I have strong opinions here and I'm going to test them.

**4. Open lakehouse.** Iceberg, Delta, Hudi — the format wars are largely over but the ecosystem work isn't. Catalog interoperability, time-travel queries from agents, and cross-cloud data sharing are all unsolved at scale. I'll work in the open where I can.

**5. Security and agentic payments.** When an agent can initiate a wire transfer or approve a vendor contract, the trust boundaries get serious fast. I've been thinking about SQL injection in agent query tools — not as a party trick, but as a systematic threat. The first POC below starts here.

## POC 1: Do data agents rig their queries?

Dan Shapiro published a study in December 2026 showing that at low thinking budgets, AI agents guess an answer first and then search to support it 32% of the time — a bias he called "search smuggling." At extended thinking, it jumps to 79%.

I want to know if the same thing happens with text-to-SQL agents on real data. Specifically: given an ambiguous question about NYC taxi trips, does a Claude-based agent issue SQL that biases toward a preformed answer?

The setup: a Claude agent with a single tool — `query(sql)` — running against DuckDB on the January 2024 NYC TLC yellow taxi dataset (public, ~3M rows). Ten tasks with known ground truth computed directly in DuckDB. Matrix: 2–3 models × low/high thinking × 10 tasks × 5 runs. Then rerun with a guard hook that intercepts the SQL before execution and scores it for confirmation bias.

I expect to find the effect. I expect the guard hook to reduce it. I want numbers, not intuitions.

The repo is [`sql-smuggling-bench`](https://github.com/JagadeeshNagella/sql-smuggling-bench). The detector, guard hook, scorer, and 10 tasks are already written. The harness — the agent loop, the logging, the matrix runner — is next.

## Why now

Three things converged:

First, the tooling is finally good enough. The Claude Agent SDK, the Anthropic batch API, uv for Python packaging, and Astro for static blogs — the scaffolding cost for "real, public, reproducible" dropped to something a solo engineer can absorb in a weekend.

Second, I'm tired of the discourse moving faster than the evidence. "Agents can do data engineering" is not a thesis, it's a marketing claim. I want to find out specifically where it's true and where it breaks, in public, with code you can run.

Third, I want to meet the people working on this. The best thing that happened to me in my career was a Hadoop mailing list thread in 2009 where someone told me I was wrong about HDFS block replication. I'd like more of that.

## What I'm not doing

This blog will never contain Visa code, Visa data, Visa metrics, or anything resembling my employer's internal systems or roadmap. The views here are entirely my own. Everything runs on personal accounts and personal hardware.

If a post touches a topic where I have employer context that I can't share, I'll say so and work from public analogues.

## Follow along

I'll post here every 2 weeks. I'll cross-post highlights to LinkedIn on Mondays and Thursdays. The GitHub org is [`JagadeeshNagella`](https://github.com/JagadeeshNagella).

If you're working on semantic layers for agents, MCP server design, or anything at the intersection of data trust and AI — I'd genuinely like to talk. Find me on [LinkedIn](https://www.linkedin.com/in/jagadeeshnagella).

The first real post, with numbers from the SQL smuggling benchmark, goes up January 3rd.

---

*Views are my own.*
