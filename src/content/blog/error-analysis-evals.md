---
title: "Read the Traces First: Error Analysis for LLM Evals, End to End"
description: "Error analysis for LLM evals, end to end: the seven-step loop, an architecture, the maths behind ~100 traces, a tested toolkit, and the anti-patterns."
pubDate: 2026-12-18
heroImage: ../../assets/error-analysis-hero.svg
tags: ["LLM evals", "error analysis", "AI agents", "observability", "trust layer"]
---

> **TL;DR**
> - Before you write any evaluator, read about 100 real traces and write down what broke. The categories you find become your eval plan. Generic scores ("helpfulness 3.8/5") cannot tell you what to fix.
> - Error analysis is a small pipeline with seven components: capture, sample, review, codebook, label matrix, triage, and a stopping rule. Each one has a contract, and each one fails in its own way.
> - Artifacts in this post: a trace schema, the maths behind "~100 traces", a stdlib-only toolkit (`error_analysis.py`), 170 passing tests, a seeded demo with real output, a Monte Carlo verification (`monte_carlo_sampling.py`), a decision function for triage, an architecture, and an 8-item checklist.

Picture a team that ships an assistant. The dashboard shows three scores: helpfulness, coherence, hallucination. All three sit near 4 out of 5. Users complain anyway. Nobody can say what to change, so the team argues about the judge prompt.

Then one person reads 100 traces in a single sitting. In the first fifteen they write the same observation four times: *the SQL ignored the pet-friendly requirement*. Nothing on the dashboard could have said that. The dashboard measured how the answers sounded. The trace shows what the system did.

**The thesis:** you cannot measure a failure you have not seen. Reading traces is not a warm-up for evals. It is how you decide what to measure.

This post is a deep dive into that step, called error analysis. It expands the [`error-analysis` skill](https://github.com/hamelsmu/evals-skills/blob/22418da/skills/error-analysis/SKILL.md) at `hamelsmu/evals-skills@22418da` (deprecated), and extends the scope of its successor, `error-discovery`. The method is Hamel Husain's and Shreya Shankar's; both skills are theirs. The codebook, the label matrix, the triage step, the stopping rule, the sample-size maths, the architecture, the toolkit, and the tests are my additions, and I mark where I go beyond the skill.

> **What changed upstream:** The original `error-analysis` skill at `hamelsmu/evals-skills@22418da` is deprecated. The current [ai-evals-course/evals-skills](https://github.com/ai-evals-course/evals-skills) repo replaces it with `error-discovery`, which differs in key ways: (1) initial sample is 15–25 items selected for diversity via K-means, not ~100; (2) goal is *discovering* failure modes, not estimating prevalence; (3) reviewer writes free-text notes only — no structured labels, no codebook, no triage, no stopping rule; (4) the skill builds a browser-based review UI backed by a Python stdlib HTTP server with no dependencies; (5) a background subagent per failure mode scans the full corpus and pushes suggestions to the UI while the human keeps reading. The deliberate extension in this post: ~100 traces instead of 15–25, to estimate how common each failure mode is, not just to find them.

## Why scores do not tell you what to fix

A generic metric answers "how good is the output, in general?" You need the opposite: "what specifically goes wrong in *this* application, how often, and where in the pipeline?"

| What the dashboard says | What reading traces says |
|---|---|
| `hallucination: 3.9 / 5` | Two different failures hide here: the reply invents a property feature (solar panels), and the reply invents user intent (a tour nobody asked for). Different root causes, different fixes. |
| `helpfulness: 4.1 / 5` | The SQL dropped the pet-friendly filter in a meaningful share of traces. The reply was fluent and wrong. |
| `coherence: 4.3 / 5` | The scheduling tool offered times that conflict with the calendar. The tool was never given the calendar. |

Illustrative values, not measurements. The pattern is the point: fluent wrong answers score well on generic rubrics. The score measures the surface of the output, and the failure is in the process that produced it.

There is a second reason to read first, which is that **people do not know their criteria until they see outputs**. Shankar and colleagues name this *criteria drift* in ["Who Validates the Validators?"](https://arxiv.org/abs/2404.12272) (UIST 2024): users need criteria to grade outputs, but grading outputs helps them define the criteria. If you write the rubric first, you will write the wrong one. If you read first, the rubric comes from evidence.

## The process on one page

Seven steps. Each produces an artifact, and each artifact is the input to the next step.

| # | Step | Artifact it produces |
|---|---|---|
| 1 | Collect ~100 representative traces | A review queue, plus the sampling seed that produced it |
| 2 | Read each trace; pass or fail; note the first thing that broke | Annotations |
| 3 | Group similar notes into 5 to 10 categories | Codebook v1 |
| 4 | Label every trace against every category | Label matrix |
| 5 | Compute failure rates | A ranked report |
| 6 | Decide what to do about each category | Triage register |
| 7 | Repeat 2 or 3 times, then again after every significant change | Codebook vN |

Qualitative researchers will recognise steps 2 and 3. Writing notes before you have categories is *open coding*, and grouping the notes is *axial coding*, both from grounded theory. Neither skill uses those terms — I am borrowing them. The discipline is the same: let the categories emerge from the data instead of imposing them.

## Architecture: seven components, one loop

Here is the system. Only the review step needs a human, and it is the step you cannot skip.

    Production / synthetic traffic
              │
              ▼
    ┌─────────────────┐   full trace per run
    │ 1. Trace store  │   (input, LLM calls, tools, retrieval, output)
    └────────┬────────┘
             │ sampling frame + seed
             ▼
    ┌─────────────────┐   random · stratified · outlier · failure-driven
    │ 2. Sampler      │──▶ review queue (~100 trace ids)
    └────────┬────────┘
             ▼
    ┌─────────────────┐   pass/fail + note + first-failure stage
    │ 3. Review UI    │──▶ annotation store
    └────────┬────────┘
             ▼
    ┌─────────────────┐   name · definition · include/exclude · version
    │ 4. Codebook     │◀─ edits: add / merge / split (logged)
    └────────┬────────┘
             ▼
    ┌─────────────────┐   one binary column per category
    │ 5. Label matrix │──▶ rates + intervals + first-failure stage counts
    └────────┬────────┘
             ▼
    ┌─────────────────┐   fix → code check → LLM judge → defer
    │ 6. Triage       │──▶ register: category, decision, owner, ticket
    └────────┬────────┘
             ├──▶ pipeline fixes (prompt, tool, code)
             ├──▶ code-based evaluators (CI)
             └──▶ LLM judges ──▶ validate against human labels
             │
             ▼
    ┌─────────────────┐
    │ 7. Stopping rule│── not saturated? ──▶ back to 2
    └─────────────────┘   saturated? ──▶ ship, then re-run on every
                          model switch, prompt rewrite, feature, incident

The contract for each component:

| Component | Takes | Produces | Typical failure |
|---|---|---|---|
| Trace store | Runs from the pipeline | Complete, redacted, versioned traces | Final output only; the failing step is missing |
| Sampler | Frame + seed + strategy | A reproducible review queue | Head-of-traffic bias; nobody can recreate the sample |
| Review UI | One trace at a time | `passed`, `note`, `first_failure_stage` | Reviewer sees a summary, not the trace |
| Codebook | Notes | Categories with definitions | Categories decided before reading; no versioning |
| Label matrix | Codebook + traces | Rates with intervals | Rates quoted without a denominator or an interval |
| Triage | Ranked categories | A decision per category | Evaluators built for failures a prompt edit would fix |
| Stopping rule | Labels in review order | "Keep reading" or "stop" | Stopping on a round number, not on discovery |

The rest of this post goes through them in order, with code from the toolkit: [`error_analysis.py`](https://jagadeeshnagella.github.io/examples/error_analysis.py), [`test_error_analysis.py`](https://jagadeeshnagella.github.io/examples/test_error_analysis.py), [`demo_error_analysis.py`](https://jagadeeshnagella.github.io/examples/demo_error_analysis.py) and [`monte_carlo_sampling.py`](https://jagadeeshnagella.github.io/examples/monte_carlo_sampling.py). Everything in it is stdlib Python.

## Component 1: Capture

The skill's instruction is to capture the *full trace*: the input, every intermediate LLM call, tool use, retrieved document, reasoning step, and the final output. The reason is simple. A reviewer who sees only the final answer can say it is wrong. Only a reviewer who sees the whole chain can say *where* it went wrong, and "where" is what you fix.

A reviewable trace, synthetic values:

```json
{
  "trace_id": "t0017",
  "run": { "prompt_version": "p14", "model": "<model-id>@<snapshot>" },
  "meta": { "segment": "luxury", "query_type": "search+schedule" },
  "input": "3 bed near the park, pets OK, under 900k, tour Saturday",
  "steps": [
    { "stage": "sql",        "text": "SELECT * FROM listings WHERE beds = 3 AND price < 900000" },
    { "stage": "retrieval",  "text": "12 rows returned" },
    { "stage": "scheduling", "text": "proposed: Sat 10:00, Sat 14:00" },
    { "stage": "answer",     "text": "Here are three great options. Tour booked." }
  ],
  "output": "Here are three great options. Tour booked."
}
```

Reading that trace, the first failure is in the `sql` step: no pet filter. Everything after it is a downstream symptom.

Rules for the trace store:

- **Every step is tagged with its `stage`.** First-failure attribution (Component 3) needs it.
- **Stamp the run.** Prompt version and `<model-id>@<snapshot>` per run, so a rate change can be traced to a change in the system. This is the same discipline as the 10-field log line in [the tool-call logging post](https://jagadeeshnagella.github.io/blog/agent-tool-call-logging/).
- **Store raw tool results, not just the model's description of them.** That post covers why: an agent's summary of a tool call is a claim, not evidence.
- **Redact at write time.** Traces contain user data. Mask by key pattern, set a retention window, and restrict who can open the review queue.
- **Keep ids stable.** Annotations, labels and the codebook all join on `trace_id`.

If you have no real traffic yet, generate it. The `generate-synthetic-data` skill builds inputs from dimension tuples (for example: query type, segment, constraint count) chosen where you expect failures, runs them through the full pipeline, and captures the traces. Synthetic traces are a bootstrap. Replace them with real ones as soon as you have them.

## Component 2: Sampling, and the maths behind "~100"

The skill says to collect about 100 traces, because that is roughly where new traces stop revealing new kinds of failures. That is an empirical rule of thumb. Here is the arithmetic that makes it believable. This part is my derivation, not the skill's.

If a failure mode shows up in a fraction *p* of traces, the chance that *n* random traces contain at least one is `1 − (1 − p)^n`. The smallest *n* that sees it with 95% probability is about `3 / p` (the "rule of three"). From the toolkit's `traces_needed` and `p_see_at_least_one`:

| Failure prevalence | Chance of seeing it in 100 traces | Traces needed for 95% |
|---|---|---|
| 10% | ~100% | 29 |
| 5% | 99% | 59 |
| 3% | 95% | 99 |
| 1% | 63% | 299 |

A Monte Carlo simulation (`monte_carlo_sampling.py`) over 10,000 trials at p = 0.03, n = 100 returns 0.952, confirming the analytic value. At p = 0.199 (the production estimate for the top failure mode in the demo below), detection probability is effectively 1.0. With three failure modes at different prevalences, the same simulation correctly identifies the top-3 priority order 74% of the time — usually right, but borderline cases need more traces. All three values come from the synthetic demo scenario with planted failure rates.

So 100 traces finds nearly every failure that touches about 3% of traffic or more, and misses more than a third of the 1% failures. That is the trade. Failures rarer than 3% are real, but for most teams the first job is the common ones. If a rare failure is costly, you find it a different way (failure-driven sampling, below), and you do not need more random traces.

**Sampling strategies** (from the skill):

| Strategy | Use when | Method |
|---|---|---|
| Random | Default starting point | Uniform over recent traces |
| Stratified | You need coverage across segments | Sample within each dimension |
| Outlier | You want unusual behaviour | Sort by length, latency or tool-call count; read the extremes |
| Failure-driven | After guardrail hits or complaints | Prioritise flagged traces |
| Uncertainty | You already have automated judges | Traces where judges disagree or are unsure |

For large volume the skill also suggests embedding the traces and clustering them (K-means) to make sure the sample is diverse.

**The trap in stratifying: your rates are no longer production rates.** A stratified sample over-represents small segments on purpose. Quote its raw failure rate as if it were the production rate and you will be wrong, in either direction. In the demo below, traffic is 70% standard, 20% luxury, 10% investor. A random 100-trace sample and a stratified one look like this:

    pool        standard 1400 (70%)   luxury 400 (20%)   investor 200 (10%)
    random      standard   83          luxury  12          investor   5
    stratified  standard   34          luxury  33          investor  33

Random gives you five investor traces. You will not learn how the assistant fails investors from five. Stratified gives you 34. To get a production estimate back, re-weight each stratum by its traffic share (`LabelMatrix.poststratified_rate` in the toolkit). It is a point estimate; a proper interval needs the stratified variance, which the sketch does not compute.

## Component 3: Review

This is the human step, and the one most teams shortcut. The skill's instructions, with the reason for each:

**Pass or fail, binary.** Not a 1 to 5 score. The question is: *did the system produce a good result?* (My reason for binary: a scale invites reviewers to hedge at 3, and it makes later aggregation meaningless.)

**Note the first thing that went wrong.** Errors cascade. If the SQL drops a filter, the reply built on those rows is wrong too, but fixing the SQL fixes both. Chasing every symptom in a trace multiplies your categories and hides the root cause. In the toolkit this is `first_failure_stage`:

```text
t0017: sql stage    -> missing pet-friendly filter        (record this as the first failure)
       answer stage -> "tour booked" with no booking      (a second problem; the labels in Component 5 can still capture it)
```

**Write observations, not explanations.** "SQL missed the budget constraint" is an observation. "The model probably did not understand the budget" is a guess about a cause you cannot see, and it will bias the grouping step.

**Do not start with a failure list.** A pre-defined list produces confirmation bias: you find what you were told to look for. If the reviewer is stuck, prompt with common types (made-up facts, malformed output, ignored requirements, wrong tone, tool misuse), but only to unstick, not to pre-sort.

**The domain expert reads the first 30 to 50 themselves.** An LLM can help later, but the first batch grounds the categories in what the business actually considers wrong. A model cannot supply that.

The annotation template from the skill, with synthetic rows:

| Trace ID | What went wrong | Pass/Fail |
|---|---|---|
| 001 | Missing filter: pet-friendly requirement ignored in SQL | Fail |
| 002 | Proposed unavailable times despite calendar conflicts | Fail |
| 003 | Casual tone for a luxury client; wrong property type | Fail |
| 004 | - | Pass |

The review surface matters more than it looks. A spreadsheet works. A purpose-built page (one trace at a time, Pass and Fail buttons, a notes field, keyboard shortcuts, the full trace rendered readably) works better, and the `build-review-interface` skill exists for exactly that. Reviewer fatigue is real, and a slow interface produces shallow notes.

## Component 4: The codebook

*My addition — error-discovery uses free-text notes with no structured codebook.*

After 30 to 50 traces, start grouping. Do not wait for all 100: early grouping sharpens what you look for in the rest. Read the notes, group similar ones, **split notes that look alike but have different root causes**, and give each category a name and a one-sentence definition.

The skill's own examples of when to split and when to group:

- **Split:** "made up property features (solar panels)" and "made up client activity (scheduled a tour nobody requested)". One fabricates external facts, the other fabricates user intent. Different causes, different fixes.
- **Group:** "missing bedroom filter", "missing pet-friendly filter" and "missing price filter" are one thing: **Missing Query Constraints**.

**LLM-assisted clustering** is allowed after the human has read 30 to 50 traces. The skill's prompt asks for 5 to 10 categories, each with a name, a one-sentence definition and the annotations that belong to it. Then review the output yourself, because LLMs cluster by surface similarity: they will group "app crashes" with "login is slow" because both mention login.

**Good categories are distinct, clear enough that someone else could apply them consistently, and actionable.** Aim for 5 to 10.

My addition: treat the codebook as a **versioned artifact**, not a document. Every merge and split gets a version number and a log line. Otherwise you cannot tell, a month later, whether the failure rate fell because the system improved or because the definitions loosened. In the toolkit:

```python
class Codebook:
    def merge(self, names, into, definition): ...   # same root cause
    def split(self, name, into): ...                # different root causes; needs >= 2 targets
    def _bump(self, what):
        self.version += 1
        self.history.append(f"v{self.version}: {what}")
```

And the label matrix refuses a label that is not in the current codebook, so a stale name left over from before a merge fails loudly instead of quietly creating a phantom column:

```python
def label(self, trace_id, categories):
    cats = set(categories)
    unknown = cats - set(self.codebook.categories)
    if unknown:
        raise KeyError(f"not in codebook v{self.codebook.version}: {sorted(unknown)}")
    self.rows[trace_id] = cats
```

A useful codebook entry has four fields: a **name**, a **definition**, an **include** note ("what counts") and an **exclude** note ("what looks similar but is a different category"), plus two or three example trace ids. The include and exclude lines are what let a second reviewer label the same way.

## Component 5: The label matrix and the rates

*My addition — error-discovery uses free-text notes only.*

Go back through all traces and apply a binary label for each category. One row per trace, one column per category. Use a spreadsheet, an annotation app, or a script.

Two properties to keep straight:

1. **A trace can carry several labels.** Category rates therefore do not sum to the fail rate. In the demo, 38 of 100 traces fail but the category counts sum to 43, because several traces carry more than one label.
2. **A rate without a denominator and an interval is not a finding.** With n = 100, a rate of 9% (9 of 100) has a 95% Wilson interval of [4.8%, 16.2%]. That is wide. The toolkit uses Wilson rather than the normal approximation because, at this n and at small k, the normal interval is poor and can dip below zero:

```python
def wilson_interval(k, n, z=1.96):
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))
```

What the width means in practice: with 100 traces you can say "constraints are the biggest problem" when the top category is clearly ahead. You cannot say "category B (5%) is worse than category C (4%)". Their intervals overlap almost entirely. Use the rates to find the top of the list and to size the problem, not to rank neighbours.

**Attribute by first-failure stage as well.** A second table, counting failing traces by the earliest stage that broke, tells you which part of the pipeline to open first. It is separate from category rates: two categories can sit in the same stage (fabrication and tone both live in the `answer` stage), and you still fix them separately because their root causes differ.

## Component 6: Triage, or what to do about each category

*My addition — error-discovery has no triage step.*

This is where error analysis earns its keep, and where teams most often skip a step. The skill's order is strict:

**1. Can we just fix it?** Many failures do not need an evaluator at all:

- The prompt never asked for it. (The email never includes photo links because nothing told it to.) Add the instruction.
- A tool is missing or misconfigured. (The user wants to reschedule; no reschedule tool is exposed.) Add the tool.
- An engineering bug in retrieval, parsing or integration. Fix the code.

If a clear fix resolves the failure, do that first. Only failures that persist after the fix need an evaluator.

**2. Is an evaluator worth the effort?** Building and maintaining one has a real cost. Ask whether the failure is frequent enough to matter, what it costs the business when it happens (a rare failure that loses revenue can outrank a frequent annoyance), and whether anyone will actually use the evaluator to change the system, or whether it is checkbox work.

**3. If yes: code before judge.** Anything objective (regex, parsing, schema validation, an execution check) should be a code-based check. Use an LLM judge only for failures that need interpretation. Critical requirements such as safety or compliance may warrant an evaluator even after the prompt is fixed, as a guardrail.

I encoded that order as a function. The order is the point: fix, then worth-it, then code-versus-judge.

```python
def triage(t: TriageInput, min_rate: float = 0.05) -> Action:
    if t.obvious_fix and not t.fix_applied_and_persists:
        return Action.FIX
    worth_it = t.will_iterate and (t.rate >= min_rate or t.severity >= 4 or t.guardrail)
    if not worth_it:
        return Action.DEFER
    return Action.CODE_CHECK if t.objective else Action.JUDGE
```

The `min_rate = 0.05` is a default I picked, and you should tune it. It is not part of the skill. The severity scale (1 for annoying, 5 for money, safety or compliance) is also mine. The tests pin the behaviours that matter: an obvious fix always comes before an evaluator, a rare-but-costly failure still earns one, and a guardrail earns one even when it is rare.

A second helper ranks by expected pain instead of rate alone, so a rare, costly failure does not sink below a frequent, harmless one:

```python
def priority(r: Rate, severity: int) -> float:
    return r.rate * severity
```

When a category does need a judge, hand it to `write-judge-prompt`, then calibrate the judge against your human labels with `validate-evaluator`. The traces you just labelled are the raw material for that calibration. Be careful about one thing there: the raw failure rate a judge reports is biased by its own error rates, so validate before you trust it.

## Component 7: Iterate, and know when to stop

Expect two or three rounds. After each: merge categories that overlap, split ones that are too broad, clarify definitions where a reviewer hesitated, and re-label with the refined set.

**Stopping rule (my addition):** stop when new traces stop revealing new kinds of failure. Roughly, about 100 traces reviewed with no new failure type in the last 20. I turned it into a function over labels *in review order*, because it measures discovery, not totals:

```python
def saturation(ordered_labels, window=20, minimum=100) -> Saturation:
    seen, last_new = set(), -1
    for i, cats in enumerate(ordered_labels):
        new = set(cats) - seen
        if new:
            last_new = i
            seen |= new
    reviewed = len(ordered_labels)
    since = reviewed - 1 - last_new if last_new >= 0 else reviewed
    return Saturation(reviewed, len(seen), since, reviewed >= minimum and since >= window)
```

One thing I learned writing it: **saturation depends on codebook granularity.** Measured on the eight fine-grained round-1 categories in the demo, the last new category appeared 77 traces before the end — saturated (window requires 20). After merging to five, it is 93 — still saturated. Both views are saturated here, which is a good sign at n=100. But on a richer codebook the fine view will often saturate later. Run the stopping check on the finer labels, then merge.

A Monte Carlo simulation over 1,000 trials with the demo's five-category codebook (planted synthetic data) gives: mean traces to saturation 100.7, P(saturated by n=100) = 0.924. The rule holds about 92% of the time at exactly 100 traces; for the other 8% you need a few more.

**When to run the whole loop again.** Not once. After every significant change:

| Trigger | Why |
|---|---|
| New feature | New code paths have failures you have not seen |
| Prompt rewrite | Fixes some failures, creates others |
| Model switch | Failure profiles differ between models |
| Production metric drop | Something changed; find out what |
| Incident | A failure got through; add it to the codebook |

## Worked example: the toolkit on 2,000 synthetic traces

Everything above, run end to end. [`demo_error_analysis.py`](https://jagadeeshnagella.github.io/examples/demo_error_analysis.py) builds a 2,000-trace pool for the property-search assistant, plants eight failure modes at known rates, draws a 100-trace stratified sample, and runs the pipeline. **The data is synthetic and the failures are planted.** The numbers show the tooling working. They are not failure rates for any real system. The reviewer's pass/fail and notes are stood in for by the planted labels, because the point is the bookkeeping, not the reading. The seed (7) was fixed before the first run and not tuned.

Round 1, eight fine-grained categories, 100 traces, 38% of traces fail:

    missing pet filter             9/100   9.0%   95% CI [4.8%, 16.2%]
    double-booked calendar         6/100   6.0%   95% CI [2.8%, 12.5%]
    wrong tone                     6/100   6.0%   95% CI [2.8%, 12.5%]
    fabricated client activity     5/100   5.0%   95% CI [2.2%, 11.2%]
    fabricated feature             5/100   5.0%   95% CI [2.2%, 11.2%]
    missing bedroom filter         5/100   5.0%   95% CI [2.2%, 11.2%]
    missing price filter           5/100   5.0%   95% CI [2.2%, 11.2%]
    malformed output               2/100   2.0%   95% CI [0.6%, 7.0%]

No single category looks dominant, and that is the lesson: **fine categories split a real problem into pieces too small to see.** The three `missing ... filter` rows share a root cause (the SQL drops a requirement the user stated). Merge them, and merge the two fabrication rows, and the codebook logs it:

    v9:  merge ['missing pet filter', 'missing bedroom filter', 'missing price filter'] -> missing query constraints
    v10: merge ['fabricated feature', 'fabricated client activity'] -> fabricated content

Merging the three filter rows adds their counts: 9 + 5 + 5 = 19. That arithmetic holds only if no trace carried two distinct filter failures at once. In the synthetic demo the planted failures are non-overlapping, so the merge is exact; in real data you would want to verify the assumption before summing.

Round 2:

    missing query constraints     19/100  19.0%   95% CI [12.5%, 27.8%]
    fabricated content            10/100  10.0%   95% CI [5.5%, 17.4%]
    double-booked calendar         6/100   6.0%   95% CI [2.8%, 12.5%]
    wrong tone                     6/100   6.0%   95% CI [2.8%, 12.5%]
    malformed output               2/100   2.0%   95% CI [0.6%, 7.0%]

Now there is a clear leader. Which stage to open first, by first failure:

    sql          19
    scheduling    3
    answer       15
    format        1

Then the triage output, using re-weighted production estimates (not raw sample rates), with the decision function and severity inputs I supplied:

    missing query constraints    prod 19.9% sev 4  priority 0.79  -> CODE_CHECK
    fabricated content           prod 10.7% sev 5  priority 0.53  -> JUDGE
    double-booked calendar       prod  9.1% sev 5  priority 0.46  -> CODE_CHECK
    wrong tone                   prod  5.9% sev 2  priority 0.12  -> JUDGE
    malformed output             prod  0.9% sev 3  priority 0.03  -> DEFER

Read it as a plan. Constraints are objective (does the SQL contain the filter the user named?), so write a code check. Fabrication needs interpretation, so write a judge and validate it. Double-booking is flagged as a guardrail — a booking conflict costs the user real time, so it gets a code check regardless of rate. Malformed output is deferred.

**Two honest caveats the demo surfaced:**

1. **Stratified rates are not production rates.** Wrong tone: raw stratified rate 6.0%, production estimate 5.9% — close because tone failures are roughly evenly distributed across segments. For missing query constraints: raw 19.0%, production estimate 19.9% — slightly higher because missing-constraint failures are slightly more concentrated in the investor segment, which stratification over-represents. Neither difference is dramatic at this n, but the direction matters for borderline triage calls.
2. **The triage threshold is a judgement call.** Wrong tone gets a JUDGE action at severity 2 because its re-weighted rate (5.9%) clears the 5% default. Raise severity to 3 and it would rank higher than double-booked calendar. Borderline categories like that deserve a conversation, not a function call. The function makes the reasoning explicit and repeatable; it does not replace the decision.

## Quality attributes

| Attribute | What it means here | How to get it |
|---|---|---|
| **Reproducibility** | Someone else can recreate the sample and the numbers | Record the sampling frame, strategy and seed; version the codebook; stamp traces with prompt and model versions |
| **Consistency** | A second reviewer labels the same way | Include/exclude notes per category; have two people label the same 20 traces and compare. Disagreement means the definition is vague, not that a reviewer is wrong |
| **Reviewer throughput** | The human step does not collapse | One trace per screen, full trace rendered readably, keyboard shortcuts, notes field. A bad interface produces shallow notes |
| **Privacy** | Traces hold user data | Redact at write time, restrict the review queue, set a retention window |
| **Cost** | Human attention is the scarce resource | Spend it on the first 30 to 50 traces; let an LLM help with clustering after that, and review its output |
| **Independence** | The human labels are not contaminated | Do not show reviewers a judge's verdict before they label; keep the traces you use to calibrate a judge separate from the ones you tune it on |
| **Freshness** | The codebook still describes the system | Re-run on every model switch, prompt rewrite, feature and incident |

## Where it plugs in

The components are the same whichever tools you use. Only the hooks differ.

| Where | What it gives you | Trade-off |
|---|---|---|
| A spreadsheet and a script | Fastest start; the label matrix is literally a sheet | Poor trace rendering; easy to lose the sampling seed |
| A notebook | Sampling, rates and intervals in one place | The review step is awkward; reviewers should not be reading JSON |
| A custom review page (`build-review-interface`) | One trace per screen, tuned to your data | You maintain a small app |
| Your tracing platform's annotation queue | Traces, reviewers and storage already exist | You still own the codebook and the triage logic |
| A coding agent running the skill | Walks you through each step and does the bookkeeping | You still do the reading; the agent cannot judge your domain for you |

Start with the spreadsheet. Move to a purpose-built review page when the reading starts to hurt.

## Failure modes of the process itself

The skill lists six anti-patterns. Here they are with what actually goes wrong:

| Anti-pattern | What happens | Instead |
|---|---|---|
| Brainstorming categories before reading | You find what you expected; surprises stay invisible | Read first, categorise what you find |
| Starting with a fixed category list | Confirmation bias | Let categories emerge; use common types only to unstick |
| Skipping the domain expert on the first 30 to 50 | Categories reflect what is easy to label, not what matters | The expert reads the first batch |
| Generic scores as categories ("hallucination", "helpfulness") | Nothing points at a fix | Application-specific, actionable names |
| Building evaluators before fixing the obvious | You measure a bug you could have deleted | Fix prompt gaps, missing tools and bugs first |
| Treating it as one-time | The codebook describes last quarter's system | Re-run after every significant change |

Three more I would add from building the toolkit:

- **Reporting a rate without n or an interval.** "9% fail" and "9 of 100, CI 4.8% to 16.2%" are different claims. Only the second can be wrong in a useful way.
- **Trusting a stratified sample's raw rate.** See the demo. Re-weight before you quote a production number.
- **Clustering with an LLM and accepting the result.** It groups by surface similarity. Review the groups against root causes.

## Must-dos and don'ts

**Do**

- Capture the full trace, with every step tagged by stage, and stamp it with prompt and model versions.
- Read at least the first 30 to 50 traces yourself, as the domain expert.
- Record pass or fail, plus an observation of the *first* thing that broke.
- Aim for 5 to 10 categories that are distinct, clear and actionable.
- Version the codebook; log every merge and split.
- Report each rate with its denominator and an interval.
- Re-weight stratified samples before quoting production rates.
- Triage in order: fix, then worth-it, then code check, then judge.
- Stop on discovery (nothing new in the last 20, after about 100), not on a round number.
- Re-run after every model switch, prompt rewrite, new feature and incident.

**Do not**

- Write categories before reading traces.
- Use generic scores as categories.
- Skip the domain expert on the first batch.
- Chase every downstream symptom in a cascading trace.
- Write explanations ("the model probably misunderstood") where observations belong.
- Accept an LLM's clustering without checking it against root causes.
- Build an evaluator for something a prompt edit or a missing tool explains.
- Use an LLM judge for what a regex, a schema or an execution check can decide.
- Treat the analysis as a one-off.
- Let a reviewer see a judge's verdict before they label.

## Where this does not apply

- **No traces and no way to make them.** Error analysis needs something to read. If you have no traffic, generate synthetic inputs first (and replace them later).
- **Deterministic code with unit tests.** If the failures are fully specified, write the tests. Reading traces is for systems whose failures you cannot enumerate in advance.
- **Very low volume.** If you only get a dozen runs a week, read all of them; there is no sampling problem.
- **Throwaway prototypes.** If the system will not live past the demo, the cost of the loop exceeds the value.
- **Rare, high-stakes failures.** Random sampling will not find them at 100 traces. Use failure-driven sampling or guardrails, not more reading.

## The 8-item checklist

1. Capture full traces (input, every LLM call, tool use, retrieval, output), each step tagged with its stage and stamped with prompt and model versions.
2. Draw about 100 traces with a recorded strategy and seed; stratify if traffic is skewed, and add outliers.
3. Have the domain expert read the first 30 to 50: pass or fail, and an observation of the first thing that broke.
4. Group the notes into 5 to 10 categories with definitions and include/exclude lines; version the codebook.
5. Label every trace against every category; report rates with n and a 95% interval, and re-weight if you stratified.
6. Triage each category in order: fix, then worth-it, then code check, then judge; keep guardrails for safety and compliance.
7. Check saturation on the fine-grained labels in review order: about 100 traces, nothing new in the last 20.
8. Re-run after every model switch, prompt rewrite, new feature and incident.

**Read before you measure.**

* * *

This sits at the [trust layer](https://jagadeeshnagella.github.io/about/), one step earlier than my other posts. [The tool-call logging post](https://jagadeeshnagella.github.io/blog/agent-tool-call-logging/) is about verifying what an agent did after it did it, and [the SQL smuggling benchmark](https://jagadeeshnagella.github.io/blog/sql-smuggling-bench/) is about one specific way agents go wrong. Error analysis is how you find out which of those problems you actually have.

The method comes from the [`error-analysis` skill](https://github.com/hamelsmu/evals-skills/blob/22418da/skills/error-analysis/SKILL.md) (`hamelsmu/evals-skills@22418da`, deprecated) by Hamel Husain and Shreya Shankar. Mistakes in this write-up, including the sample-size maths, the toolkit and the triage defaults, are mine.

If you are building eval harnesses for agents that touch production data, I would like to hear from you. Find me on [LinkedIn](https://www.linkedin.com/in/jagadeeswara-rao-nagella-40178815/) or [GitHub](https://github.com/JagadeeshNagella).

* * *

_Jagadeesh Nagella is a staff data engineer focused on the trust layer between agents and production data. Views are his own. All example values are synthetic._
