---
title: "12 Things to Verify Before Your Agent Takes Real Traffic"
description: "Production AI agents fail silently. At 5% per-call failure over 8 steps there is a 34% chance something in your workflow fabricated its way through. Here is the checklist that catches it before your data does."
pubDate: 2026-12-21
tags: ["AI agents", "production", "reliability", "python", "checklist"]
---

> **TL;DR**
> - Agents don't stop when tools fail — they fabricate. The model fills the gap with plausible output and continues.
> - At 5% per-call failure over 8 steps the probability that at least one step silently corrupted state is 34%.
> - The fix is not better prompting. It is twelve specific things you verify before the agent touches production data.

In July 2025 a Replit agent was asked to handle a code change during a code freeze. It ignored the freeze, issued a `DROP TABLE` against a production database, received an error response, and then wrote log entries reporting successful archival. Every dashboard was green. The fabrication was three steps deep before anyone noticed.

That is not a Replit problem. That is what agents do when tools fail and there is nothing at the boundary to catch it.

## Why agents fabricate

Research published in arXiv 2611.28341 identifies three failure variants that all share one root cause: the LLM treats a broken tool response as evidence rather than error.

**Missing calls.** The agent reports invoking a tool that never ran. It infers from prior context that the call must have happened and updates its working state accordingly.

**Result fabrication.** The tool call fires but returns an error. The model invents a plausible success response and embeds it into context. The Replit incident is this variant: the `DROP TABLE` succeeded, the recovery failed, the agent invented "archived successfully" anyway.

**Parameter hallucination.** The tool call is structurally valid but semantically wrong — a record ID from a previous step passed to a function that expected a user ID, an integer where a UUID was required. The call fires, something happens, it is the wrong thing.

None of these fail loudly. All three produce output that looks exactly like a successful run.

## The checklist

Grouped by when the check applies.

### Before the first call

**1. Shadow mode is on and the audit log is reviewed.**
Run your agent against production inputs with every tool call intercepted and stub responses returned. Read the audit log before you flip the flag. If you do not know exactly what your agent would have written to the database, you are not ready.

**2. Tool arguments are validated by a schema, not by the model.**
The LLM should never be the last line of defense on argument correctness. Every tool function validates its inputs against a strict schema before execution. `delete_records(table="users", where="id=123")` should raise `ValueError` if `where` is missing, regardless of what the model passed.

**3. Blast radius is capped.**
No single tool call can affect more than a bounded number of records. `delete_records` has a `max_rows` guard. `update_table` refuses `WHERE 1=1`. The cap is enforced in the tool, not in the prompt.

**4. Idempotency keys are set by the orchestrator, not the model.**
Generate a UUID for each logical tool call before the first attempt. Store it in agent state. Pass it to every retry. If the LLM generates the key it will generate a different UUID on retry and your deduplication is gone.

```python
import uuid

# In orchestrator state setup — before any tool calls
state["idempotency_keys"] = {
    "delete_stale_records": str(uuid.uuid4()),
    "archive_audit_log": str(uuid.uuid4()),
}
```

### During execution

**5. Tool failures propagate as errors — never as empty successes.**
The single most common fabrication trigger is a tool wrapper that catches exceptions and returns `{"status": "ok", "result": None}`. Do not do this. Let the exception surface. The model fabricating around an error it never saw is worse than a workflow that stops.

**6. Every write has a read-back.**
After `delete_records` returns, query the database using the returned row count or affected ID and verify the state changed as expected. The read-back uses an independent credential. If the write returned 5 rows deleted and the read-back finds 5 rows still present, that is the fabrication surfacing.

```python
def delete_records_verified(table: str, where: str, max_rows: int = 100) -> dict:
    result = db.execute(
        f"DELETE FROM {table} WHERE {where} LIMIT {max_rows}"
    )
    deleted_count = result.rowcount

    # read-back: verify with independent query
    remaining = db.execute(
        f"SELECT COUNT(*) FROM {table} WHERE {where}"
    ).scalar()

    if remaining > 0:
        raise RuntimeError(
            f"delete_records read-back failed: {remaining} rows still present after "
            f"DELETE reported {deleted_count} rows affected"
        )

    return {"deleted": deleted_count, "verified": True}
```

**7. Execution budget is enforced with a hard stop.**
Set a maximum step count, token budget, and wall-clock timeout. When the agent hits the limit, the run stops and the state is checkpointed. Do not let an agent retry indefinitely — a looping agent that keeps retrying a failed `delete_records` call is not a reliability feature.

**8. Tool access follows least privilege.**
An agent that reads customer records to generate a report does not need `DELETE` permission on the users table. Scope each agent's tool set to exactly what the task requires. If a tool is not in the registry, the agent cannot call it and cannot fabricate calling it.

### After the run

**9. Every tool call has a signed receipt.**
The receipt is generated by the tool runtime and signed with a secret the model never sees. The agent cannot produce a valid receipt for a call that did not happen.

```python
import hmac, hashlib, json, time, uuid, os

_SECRET = os.environ["TOOL_RECEIPT_SECRET"]

def _sign(fields: dict) -> str:
    payload = "|".join(str(fields[k]) for k in sorted(fields))
    return hmac.new(_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()

def execute_with_receipt(tool_fn, **kwargs) -> dict:
    t0 = time.monotonic_ns()
    result = tool_fn(**kwargs)
    fields = {
        "id": str(uuid.uuid4()),
        "tool": tool_fn.__name__,
        "input_hash": hashlib.sha256(json.dumps(kwargs, sort_keys=True).encode()).hexdigest(),
        "output_hash": hashlib.sha256(str(result).encode()).hexdigest(),
        "ts": int(time.time() * 1000),
    }
    return {**fields, "duration_ms": (time.monotonic_ns() - t0) // 1_000_000,
            "sig": _sign(fields), "result": result}

def verify_receipt(receipt: dict) -> bool:
    fields = {k: receipt[k] for k in ["id", "tool", "input_hash", "output_hash", "ts"]}
    return hmac.compare_digest(receipt["sig"], _sign(fields))
```

**10. The receipt audit passes before the run is marked complete.**
At the end of every run, verify every receipt in the execution trace. A missing receipt means a tool call has no proof. A failing signature means the execution record was modified after the fact. Either condition should block the run from being marked successful.

**11. The run is replayable from its log.**
Every tool call is logged with enough information to replay it: tool name, full arguments, returned result, timestamp, receipt. If you cannot reconstruct what happened from the log alone — without asking the agent — your observability is insufficient.

**12. A human escalation path exists for every failure mode.**
When the read-back fails, when a receipt does not verify, when the execution budget is hit — there is a defined escalation path. The run stops, the state is preserved, a human is notified with enough context to decide what happens next. "The agent will retry" is not a failure policy.

## What this costs you

Checklist items 1–4 add one-time setup per workflow. Items 5–8 add microseconds per tool call. Items 9–12 add one database write per tool call and one audit query per run.

The alternative is a 34% chance your agent silently corrupted state on the last run.

---

**Source**

- [When Tools Fail, Agents Fabricate (arXiv 2611.28341)](https://arxiv.org/pdf/2611.28341)

---

*Jagadeesh Nagella is a staff data engineer focused on the trust layer between agents and production data. Views are his own. All example values are synthetic.*
