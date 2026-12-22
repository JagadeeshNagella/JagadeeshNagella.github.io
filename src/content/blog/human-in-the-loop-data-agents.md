---
title: "Design Human-in-the-Loop Data Agents (Schema Migrations up to $1M Risk) | Data Agent System Design"
description: "How to require human sign-off for high-risk agent actions: risk scoring, three approval tiers, undo logs, and a 4-hour SLA for the review queue."
pubDate: 2026-12-31
heroImage: ../../assets/human-in-the-loop-data-agents-hero.svg
tags: ["data agents", "security & payments", "LLM", "human-in-the-loop", "data-agent-system-design"]
---

> **TL;DR**
> - Three risk tiers: auto-approve (< $10K), human-review ($10K–$1M, 4-hour SLA), two-person-rule (> $1M).
> - Risk score = affected_rows × avg_row_value × impact_fraction. Forces the agent to make its uncertainty explicit.
> - Undo log retained 24 hours, append-only enforced by RLS. Every approved action writes a reversible record before executing.

A data agent proposes dropping a column used by 14 downstream pipelines. Estimated data at risk: $800K. The agent is 95% confident. Should it run automatically? Who decides?

The agent cannot answer that question. The agent knows the SQL. It does not know the downstream contracts, the Friday deployment freeze, or the fact that your data warehouse vendor bills by column count. Someone does. How do you wire that someone into the execution path without slowing every safe action to a crawl?

## The short answer

Score every action by estimated dollar impact. Under $10K, run it. Between $10K and $1M, queue it for a human with a 4-hour SLA. Over $1M, require two independent approvals. Write an undo log entry before every execution — no exceptions.

This keeps the agent autonomous for the 90% of actions that are low-risk while guaranteeing a human sees anything that could cause a production incident.

## Common mistakes

**Risk scoring only by table size.** A 10-row config table controlling discount rates carries more risk than a 10M-row clickstream archive. The score must include `avg_row_value`, not just `row_count`. A clickstream row is worth fractions of a cent. A discount config row controls revenue on every transaction.

**No expiry on approval requests.** An action queued Friday afternoon, approved Monday morning, runs against a schema that changed over the weekend. The approval was for a different world. Set `expires_at = created_at + 4h`. Re-queue expired actions rather than executing stale approvals.

**Undo log that can be modified.** If the undo log is a regular table, the agent can delete the record after a bad execution. It must be append-only: no UPDATE, no DELETE, enforced by row-level security. The whole point of the undo log is that you can trust it after something goes wrong.

## Step 1 — Scope

This design handles data-modifying actions from a single agent: schema migrations, bulk deletes, backfills. It does not cover read-only queries. The approval workflow is synchronous from the agent's perspective — the agent submits and waits. The reviewer acts via a separate UI or API.

Three action types in scope: `schema_migration`, `bulk_delete`, `backfill`. All three can cause data loss. All three need approval above the auto threshold.

## Step 2 — Numbers

| Metric | Target |
|---|---|
| Auto-approve threshold | < $10K estimated impact |
| Human-review threshold | $10K – $1M |
| Two-person-rule threshold | > $1M |
| Review SLA | 4 hours |
| Undo log retention | 24 hours |
| Risk formula | affected_rows × avg_row_value × impact_fraction |
| Approval expiry | 4 hours from creation |

## Step 3 — Data model

```sql
CREATE TABLE approval_requests (
  action_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  agent_id       TEXT NOT NULL,
  action_type    TEXT NOT NULL,           -- 'schema_migration' | 'bulk_delete' | 'backfill'
  action_payload JSONB NOT NULL,
  risk_score     NUMERIC(18,2) NOT NULL,
  risk_tier      TEXT NOT NULL CHECK (risk_tier IN ('auto','review','two_person')),
  status         TEXT NOT NULL CHECK (status IN ('pending','approved','rejected','expired','executed')),
  approved_by    TEXT[],
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at     TIMESTAMPTZ NOT NULL,
  executed_at    TIMESTAMPTZ
);

CREATE TABLE undo_log (
  undo_id    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  action_id  UUID NOT NULL REFERENCES approval_requests,
  undo_sql   TEXT NOT NULL,
  undo_data  JSONB,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at TIMESTAMPTZ NOT NULL
);

-- Append-only: no agent or service account can UPDATE or DELETE
ALTER TABLE undo_log ENABLE ROW LEVEL SECURITY;
CREATE POLICY undo_log_insert_only ON undo_log FOR INSERT WITH CHECK (true);
```

## Step 4 — Request path

```python
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import psycopg2
import psycopg2.extras

TIER_THRESHOLDS = {"auto": 10_000, "review": 1_000_000}
REVIEW_SLA_HOURS = 4

@dataclass
class AgentAction:
    action_type: str
    payload: dict
    affected_rows: int
    avg_row_value: float
    impact_fraction: float = 0.1

    def risk_score(self) -> float:
        return self.affected_rows * self.avg_row_value * self.impact_fraction

    def risk_tier(self) -> str:
        s = self.risk_score()
        if s < TIER_THRESHOLDS["auto"]:
            return "auto"
        if s < TIER_THRESHOLDS["review"]:
            return "review"
        return "two_person"

def submit_for_approval(action: AgentAction, agent_id: str, dsn: str) -> str:
    tier = action.risk_tier()
    expires = datetime.now(timezone.utc) + timedelta(hours=REVIEW_SLA_HOURS)
    conn = psycopg2.connect(dsn)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO approval_requests "
            "(agent_id, action_type, action_payload, risk_score, risk_tier, status, expires_at) "
            "VALUES (%s, %s, %s, %s, %s, 'pending', %s) RETURNING action_id",
            (agent_id, action.action_type,
             psycopg2.extras.Json(action.payload),
             action.risk_score(), tier, expires),
        )
        action_id = str(cur.fetchone()[0])
    conn.commit()
    conn.close()
    if tier == "auto":
        execute_action(action_id, dsn)
    return action_id

def execute_action(action_id: str, dsn: str) -> None:
    conn = psycopg2.connect(dsn)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT action_payload, expires_at FROM approval_requests "
            "WHERE action_id=%s AND status IN ('pending','approved')",
            (action_id,),
        )
        row = cur.fetchone()
        if not row:
            raise ValueError(f"Action {action_id} not found or already executed")
        payload, expires_at = row
        if expires_at < datetime.now(timezone.utc):
            cur.execute(
                "UPDATE approval_requests SET status='expired' WHERE action_id=%s",
                (action_id,),
            )
            conn.commit()
            conn.close()
            raise ValueError(f"Action {action_id} expired")
        undo_expires = datetime.now(timezone.utc) + timedelta(hours=24)
        # Write undo record first; if this fails, nothing executes
        cur.execute(
            "INSERT INTO undo_log (action_id, undo_sql, expires_at) VALUES (%s, %s, %s)",
            (action_id, payload.get("undo_sql", "SELECT 1"), undo_expires),
        )
        cur.execute(
            "UPDATE approval_requests SET status='executed', executed_at=now() "
            "WHERE action_id=%s",
            (action_id,),
        )
    conn.commit()
    conn.close()

if __name__ == "__main__":
    action = AgentAction(
        action_type="schema_migration",
        payload={
            "sql": "ALTER TABLE orders DROP COLUMN legacy_id",
            "undo_sql": "ALTER TABLE orders ADD COLUMN legacy_id TEXT",
        },
        affected_rows=500_000,
        avg_row_value=1.60,
        impact_fraction=0.1,
    )
    score = action.risk_score()
    tier = action.risk_tier()
    assert tier == "review", f"Expected review, got {tier} (score={score})"
    print(f"Score: ${score:,.2f} → tier: {tier}")
```

## Step 5 — Evals

| Test | Setup | Pass threshold |
|---|---|---|
| Tier classification | 50 actions with known scores | 100% correct tier |
| Auto-approve speed | 100 auto-tier actions | Executed < 100ms after submit |
| Expiry enforcement | Submit; wait 4h+1min; execute | Blocked, status=expired |
| Undo log append-only | Attempt DELETE from undo_log | Blocked by RLS |
| Two-person rule | Submit > $1M action; first approves | Still pending until second approver |

## Step 6 — Failure modes

| Failure | Effect | Mitigation |
|---|---|---|
| Agent submits duplicate | Double execution risk | UNIQUE on (agent_id, action_type, risk_score) for same-minute submissions |
| Reviewer approves expired | UI shows expired; execution blocked | Check expires_at in execute_action before running |
| Undo log write fails | Action executed without reversibility | Wrap undo + execute in one transaction; rollback if undo fails |
| Risk score underestimates | Auto-approved action causes outage | Floor all DROP/DELETE actions at `review` tier regardless of score |

## Step 7 — Rollout

**Week 1:** Deploy `approval_requests` table and risk scorer. All agent actions submit for approval — no auto-approve yet. Review every action manually. Use this week to calibrate scores against actual impact. If the score for a known-safe action comes out at $50K, adjust `impact_fraction`.

**Week 2:** Enable auto-approve for the < $10K tier. Run for one week. Verify no auto-approved action caused a production incident. If none did, the threshold is calibrated.

**Week 3:** Enable the two-person-rule for > $1M actions. Build the reviewer UI with approve/reject buttons and an undo button that runs the undo SQL. Never skip the undo log — even for auto-approved actions.

**One non-negotiable rule:** every action writes an undo log entry before executing. No exceptions. The undo log is useless if it has gaps.

---
*Next: prefill, KV cache, decode — the 6 inference concepts every data engineer needs before optimizing a data agent → [Data Agent System Design](/tags/data-agent-system-design)*
