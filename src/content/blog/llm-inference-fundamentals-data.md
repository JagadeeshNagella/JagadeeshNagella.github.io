---
title: "Data Agent Inference Fundamentals: Prefill, KV Cache, and 6 Concepts Every Data Engineer Needs | Data Agent System Design"
description: "Eight LLM inference concepts explained through data engineering analogies: prefill, decode, KV cache, context window, quantization, continuous batching, speculative decoding, and LoRA."
pubDate: 2027-01-01
heroImage: ../../assets/llm-inference-fundamentals-data-hero.svg
tags: ["data agents", "foundational", "LLM", "inference", "data-agent-system-design"]
---

> **TL;DR**
> - Prefill = index scan. Decode = streaming cursor. KV cache = query result cache. These three map directly to concepts every data engineer knows.
> - Context window is stateless per call — not persistent memory. Every request starts fresh.
> - Quantization (4-bit) is safe for embeddings; use with caution for multi-step reasoning chains.

You are optimizing a data agent's response time. The LLM API doc mentions prefill, KV cache, and decode latency. The infra team asks if you want to enable speculative decoding. You have no idea what any of this means — but you do know index scans, result caches, and streaming cursors. Here are 8 inference concepts, each mapped to a data engineering analogy you already use. How do you decide which ones to change, and in what order?

## The short answer

Start by measuring prefill and decode separately. A slow p99 is almost always a prefill problem (long system prompt), not a decode problem. Compress the system prompt below 500 tokens. Then evaluate KV cache hit rate. Only after those two optimizations are exhausted should you look at quantization or speculative decoding.

## Common mistakes

**Treating the context window as persistent memory.** The LLM has no memory between calls unless you explicitly include prior context in the prompt. Every call is stateless. Agents that "remember" across turns do so because the developer appends history to each prompt. If you do not append it, the agent starts fresh every time.

**Assuming quantization is always safe.** 4-bit quantization works well for embeddings and classification. For multi-step SQL generation with chain-of-thought reasoning, it introduces quality degradation that shows up in edge cases: wrong column names, wrong aggregation logic, missing JOINs. Test on your specific eval suite before switching.

**Ignoring prefill cost on long system prompts.** A 4,000-token system prompt costs as much to process as the user's question on every single call. That cost multiplies with every request. Compress or cache the system prompt. A well-written 400-token prompt is better than a thorough 4,000-token one.

## Step 1 — Scope

This post covers the 8 inference concepts that affect data agent cost and latency directly. It does not cover training, fine-tuning (except LoRA as a serving concept), or multi-GPU topology. The goal is decision-making confidence for a data engineer operating a production agent.

## Step 2 — Numbers

| Concept | Data eng analogy | Why it matters for agents |
|---|---|---|
| Prefill | Index scan | Long system prompts = slow index scan on every call |
| Decode | Streaming cursor | First token latency = time-to-first-row |
| KV cache | Query result cache | Cache hit = skip prefill re-computation |
| Context window | Working memory (RAM) | Overflow = silent truncation, not an error |
| Quantization | Compressed Parquet | 4-bit = 4x smaller, faster, slightly less precise |
| Continuous batching | Connection pooling | Batching N requests = N× throughput for same GPU |
| Speculative decoding | Read-ahead buffer | Guess next tokens; verify in parallel; correct if wrong |
| LoRA | Materialized view on base model | Fine-tune behavior without retraining the full model |

## Step 3 — Data model

```sql
-- Token usage tracking for cost and latency analysis
CREATE TABLE inference_calls (
  call_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  agent_id         TEXT NOT NULL,
  model_ver        TEXT NOT NULL,
  system_prompt_tokens INT NOT NULL,  -- prefill cost multiplier
  user_tokens      INT NOT NULL,
  output_tokens    INT NOT NULL,
  prefill_ms       INT,               -- NULL if not instrumented
  decode_ms        INT,
  total_ms         INT NOT NULL,
  kv_cache_hit     BOOLEAN NOT NULL DEFAULT false,
  quantization     TEXT,              -- '4bit' | '8bit' | 'fp16' | NULL
  ts               TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX inference_calls_agent_ts ON inference_calls (agent_id, ts DESC);
```

## Step 4 — Request path

```python
import time
from anthropic import Anthropic

client = Anthropic()

def measure_inference(system_prompt: str, user_message: str, model: str = "claude-sonnet-4-6") -> dict:
    t0 = time.monotonic()
    resp = client.messages.create(
        model=model,
        max_tokens=512,
        system=system_prompt,
        messages=[{"role": "user", "content": user_message}],
    )
    total_ms = int((time.monotonic() - t0) * 1000)

    usage = resp.usage
    system_tokens = len(system_prompt.split())   # approximation
    cost_per_input_token = 0.000003              # claude-sonnet-4-6 input pricing

    return {
        "model": model,
        "system_prompt_tokens": system_tokens,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "total_ms": total_ms,
        "prefill_cost_usd": usage.input_tokens * cost_per_input_token,
        "content": resp.content[0].text,
    }

def compare_prompt_lengths() -> None:
    short_sys = "Write PostgreSQL SELECT queries only."
    long_sys = short_sys + " " + " ".join(["Consider table schemas carefully."] * 100)

    r_short = measure_inference(short_sys, "Total revenue last 7 days")
    r_long = measure_inference(long_sys, "Total revenue last 7 days")

    print(f"Short prompt: {r_short['total_ms']}ms, ${r_short['prefill_cost_usd']:.6f}")
    print(f"Long prompt:  {r_long['total_ms']}ms, ${r_long['prefill_cost_usd']:.6f}")
    print(f"Latency delta: {r_long['total_ms'] - r_short['total_ms']}ms")

if __name__ == "__main__":
    r = measure_inference(
        "Write PostgreSQL SELECT queries only.",
        "How many orders came in yesterday?",
    )
    assert r["output_tokens"] > 0
    assert r["total_ms"] < 10_000
    print(f"OK: {r['total_ms']}ms, {r['output_tokens']} output tokens")
```

## Step 5 — Evals

| Test | Setup | Pass threshold |
|---|---|---|
| Prefill cost scaling | 10 prompts from 100 to 4,000 tokens | Latency scales linearly with input tokens |
| KV cache hit detection | Repeat identical system prompt 10x; check latency drop | p50 drops >= 20% on cache hits |
| Quantization quality | 100 SQL generation tasks, fp16 vs 4-bit | 4-bit accuracy within 5% of fp16 |
| Context overflow detection | Prompt at 95% of context window; check truncation | No silent truncation; error or warning returned |

## Step 6 — Failure modes

| Failure | Effect | Mitigation |
|---|---|---|
| Context window overflow | Prompt silently truncated | Count tokens before call; trim history if near limit |
| KV cache invalidation | Cache miss on every call despite identical prompts | Pin system prompt exactly — any whitespace change misses cache |
| 4-bit quantization on reasoning tasks | SQL generation quality degrades | A/B test 4-bit vs fp16 on golden eval set before switching |
| Long decode on complex SQL | p99 latency spikes | Set max_tokens cap; stream response to show progress |

## Step 7 — Rollout

**Week 1:** Instrument all LLM calls with `system_prompt_tokens`, `input_tokens`, `output_tokens`, `total_ms`. Establish baseline cost per call. Identify the top 3 longest system prompts by token count.

**Week 2:** Compress each of those prompts below 500 tokens. Measure prefill latency improvement. A 4,000-token prompt cut to 400 tokens cuts prefill time by roughly 10x.

**Week 3:** Evaluate 4-bit quantization on the embedding model only. Keep the reasoning model at fp16. Run your golden eval set before and after the switch to verify no quality regression. If quality holds, ship it.

**One non-negotiable rule:** measure prefill and decode separately. A slow p99 is usually a prefill problem (long prompt), not a decode problem. Chasing decode optimizations when the bottleneck is prefill wastes time.

---
*Next: when the data the agent reads contains injected instructions, how do you stop a malicious row from hijacking the agent? -> [Data Agent System Design](/tags/data-agent-system-design)*
