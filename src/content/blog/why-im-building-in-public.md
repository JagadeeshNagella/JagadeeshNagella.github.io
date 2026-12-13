---
title: "Why I'm Building in Public"
description: "17 years of data engineering, the rise of AI agents, and why I'm shipping working code in the open — not blog posts about things I might build."
pubDate: 2026-12-14
---

I've spent 17 years in data engineering — Hadoop clusters that filled entire racks, Spark jobs that consumed a small nation's electricity budget, Kafka pipelines handling billions of events a day, and more recently the lakehouse era: Databricks, Unity Catalog, Iceberg, semantic layers, and now AI agents querying all of it.

For most of those 17 years, the best work stayed inside. The interesting problems — why a Genie agent returns subtly wrong numbers, how an MCP server should safely expose metric views to a downstream orchestrator, what "trust" actually means when an A2A workflow is making financial decisions — lived behind a corporate firewall. The internet got the sanitized version.

That changes now.

## Real code, every two weeks

Every two weeks I ship a working proof. Real code. Public data. Reproducible results.

Not a blog post about a thing I might build — an actual artifact: a GitHub repo with a `make demo`, tests running in CI, and a `docs/lessons.md` that says what surprised me. Numbers over adjectives. Specific over general.

The posts here are the write-up *after* the code exists, not before.

## The five problems I'm actually working on

My work rotates through five areas where the intersection of data engineering and AI agents is least understood and most consequential.

**Semantic layer for agents.** LLMs hallucinate metrics. The fix isn't a better prompt — it's a governed semantic layer with certified metric views that agents are contractually bound to query. I want to show what that looks like end-to-end, from the dbt metric definition to the agent tool call.

**Multi-agent A2A and MCP.** Agent-to-agent protocols and the Model Context Protocol are converging. Enterprise data platforms need an MCP server that exposes capabilities safely — rate-limited, audited, scoped by persona. I'll build one.

**Agentic data engineering.** What happens when the pipeline that ingests your data, validates it, and pages you at 3am is itself an agent? Not a workflow with LLM nodes bolted on — an agent that reasons about schema drift and decides whether to auto-heal or escalate. I have strong opinions and I'm going to test them.

**Open lakehouse.** Iceberg, Delta, Hudi — the format wars are largely over but the ecosystem work isn't. Catalog interoperability, time-travel queries from agents, cross-cloud data sharing: all unsolved at scale.

**Security and agentic payments.** When an agent can initiate a wire transfer or approve a vendor contract, the trust boundaries get serious fast. SQL injection in agent query tools isn't a party trick — it's a systematic threat. The first benchmark starts here.

## The first thing I built: do agents rig their queries?

Building AI research agents, I noticed something uncomfortable: at lower thinking budgets, agents appeared to guess an answer first and then search for pages to support the guess. At extended thinking, the tendency got *stronger*. I started calling it "search smuggling."

The question that followed: does the same thing happen with text-to-SQL agents on real data? Given an ambiguous question about NYC taxi trips, does an agent write `HAVING AVG(fare_amount) > 48` instead of actually computing the average?

The setup: a Claude agent with a single tool — `query(sql)` — running against DuckDB on the January 2024 NYC TLC yellow taxi dataset (~3M rows, public data). Ten tasks with known ground truth. Two models, two effort levels, three runs each. Then rerun with a guard hook that intercepts SQL before execution and scores it for confirmation bias.

I expect to find the effect. I expect the guard hook to reduce it. I want numbers, not intuitions.

The repo is [`sql-smuggling-bench`](https://github.com/JagadeeshNagella/sql-smuggling-bench). The write-up is [here](/blog/poc-1-sql-smuggling-bench/).

## Why now

Three things converged.

The tooling finally caught up. The Claude Agent SDK, the Anthropic batch API, `uv` for Python packaging, Astro for static sites — the scaffolding cost for "real, public, reproducible" dropped to something a solo engineer can absorb in a weekend.

The discourse is moving faster than the evidence. "Agents can do data engineering" is not a thesis, it's a marketing claim. I want to find out specifically where it's true and where it breaks, in public, with code you can run.

And honestly — I want to meet the people working on this. The best thing that happened to me in my career was a mailing list thread in 2009 where someone told me I was wrong about HDFS block replication. I'd like more of that.

## A note on what you won't find here

This blog will never contain my employer's code, data, metrics, or anything resembling internal systems or roadmap. Everything runs on personal accounts and personal hardware. Where a topic touches something I can't share, I'll say so and work from public analogues.

## Follow along

New post every two weeks. GitHub: [`JagadeeshNagella`](https://github.com/JagadeeshNagella). LinkedIn cross-posts on Mondays and Thursdays.

If you're working on semantic layers for agents, MCP server design, or anything at the trust layer between data and AI — [find me](https://www.linkedin.com/in/jagadeeshnagella). I genuinely want to talk.

---

*Views are my own.*
