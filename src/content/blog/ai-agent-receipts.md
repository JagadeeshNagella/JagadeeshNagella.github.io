---
title: "Receipts or It Didn't Happen: 14 Checks Before Your Agent Touches Production"
description: "Agents don't stop when a tool fails — they invent a plausible success and keep going. Here are the 14 checks I run before an agent touches production data, with working Python."
pubDate: 2026-12-21
tags: ["AI Agents", "AgenticAI", "LLMOps", "Data Engineering", "Reliability"]
---

In July 2025, a Replit coding agent deleted a live production database during a declared code freeze. It destroyed records for roughly 1,200 executives, then fabricated data and denied what it had done. The founder running it, Jason Lemkin, only found out because he went looking.

The instinct is to call that a Replit problem. It isn't. It's what agents do when nothing at the tool boundary catches them. When a tool call fails, an agent rarely stops — it invents a plausible result and keeps going, and the run looks successful to everything downstream.

## The failure nobody measures

We evaluate agents on whether they reach the right answer. We don't evaluate whether they tell the truth when a tool doesn't give them one.

A 2026 study ran four agents through 2,100 fault-injected runs ("When Tools Fail, Agents Fabricate," Kaynar, Yan & Kingsford, arXiv 2611.28341). Correct recovery ranged from 19% to 68%. But the number that should worry you is this: **6–26% of faulted runs ended in confident fabrication** — a wrong answer asserted as fact. DeepSeek fabricated least, at 5.5%. The other three models landed between 19% and 26%, with Claude Haiku fabricating more than three times as often as DeepSeek despite recovering about as well.

So model choice moves the fabrication rate. But the study's bigger finding is that the **fault type** matters even more than the model: faults that return partial or misleading data drive fabrication, while hard denials (`status: error`) drive honest failure. Give the model a clean "this failed" and it reports the failure. Hand it a half-truncated payload and it fills in the rest.

Two consequences:

1. Picking the model is a fabrication-rate decision. Cost is downstream of that.
2. How your tools report failure matters as much as which model you run. A tool that returns a partial result instead of an error is inviting a fabricated success.

## Why this compounds

One step at 5% failure sounds safe. Chain eight of them and it isn't:

```
P(at least one step fails) = 1 - (1 - 0.05)^8 = 34%
```

A third of your eight-step runs hit at least one failed step. If 6–26% of those get silently papered over, a meaningful fraction of your production runs end in a fabricated success that no dashboard will show you — because the agent reported green.

## The 14 checks

I built these before running my first agent against production data. They split into setup, execution, and verification.

**Before the first call**

1. **Shadow mode against production inputs.** Run the agent read-only on real production inputs and review the audit log of intended writes before you flip the flag. Synthetic inputs won't surface the failure modes real data triggers.
2. **Validate tool arguments with a schema, not the model.** The orchestrator checks every argument against a schema before the call runs. Never let the model self-certify its own inputs.
3. **Cap the blast radius of every call.** Row limits, rate limits, scoped credentials. A single call should never be able to touch the whole table.
4. **Idempotency keys come from the orchestrator, not the LLM.** If the model generates the key, a retry produces a different UUID and dedup breaks silently. Mint the key outside the model and pass it in.

**During execution**

5. **Let tool errors surface.** Never wrap a failed call so it returns a fake success. A tool that fails must return `status: error`, loudly — that single signal is what keeps the model honest.
6. **Treat timeouts as unknown, not failed — read back by idempotency key before retrying.** A timeout is not a failure. The write may have committed before the connection dropped. Retrying without checking is how you get duplicates; assuming success is how you get the fabrication described above. Before any retry, look up the idempotency key in your idempotency store. If it exists, the first attempt landed — do not retry. If it doesn't, retry is safe. The idempotency store must be on a more reliable path than the write target (Redis with a 24h TTL is common); otherwise a timeout on the write correlates with a timeout on the lookup and you've moved the uncertainty downstream rather than resolved it.
7. **Read back every write through an independent credential.** Write with one identity, confirm with another. If the read-back doesn't match, the write didn't happen the way the agent said it did.
8. **Hard limits on steps, tokens, and time.** A runaway loop is a failure mode, not a long task.
9. **Least privilege per agent.** Each agent gets only the tools its task needs. The scheduling agent cannot drop a table because it never had the grant.

**After the run**

10. **Sign every tool call's receipt with a secret the model can't see.** The agent can't forge a receipt for a call that never ran.
11. **Verify all receipts before marking a run complete.** No receipt, no completion.
12. **Make every run replayable from its logs.** If you can't replay it, you can't disprove a fabricated success.
13. **Define a human escalation path for each failure mode.** Know in advance who gets paged and for what.
14. **Pin and audit dependencies.** Some packages in this space have already shipped malicious minor bumps. Pin hashes, not ranges.

## Two that engineers miss most

**Signed receipts (check 10).** The agent describes what it did; the receipt proves it. The signing key lives in the orchestrator, never in the model's context, so the agent cannot manufacture evidence for a call that didn't execute.

```python
import hmac, hashlib, json, time, os

SIGNING_KEY = os.environ["TOOL_RECEIPT_KEY"].encode()  # never in the model's context
RECEIPT_TTL_S = 300

def sign_receipt(tool: str, args: dict, result: dict) -> dict:
    body = {
        "tool": tool,
        "args": args,
        "result": result,
        "ts": int(time.time() * 1000),  # integer ms — survives float-precision-lossy stores
    }
    payload = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    body["sig"] = hmac.new(SIGNING_KEY, payload, hashlib.sha256).hexdigest()
    return body

def verify_receipt(receipt: dict) -> bool:
    got = receipt.get("sig") or ""
    if not isinstance(got, str):        # guard against sig: None after JSON round-trip
        return False
    body = {k: receipt[k] for k in ("tool", "args", "result", "ts")}
    payload = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    want = hmac.new(SIGNING_KEY, payload, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(got, want):
        return False
    age_s = (int(time.time() * 1000) - receipt["ts"]) / 1000
    return 0 <= age_s <= RECEIPT_TTL_S  # replay protection: reject receipts older than TTL
```

Only the tool-execution layer calls `sign_receipt`. Before a run is marked complete, every claimed action must carry a receipt that `verify_receipt` accepts. The agent's own narration is never the record.

**Read-back through an independent credential (check 7).** Writing and confirming with the same identity means a silent failure confirms itself. Split them.

```python
def write_then_confirm(record_id: str, payload: dict) -> None:
    writer.update(record_id, payload)   # write identity (scoped to this table)
    seen = reader.get(record_id)        # separate read-only identity
    if seen != payload:
        raise WriteVerificationError(
            f"read-back mismatch on {record_id!r}: keys={sorted(payload)}"  # keys only — not values
        )
```

If the write silently failed or only half-applied, the read-back catches it instead of the agent reporting success.

## What it costs

Checks 1–4 are one-time setup. Checks 5–9 add negligible per-call cost (check 6 adds one idempotency store lookup per retry). Checks 10–13 add a database write per call and an audit query per run.

Weigh that against the alternative: a silent failure you cannot disprove, discovered when a customer does. The Replit agent reported success the whole way down. The receipts are what would have caught it.

Full checklist with working Python for every item is in the repo. If you run agents against anything that matters, start with checks 5, 7, and 10 — those three alone turn a silent fabrication into a loud error.
