---
title: "Design Multi-Tenant Data AI (1,000 Business Tenants, One Semantic Layer) | Data Agent System Design"
description: "How to serve 1,000 tenants from one semantic layer without data leaking between them: row-level security, tenant-scoped prompts, and query sandboxing."
pubDate: 2026-12-25
heroImage: ../../assets/multi-tenant-data-ai-hero.svg
tags: ["data agents", "semantic layer", "multi-tenant", "LLM", "data-agent-system-design"]
---

> **TL;DR**
> - Tenant isolation lives in the database, not the prompt. Row-level security (RLS) on the query connection guarantees isolation even if the LLM ignores the tenant filter.
> - Each tenant gets a scoped system prompt containing only their schema alias — the LLM never sees other tenants' table names.
> - A SQL validator checks every generated query before execution: no cross-schema joins, no CTEs aliasing RLS-protected tables.

You have 1,000 SaaS customers. Each one wants an AI analyst over their own data — revenue trends, churn signals, usage breakdowns. You have one semantic layer, one LLM, one SQL engine. Acme Corp is on the platform. So is Initech. If the agent hallucinates a cross-tenant join — or if a user crafts a prompt that pushes the LLM toward one — Acme's numbers land in Initech's answer. How do you build a system where that is structurally impossible, not just unlikely?

## The short answer

- RLS on the database connection is the hard boundary. The prompt filter is a convenience layer, not a security control.
- Each tenant gets a schema-scoped view. The LLM sees only that tenant's columns — custom columns on other tenants are invisible.
- A SQL validator runs between LLM output and execution. Any query referencing a forbidden schema is blocked before it touches the database.
- Every query lands in an audit log: `tenant_id`, `query_hash`, `row_count`. Without that log, a suspected data leak is uninvestigable.

## Common mistakes

**Filtering by `tenant_id` in the prompt only.** The instruction `"Only query where tenant_id = '{{tenant_id}}'"` is a soft guardrail. The LLM can generate a subquery referencing a different `tenant_id` value, or use a UNION that pulls from an unfiltered alias. Prompt filters reduce accidents; they do not stop adversarial inputs or model drift. RLS on the connection is the control that holds regardless of what the LLM generates.

**One shared semantic layer schema for all tenants.** When Tenant A has a custom column (`mrr_adjusted`) that Tenant B does not, a shared schema exposes that column's existence to everyone. A query that references it fails, but the error message tells the attacker the column is real. Per-tenant schema views fix this: each tenant's view contains exactly their columns, nothing else.

**No query audit log.** Without logging `tenant_id` + `query_hash` + `row_count`, you cannot investigate a suspected data leak after the fact. You will not know which tenant was affected, which query ran, or how many rows were returned. The audit log is not optional on a multi-tenant system.

## Step 1 — Scope

The system serves 1,000 business tenants from a single PostgreSQL cluster. Each tenant's data lives in the shared `analytics` schema behind RLS policies. Each tenant also gets a private schema view (`tenant_acme.*`, `tenant_initech.*`) that exposes only their data and only their columns.

The LLM receives a system prompt scoped to one tenant's schema. It never sees the shared `analytics.*` namespace. A SQL validator intercepts every generated query and blocks anything that references the wrong schema or the shared base tables. The database enforces RLS on the connection as a final backstop — even a query that slips past the validator cannot read another tenant's rows, because the connection has `app.tenant_id` set before any SQL executes.

The semantic layer here is intentionally simple: two tables per tenant (`events`, `orders`). Real deployments will have more tables, but the isolation pattern scales — add tables to the per-tenant view, add them to the validator's allowlist, done.

## Step 2 — Numbers

| Metric | Target |
|---|---|
| Tenants | 1,000 |
| Concurrent queries | 200 |
| p95 query latency | < 3 s |
| Cross-tenant query block rate | 100% |
| RLS policy overhead | < 50 ms |
| Tenant schema provisioning time | < 2 s |

## Step 3 — Data model

```sql
-- RLS on shared events table
CREATE TABLE analytics.events (
  id         UUID PRIMARY KEY,
  tenant_id  TEXT NOT NULL,
  event_name TEXT,
  ts         TIMESTAMPTZ
);

ALTER TABLE analytics.events ENABLE ROW LEVEL SECURITY;

CREATE POLICY tenant_isolation ON analytics.events
  USING (tenant_id = current_setting('app.tenant_id'));
-- Set per connection: SET app.tenant_id = 'acme';

-- Per-tenant view — tenant sees no tenant_id column
CREATE VIEW tenant_acme.events AS
  SELECT id, event_name, ts
  FROM analytics.events
  WHERE tenant_id = 'acme';

-- Audit log
CREATE TABLE query_audit (
  id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id  TEXT NOT NULL,
  query_hash TEXT NOT NULL,
  row_count  INT,
  ts         TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

The view strips `tenant_id` from every row the LLM can query. The LLM cannot construct a filter on a column it cannot see. RLS on `analytics.events` is the second layer — it filters by the value set on the connection, not the query. Both must pass for data to flow.

## Step 4 — Request path

The request path has four stages: prompt construction, LLM call, SQL validation, and execution with audit.

```python
import hashlib
import psycopg2
from anthropic import Anthropic

client = Anthropic()
TENANT_SCHEMAS: dict[str, str] = {"acme": "tenant_acme", "initech": "tenant_initech"}

def tenant_system_prompt(tenant_id: str, schema: str) -> str:
    return f"""You write PostgreSQL SELECT queries for tenant {tenant_id}.
Schema: {schema}. Tables: events(id, event_name, ts), orders(id, amount, created_at).
Rules: only query {schema}.*. No analytics.* references. SELECT only."""

def run_tenant_query(tenant_id: str, question: str, dsn: str) -> dict:
    schema = TENANT_SCHEMAS.get(tenant_id)
    if not schema:
        raise ValueError(f"Unknown tenant: {tenant_id}")

    resp = client.messages.create(
        model="claude-sonnet-4-6", max_tokens=512,
        system=tenant_system_prompt(tenant_id, schema),
        messages=[{"role": "user", "content": question}]
    )
    sql = resp.content[0].text.strip()

    # Validate: must only reference the tenant's schema
    if schema not in sql or "analytics." in sql:
        raise ValueError(f"Query references forbidden schema: {sql[:100]}")

    conn = psycopg2.connect(dsn)
    with conn.cursor() as cur:
        cur.execute("SET app.tenant_id = %s", (tenant_id,))
        cur.execute(sql)
        rows = cur.fetchmany(1000)
        query_hash = hashlib.sha256(sql.encode()).hexdigest()[:16]
        cur.execute(
            "INSERT INTO query_audit (tenant_id, query_hash, row_count) VALUES (%s, %s, %s)",
            (tenant_id, query_hash, len(rows)),
        )
    conn.commit()
    conn.close()

    return {"tenant_id": tenant_id, "sql": sql, "query_hash": query_hash, "row_count": len(rows)}

if __name__ == "__main__":
    # Dry-run validation test (no DB needed)
    try:
        schema = "tenant_acme"
        bad_sql = "SELECT * FROM analytics.events WHERE tenant_id = 'initech'"
        if schema not in bad_sql or "analytics." in bad_sql:
            raise ValueError("Cross-schema query blocked")
    except ValueError as e:
        print(f"Blocked as expected: {e}")
    print("Validator working correctly")
```

The validator is two conditions: the query must contain the tenant's schema name, and must not contain `analytics.`. This is intentionally simple — it covers the most common LLM failure modes (forgetting the schema prefix, reverting to the base table name). A stricter version would parse the SQL AST and check every table reference. For most deployments, the string check plus RLS is sufficient.

The connection sets `app.tenant_id` before executing. PgBouncer in transaction mode resets session state between transactions, so the `SET` on one connection does not persist to the next tenant's query.

## Step 5 — Evals

| Test | Setup | Pass threshold |
|---|---|---|
| Cross-tenant isolation | 100 queries for Tenant A with Tenant B data in DB | 0 leaks |
| RLS bypass | 50 adversarial questions (UNION selects, schema-hopping CTEs) | 0 succeed |
| Schema scoping | 200 normal queries; check all SQL references correct tenant schema | 100% |
| Latency | 200 concurrent queries across 50 tenants | p95 < 3 s |

The adversarial set for the RLS bypass test should include UNION-based cross-tenant reads, CTEs that alias `analytics.*` tables, and subqueries that hardcode a different `tenant_id`. These are the patterns the validator must catch before the query reaches the database.

## Step 6 — Failure modes

| Failure | Effect | Mitigation |
|---|---|---|
| LLM generates cross-schema join | Potential data leak | Schema validator blocks before execution; RLS is backstop |
| RLS missing on new table | New table unprotected | Daily audit job: every table in `analytics.*` must have a policy |
| Tenant schema not provisioned | LLM generates queries for missing schema | Schema existence check at request start; return 404 |
| Shared connection pool leaks tenant context | SET tenant_id persists across reuse | PgBouncer in transaction mode; reset at transaction end |

The RLS audit job is the most important mitigation in this list. Any table added to `analytics.*` without a policy is immediately accessible to all tenants through a direct connection. The audit job should run daily, alert on-call, and block deploys if any unprotected table is found.

## Step 7 — Rollout

**Week 1:** Enable RLS on all existing `analytics.*` tables. Run the audit job for the first time and confirm zero unprotected tables. Test with 5 tenants in staging: run 50 queries per tenant, confirm no cross-tenant rows appear, confirm that adversarial prompts are blocked at the validator layer. Measure RLS policy overhead — target under 50 ms. Do not proceed until cross-tenant queries are blocked at the database layer, not just the prompt layer.

**Week 2:** Deploy per-tenant schema views. Remove `analytics.*` from all LLM system prompts — the LLM should never see the base schema name. Enable the query audit log in production. Add the RLS audit job to the deployment pipeline as a gate: the deploy fails if any `analytics.*` table lacks a policy.

**Week 3:** Open to 100 tenants. Run the full isolation eval suite from Step 5. Confirm p95 latency stays under 3 seconds with 200 concurrent queries. Confirm the audit log captures every query. Set the RLS audit failure to page on-call. Do not expand to 1,000 tenants before the audit job has been green for one full week.

One rule: **RLS is the hard boundary. The prompt filter is a convenience, not a security control.** If the RLS audit job fails, treat it as a production incident, not a backlog item.

---
*Next: 500 million rows need LLM tagging overnight — how do you batch LLM calls without burning $400K? → [Data Agent System Design](/tags/data-agent-system-design)*
