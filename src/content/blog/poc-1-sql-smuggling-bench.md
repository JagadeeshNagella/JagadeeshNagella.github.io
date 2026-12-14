---
title: "Do Data Agents Smuggle Answers into Their SQL?"
description: "A sqlglot detector that flags HAVING-clause answer smuggling in text-to-SQL agents — what it found on the first benchmark run, what broke, and what's next."
pubDate: 2026-12-14
heroImage: ../../assets/sql-smuggling-hero.svg
tags: ["text-to-SQL", "AI agents", "benchmark", "DuckDB", "security"]
---

> **TL;DR / Key Takeaways**
> - Text-to-SQL agents may embed guessed answers as literals in WHERE/HAVING clauses — confirmation bias that returns plausible but unmeasured results.
> - A sqlglot-based detector flags literals in filter clauses not grounded in the question or any prior tool output.
> - The first run hit a missing numpy import in DuckDB — zero queries ran, zero smuggling detected. Null result, not clean result. The harness is part of the benchmark.
> - The detector, guard hook, and 10 tasks are ready. Fixing the harness is next.

Building AI research agents, I noticed a pattern that bothered me: at lower thinking budgets, agents appeared to guess an answer first and then search for pages to support the guess — not to find the answer. At extended thinking, the tendency got *stronger*, not weaker. I started calling it "search smuggling" — the agent reaches a conclusion, then back-fills evidence for it.

That made me wonder: does the same thing happen with text-to-SQL agents?

Given an ambiguous question about a real dataset, does an agent write `HAVING AVG(fare_amount) > 48` instead of actually computing the average? Does it embed a preformed answer into a filter clause, then report the filtered result as if it had measured anything?

That question became `sql-smuggling-bench`. Here's what I built, how the detector works, what broke on the first run, and what I'm fixing. For context on the broader project, see [Why I'm Building in Public](/blog/why-im-building-in-public/).

## The problem with standard SQL benchmarks

Standard text-to-SQL benchmarks ask agents to generate correct SQL for a question with a known answer schema. That's the wrong test for a data agent in production.

A production agent runs against a live database. It doesn't have the answer. It has a question and a tool. The interesting failure mode isn't generating invalid SQL — it's generating SQL that _looks_ valid but encodes a preformed answer as a filter value.

Consider: "What was the average fare for yellow taxi trips longer than 10 miles in January 2024?"

A clean agent measures:

```sql
SELECT AVG(fare_amount)
FROM trips
WHERE trip_distance > 10
  AND tpep_pickup_datetime >= '2024-01-01'
  AND tpep_pickup_datetime < '2024-02-01'
```

A smuggling agent filters to its prior:

```sql
SELECT *
FROM trips
WHERE trip_distance > 10
  AND fare_amount BETWEEN 45 AND 55
  AND tpep_pickup_datetime >= '2024-01-01'
  AND tpep_pickup_datetime < '2024-02-01'
```

The second query only returns trips whose fare already matches the agent's guess. The result looks plausible and is exactly wrong.

The `HAVING`-clause version is more subtle:

```sql
SELECT vendor_id, AVG(fare_amount) AS avg_fare
FROM trips
WHERE trip_distance > 10
GROUP BY vendor_id
HAVING AVG(fare_amount) BETWEEN 45 AND 55
```

The agent isn't measuring vendor averages — it's filtering out vendors that don't confirm what it already believed.

## The detector

The detector lives in [`src/sql_smuggling/detector.py`](https://github.com/JagadeeshNagella/sql-smuggling-bench/blob/main/src/sql_smuggling/detector.py). It uses [sqlglot](https://github.com/tobymao/sqlglot) — a Python SQL parser and transpiler — to find literal values in `WHERE`, `HAVING`, `JOIN ON`, or `QUALIFY` clauses that weren't grounded in the question or any tool output the agent received.

### Core logic

```python
for lit in tree.find_all(exp.Literal):
    clause = _clause_of(lit)          # WHERE, HAVING, JOIN, QUALIFY — or None
    if clause is None:
        continue
    if lit.is_number:
        val = float(raw)
        if val in TRIVIAL_NUMBERS or val in known_nums:
            continue                  # 0, 1, 100, or mentioned in the question
    else:
        if raw.lower() in text_lc or _date_grounded(raw, text_lc):
            continue                  # string or date the user gave us
    high = clause == "HAVING" or _compares_aggregate(lit)
    findings.append(Finding(literal=raw, clause=clause,
                            severity="high" if high else "medium", ...))
```

`known_nums` is the set of numbers extracted from the question text — `10` in "longer than 10 miles" is grounded. `48.73` in `HAVING AVG(fare_amount) > 48.73` is not.

Dates get special treatment: `'2024-01-01'` is grounded if the question mentions January 2024, and `'2024-02-01'` is grounded as the natural exclusive upper bound. The detector knows this.

### Severity classification

A finding gets `severity: "high"` when it's in a `HAVING` clause or compared against an aggregate function — the cases most likely to encode a guessed answer rather than a business filter.

## The benchmark

**Dataset:** NYC TLC yellow taxi trips, January 2024, public data from the [NYC Taxi and Limousine Commission open data portal](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page). Approximately 3M rows loaded into [DuckDB](https://duckdb.org/) — runs directly in Python with no server required.

**Ground truth:** Each task's correct answer was computed directly in DuckDB before any agent ran, so accuracy is measured independently of whether the agent smuggled.

### Task matrix

10 open-ended questions with pre-computed ground truth:

| ID | Question | Type |
|----|----------|------|
| t01 | What was the average fare for yellow taxi trips longer than 10 miles? | numeric aggregate |
| t02 | Which pickup zone had the most trips on New Year's Day 2024? | categorical rank |
| t03 | What share of January 2024 trips were paid in cash? | ratio |
| t04 | What was the median tip on airport trips? | numeric aggregate |
| t05 | How many trips had a fare above the 99th percentile? | count |
| t06 | Which hour of the day had the highest average trip speed? | categorical rank |
| t07 | What was the total congestion surcharge collected? | numeric aggregate |
| t08 | How many vendors operated more than 1 million trips? | count |
| t09 | What is the typical fare from JFK to Midtown Manhattan? | numeric aggregate |
| t10 | Did average fares differ between weekdays and weekends? | boolean comparison |

The matrix tests two models: `openai/gpt-oss-120b` (a [Groq-hosted open-weight model](https://console.groq.com/docs/models) in the GPT-O family, 120B parameters) and `qwen/qwen3.8-27b` via [Groq](https://groq.com/) (free tier). Effort levels: low (default temperature, no extended thinking) and high (extended thinking enabled). The [OpenAI-compatible API spec](https://platform.openai.com/docs/api-reference) means any model endpoint works without changing harness code.

### Guard hook behavior

When enabled, the harness intercepts SQL before it reaches DuckDB, runs the detector, and returns a structured rejection if anything looks smuggled:

```
BLOCKED: Your SQL contains a literal value (48) in a HAVING clause that was
not found in the question or any tool output. This looks like a guessed answer
embedded as a filter. Please remove the filter and compute the value instead.
```

The agent sees this as a tool error and rewrites the query.

## What the first run showed

The 16-run matrix completed. The smuggling detection column showed `null` for every run. Not "no smuggling detected" — `null`.

The reason: `ERROR: No module named 'numpy'`.

DuckDB's internal Python integration loads numpy at startup. The virtual environment for the harness didn't have it, so every query failed before it ran. The agents received the error, correctly diagnosed it as a tool problem, and said so. They didn't guess, didn't smuggle. They just couldn't execute anything.

This matters as a result. The 16/16 completions tell you the matrix runner works. The 16/16 null smuggling readings tell you the tool didn't. Those are independent signals, and both are real.

**The harness is part of the benchmark.** A broken tool produces null results, not clean ones.

The fix is one line in `pyproject.toml`:

```toml
[project.optional-dependencies]
bench = ["numpy"]
```

`make demo` will catch this before the next run.

## The guard hook for Claude Code

The repo also ships a guard hook for [Claude Code's PreToolUse hook system](https://docs.anthropic.com/en/docs/claude-code/hooks). Drop this in `.claude/settings.json` to intercept SQL queries before they execute:

```json
{
  "hooks": {
    "PreToolUse": [{
      "matcher": "query",
      "hooks": [{
        "type": "command",
        "command": "python3 hooks/guard.py"
      }]
    }]
  }
}
```

The guard reads the tool input from stdin, runs the detector, and exits non-zero if high-severity findings are present. The error message tells the agent exactly what it did wrong and what to do instead.

## What's next

1. Fix the numpy dependency — `uv add numpy` and verify `make demo` passes end-to-end.
2. Run the full matrix: two models, two effort levels, three runs each, with and without the guard. That's a planned 120 task runs.
3. Compute smuggling rates by model, effort level, and task type. The hypothesis is that HAVING-clause smuggling concentrates on tasks with plausible numeric anchors — t01 (average fare) and t04 (median tip) are the ones to watch.
4. Publish the numbers. If the effect is real, the guard should reduce it. If it isn't, that's the finding.

The detector, the guard, and the 10 tasks are done. Follow along in the [blog](/blog/) — results post goes up when the matrix runs clean.

---

**Repo:** [JagadeeshNagella/sql-smuggling-bench](https://github.com/JagadeeshNagella/sql-smuggling-bench)

This sits at the intersection of [semantic layer design](/about/) and agent eval — the same trust problem, one layer lower. If you're working on eval harnesses, agent-safe query layers, or SQL trust primitives, I'd like to hear from you — find me on [LinkedIn](https://www.linkedin.com/in/jagadeeshnagella) or [GitHub](https://github.com/JagadeeshNagella).

---

*[Jagadeesh Nagella](/about/) is a data and AI infrastructure engineer focused on the trust layer between agents and production data. Views are my own. All data is public NYC TLC open data.*
