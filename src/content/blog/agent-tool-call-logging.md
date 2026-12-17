---
title: "The Agent Says Done. The Database Says Otherwise."
description: "How to verify AI agent tool calls: the read-back pattern, a 10-field log line, an architecture, and the must-dos and don'ts."
pubDate: 2026-12-17
heroImage: ../../assets/agent-tool-call-logging-hero.svg
tags: ["AI agents", "observability", "tool calling", "trust layer"]
---

> **TL;DR**
> - A tool's HTTP 200 and the agent's "done" are not evidence that the work happened.
> - The fix is a read-back from the system of record after every write, by the returned id, with a separate credential.
> - Artifacts in this post: a 10-field log line, a 30-line wrapper you can copy, a working test suite, an architecture, and a 6-item checklist.

An agent is asked to refund order `A123` for `49.99`. It calls `create_refund`. The tool returns `HTTP 200` and `{"id": "rf_abc", "status": "created"}`. The agent reports back: "Refund created for A123." Every log line is green. A dashboard shows the call count going up.

The refund never happened.

You only find out when a customer calls. By then the agent has processed a thousand more calls, every one of them green.

**The thesis:** judge an agent by what changed in the world, not by what the agent said.

## Four ways green logs lie

Pick any one. Every one shows up in production.

| What the log says | What the database holds |
|---|---|
| `rf_abc / created` | no row at all (silent no-op) |
| `rf_abc / created` | a second row written beside the old one (duplicate) |
| `rf_abc / created` | an intent row with no amount (partial write) |
| `rf_abc / 49.99` | `rf_abc / 4.99` (wrong amount) |

And one honest false alarm, which is why `unverifiable` is its own outcome:

| What the log says | What the database holds |
|---|---|
| `rf_abc / unverifiable` | the row appears 400 ms later (eventual consistency) |

Why it happens, in short: tool wrappers swallow errors; retries are not idempotent; writes are partial or asynchronous; reads lag writes; agents summarise optimistically; context compaction drops the detail that says a step failed. Each is a separate cause, so no single fix covers them all.

A tracer records what was said. It cannot know what is true unless something reads the real state.

## How to solve it — five principles

### 1. Treat the agent's claim as a hypothesis.

What the agent said goes in the log as `agent_claim`. It is not success.

### 2. Verify against the system of record, by the returned id.

The tool's own response is not the evidence. Read the row with the id the tool returned. If a `SELECT` or a `GET` against the system of record returns what the agent intended to write, the write happened.

### 3. Use an independent verifier.

Separate, read-only credential, outside the agent's reach. If the agent (or its toolbox) can edit the verifier, it is not independent.

### 4. Fail closed.

A `mismatch` or `unverifiable` outcome blocks, retries idempotently, or escalates. Never silent success. This also means precondition guards (authority, approval, budget) run **before** the write: otherwise an agent acts with the wrong authority and gets "verified" afterwards.

### 5. Record enough to replay.

`run_id`, `step`, `args`, `raw_result`, the tool's name and version, and the read-back outcome. Enough that you can replay every call up to the failing step and only re-run the failing step live.

Four outcomes cover every call: **verified**, **mismatch**, **unverifiable**, **blocked**. `unverifiable` is never treated as success.

## The verified-write loop

Here is the shape of a single write:

```
Agent → [guard: authority / approval / budget] → Tool → System of record
          │                                        │
          │ returned id                            │
          ▼                                        ▼
      Verifier (read by id, read-only credential) ─┤
          │
   outcome? ── verified ───────── log {raw_result, verification_read}
          │── mismatch ───────── log {diff} → block / retry (idempotent) / escalate
          │── unverifiable ───── log {timeout} → treat as failure, alert
```

Caption: *the tool said yes, the database said no — so no.*

## The log line (10 fields)

Three fields per run, seven per tool call, and a separate event type for blocks.

**Per run** (written once):
- `run_id` — correlation id for the whole run
- `prompt_version` — which prompt built this agent
- `model` — `<model-id>@<snapshot>`

**Per tool call:**
- `step` — monotonic index within the run
- `tool_name` — the real function name, not "tool"
- `tool_version` — bump when the schema or behaviour changes
- `args` — redacted
- `raw_result` — the tool's own response, redacted (not evidence)
- `agent_claim` — the verbatim sentence the agent uttered after this call
- `verification_read` — `{ outcome, payload, diff? }`

**Block/cap events** have their own type with a `reason`.

Full JSON Schema: [agent-log-line.schema.json](/agent-log-line.schema.json).

A verified call looks like this — real output from the wrapper below, captured on the first run:

```json
{
  "type": "tool",
  "run_id": "run_2026_12_17_0001",
  "step": 1,
  "tool_name": "create_refund",
  "tool_version": "v1",
  "args": { "order_id": "A123", "amount": 49.99 },
  "raw_result": { "id": "rf_abc", "status": "created" },
  "verification_read": {
    "outcome": "verified",
    "payload": { "id": "rf_abc", "order_id": "A123", "amount": 49.99, "status": "created" },
    "diff": null
  }
}
```

A `mismatch` has the same shape with `outcome: "mismatch"` and a `diff` like `{"amount": {"expected": 49.99, "got": 4.99}}`.

## How to implement — the wrapper

Thirty lines of real logic, in Python, no framework. Full file, including the dataclasses and tests, is here:

- [`verified_write.py`](/examples/verified_write.py)
- [`test_verified_write.py`](/examples/test_verified_write.py)

The core:

```python
def verified_write(tool, args, spec, run_id, step,
                   tool_name, tool_version,
                   sink, idempotency,
                   guard=_no_op_guard, retries=3, base_wait=0.5):
    key = f"{run_id}:{step}"

    allowed, reason = guard(args)
    if not allowed:
        sink({"type": "block", "run_id": run_id, "step": step,
              "reason": reason, "args": redact(args)})
        raise Blocked(reason)

    cached = idempotency.get(key, args)
    result = cached or tool.call(args, idempotency_key=key)
    if cached is None:
        idempotency.put(key, args, result)

    rid = getattr(result, "id", None)
    read = None
    if rid is not None:
        for i in range(retries):
            read = spec.read_by_id(rid)
            if read is not None: break
            sleep(base_wait * (2 ** i))

    if read is None:
        vread = VerificationRead("unverifiable")
    else:
        diff = compare(spec.expected(args), read, spec.fields)
        vread = VerificationRead("verified" if not diff else "mismatch",
                                 payload=read, diff=diff or None)

    sink({"type": "tool", "run_id": run_id, "step": step,
          "tool_name": tool_name, "tool_version": tool_version,
          "args": redact(args), "raw_result": redact(result.asdict()),
          "verification_read": {"outcome": vread.outcome,
                                "payload": vread.payload, "diff": vread.diff}})

    if vread.outcome != "verified":
        raise VerificationFailed(vread.outcome, vread.diff)
    return result
```

### Idempotency rules

One line each:

- Key per `(run_id, step)`.
- Same key with the same args returns the stored result; the tool is not re-executed.
- Same key with **different** args is an error: refuse and log.
- A server error is not cached as success, so a later retry can still succeed.
- Keys expire after a retention window you pick (hours for interactive agents, days for long-running ones).

### Edge cases

- **Eventual consistency.** Bounded retry with backoff, then `unverifiable`, never `mismatch`. A silent record that appears 400 ms late is not a wrong record.
- **Reads that cost money or have side effects.** Sample instead of verifying every call.
- **Redaction and retention.** `args` and `raw_result` can hold secrets or PII. Mask by key pattern and set a retention window.
- **Large payloads.** Hash + pointer; never inline a 2 MB body into every log line.

### Test it with tools that lie

```
$ pytest public/examples/test_verified_write.py -v
...
test_honest_tool_verifies PASSED
test_lying_tool_is_unverifiable PASSED
test_duplicate_tool_mismatches PASSED
test_wrong_amount_mismatch_has_diff PASSED
test_slow_readback_eventually_verified PASSED
test_readback_never_appears_is_unverifiable PASSED
test_same_idempotency_key_same_args_does_not_double_call PASSED
test_same_idempotency_key_different_args_is_rejected PASSED
test_state_equivalence_across_two_sequences PASSED
test_redaction_masks_secrets_in_args_log PASSED
test_guard_blocks_before_tool_call PASSED
test_redact_helper_handles_nested PASSED
============================== 12 passed in 0.02s ==============================
```

Three of those tests use **fault injection**: a tool that writes nothing, a tool that writes a duplicate, a tool that writes the wrong amount. The verifier catches all three. One is a **state-based** test: two different call sequences reach the same final row, and both verify, because we judge the end state, not the path.

### Replay

Feed recorded `raw_result` back for every step up to the failing one; only that step hits the model. This matters more than it sounds like it should: debugging a thousand-step run with the model in the loop is unaffordable.

### Measure

Two SLIs for every tool:

- Mismatch rate per tool (per week).
- `unverifiable` rate per tool (per week).

Define **reliability** as *the fraction of repeated runs that fully verify*. Not "any run verified." A tool that verifies one run in ten and fails nine is not reliable; the average call count hides it.

## How to architect

Five components, and only one of them is new.

1. **Agent runtime** — picks tools, writes the prompt that produces `agent_claim`.
2. **Tool gateway** — logs the call and its arguments, enforces policy on arguments, tracks budget.
3. **Tools / MCP servers** — the thing that does the actual write.
4. **Systems of record** — where reality lives.
5. **Verifier** — read-only credential, outside the agent's reach, writes to:
6. **Log store** — append-only, plus replay and inspection tooling, plus alerts on mismatch rate.

### Where the verifier plugs in

The verifier is the same object. Only the hook differs.

| Where | Typical hook | Trade-off |
|---|---|---|
| Your agent SDK or framework | post-tool-call hook or callback | easiest; runs in the agent's process, so weakest independence |
| Your tool gateway or MCP middleware | response interceptor | central; one more hop; can enforce policy on arguments before and verify after |
| Your tracing or evaluation tool | custom scorer that can make network calls | after the fact; good for sampling and alerts; cannot block the call |
| A workflow engine | activity wrapper | brings retries and recorded history; put the read-back inside the activity |
| An out-of-band service | separate process that reads the system of record on events | strongest independence; most setup |

Start as a wrapper in-process. Move the verifier out-of-band for high-risk tools once the shape is right.

### Quality attributes

- **Latency.** A read-back adds one read. Run it synchronously for irreversible or high-value writes (refunds, wire transfers, DELETE); run it asynchronously for low-risk ones (read scopes, idempotent updates).
- **Availability.** Verifier down? Fail closed on irreversible actions, fail open with an explicit flag on reversible ones. Never flip that flag on by default.
- **Reliability.** Idempotency keys; bounded retries; `unverifiable` is its own state; alert on its rate.
- **Security.** Least privilege. The verifier credential cannot write. Redact secrets and PII at log time. Enforce policy on argument *values*, not only on call shapes.
- **Trust.** Independent observer, append-only log. Optional: each event stores the hash of the previous event, so edits and deletions become detectable. One extra field; no new infrastructure.
- **Scaling.** Full payloads for writes; sampled payloads for reads; tiered retention; account for log volume per call.

> **At the trust layer.** *TODO (author): what this looks like when agents touch production data in a governed environment — MCP tools, certified metric views, read-back through a different credential than the write. Written from first-hand experience, fake values only, nothing employer-internal. Omitted from this first cut per plan variant B; added in place when cleared.*

## Must-dos and don'ts

**Do**
- Read back by the returned id after every write.
- Compare against the system of record, not the tool's response.
- Use idempotency keys per `(run_id, step)`.
- Use a separate, read-only verifier credential.
- Fail closed on irreversible actions.
- Log blocked calls, iteration caps, and budget hits.
- Store raw `args` and `raw_result` with redaction and a retention window.
- Version tools and prompts; bump when behaviour changes.
- Put a lying-tool test in CI.
- Track mismatch and `unverifiable` rates as SLIs.
- Make an **absent** log an alert.

**Don't**
- Trust `HTTP 200` or the agent's summary.
- Verify by reading the tool's own response.
- Use an LLM judge as the only verifier.
- Let the agent see, edit, or tune against the verifier or the log.
- Blindly retry non-idempotent writes.
- Log secrets or PII raw.
- Log only call counts.
- Treat `unverifiable` as success.
- Keep the only record in the agent's context window.

## Where this does not apply

- Read-only calls. Nothing to verify.
- Pure idempotent functions with a known transform. Verify by replay instead.
- Low-risk reversible actions where a human can catch the mistake later. Sample instead of per-call verify.
- Cases where the read-back costs more than the failure. Make the trade-off deliberate, not accidental.

## The 6-item checklist

1. After every write, read the record back by the returned id and store it as `verification_read` with an `outcome` and a `diff`.
2. Record what the agent claimed, verbatim, as `agent_claim`.
3. Store `step`, `args`, and `raw_result` for every call, with secrets and PII redacted and a retention window set.
4. Use specific tool names; record `tool_name` and `tool_version`.
5. Once per run, record `run_id`, `prompt_version`, and `<model-id>@<snapshot>`, so a run can be replayed.
6. Log blocked calls, iteration caps, and budget hits as events with a `reason`; log arguments at the gateway, not just call counts.

**Judge by what changed in the world, not by what was said.**

---

This sits at the [trust layer](/about/) — the same problem the [SQL smuggling benchmark](/blog/sql-smuggling-bench/) measured, now one layer up: an agent can write SQL that looks right; this post is about what happens after it runs.

If you are building eval harnesses for agents that touch production data, I'd like to hear from you. Find me on [LinkedIn](https://www.linkedin.com/in/jagadeeswara-rao-nagella-40178815/) or [GitHub](https://github.com/JagadeeshNagella).

---

*Jagadeesh Nagella is a staff data engineer focused on the trust layer between agents and production data. Views are his own. All example values are synthetic.*
