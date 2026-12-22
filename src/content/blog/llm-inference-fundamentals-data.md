---
title: "Data Agent Inference Fundamentals: Prefill, KV Cache, and 6 Concepts Every Data Engineer Needs | Data Agent System Design"
description: "Eight LLM inference concepts explained through data engineering analogies: prefill, decode, KV cache, context window, quantization, continuous batching, speculative decoding, and LoRA."
pubDate: 2027-01-01
heroImage: ../../assets/llm-inference-fundamentals-data-hero.svg
tags: ["data agents", "foundational", "LLM", "inference", "data-agent-system-design"]
---

> **TL;DR**
> - Prefill (~1ms/100 tokens on A10G) is parallelizable. Decode (~10ms/token) is sequential and is your actual latency bottleneck.
> - Anthropic prompt caching skips prefill entirely for static context (schema, few-shot examples), cutting input token cost by 90%.
> - Self-host with vLLM only above ~500 QPS. Below that, the API is cheaper once you factor in GPU cost and ops overhead.
> - `.split()` undercounts tokens by 30-40%. Use `anthropic.count_tokens()` before budgeting or rate-limiting.

You have a data agent in production. The infra team asks whether to self-host vLLM or stay on the API. Your schema context is 2,000 tokens on every call. Response times are inconsistent. This post gives you the numbers and decision logic to answer those questions without guessing.

## Common mistakes

**Using `.split()` for token counting.** Word splitting undercounts BPE tokens by 30-40%. A 1,000-word system prompt is not 1,000 tokens. Use `anthropic.count_tokens()` before you build any cost model or rate limiter.

**Not enabling prefix caching.** If your system prompt includes a static schema block, every request pays full prefill cost unless you enable caching. On vLLM, `--enable-prefix-caching` is a free flag. On the Anthropic API, `cache_control` on the message block is a one-line change.

**Self-hosting below 100 QPS.** GPU instance cost plus on-call burden makes self-hosting more expensive than the API until roughly 500 QPS sustained. Below that threshold the API wins on total cost of ownership.

**Ignoring Anthropic prompt caching for long static context.** A 2,000-token schema block sent on every call with no cache_control set costs 10-20x more than it needs to.

## Step 1 — Scope

This post covers the inference concepts that affect data agent cost and latency in production: prefill vs decode timing, KV cache behavior, token counting, and the API vs self-host tradeoff. It does not cover training, embedding model selection, or multi-GPU topology. The goal is decision-making confidence for a data engineer who already has a running agent and needs to tune it.

## Step 2 — Numbers

| Metric | Target |
|---|---|
| p95 prefill (2K tokens, cached) | < 5 ms |
| p95 decode (50 output tokens) | < 600 ms |
| Throughput (vLLM, 4× A10G) | 793 tok/s |
| Prompt cache hit rate (static schema) | > 90% |
| Token count error (`.split()` vs BPE) | 30–40% |
| Self-host break-even vs API | ~500 QPS |

## Step 3 — Decision table: API vs self-host

The right deployment choice depends on two inputs: request volume and data sensitivity.

```
Is the data PII or PHI?
├── Yes → Self-host regardless of QPS
└── No → Check QPS
    ├── < 50 QPS  → Anthropic API + prompt caching
    ├── 50–500 QPS → Anthropic API + prompt caching + request batching
    └── > 500 QPS → Self-host vLLM on 4× A10G
```

At > 500 QPS, vLLM delivers ~793 tok/s on 4× A10G. The Anthropic API runs at roughly 100 tok/s at p95. The throughput gap closes the cost gap once you amortize the GPU instance cost across enough requests.

Below 500 QPS, that math reverses. A single `g5.12xlarge` (4× A10G) costs ~$16/hr on-demand. At 100 QPS with 150 output tokens per request, the API at $0.000015/token costs ~$0.0225/req, or $2.25/hr at that QPS. The GPU instance is 7x more expensive before you add engineering hours.

## Step 4 — Request path with code

### Prefill vs decode: where the latency lives

Prefill processes all input tokens in parallel. On a single A10G, that runs at roughly 1ms per 100 tokens. For a 2,000-token system prompt plus a 50-token question, prefill takes about 21ms.

Decode is sequential: each output token depends on the previous one. At ~10ms per token on an A10G, 50 output tokens costs ~500ms. That is your actual latency budget. Prefill is fast and parallelizable. Decode is not.

For a request with a 2,000-token system prompt and a 50-token answer:
- Prefill: (2,000 + 50) / 100 × 1ms = ~21ms
- Decode: 50 × 10ms = ~500ms
- Total: ~521ms

Prompt caching eliminates the prefill cost for the cached portion. On repeat calls with the same schema context, prefill drops from ~20ms to ~1ms.

### Token counting

```python
import anthropic

client = anthropic.Anthropic()

response = client.messages.count_tokens(
    model="claude-sonnet-4-6",
    system=system_prompt,
    messages=[{"role": "user", "content": question}]
)
print(f"Input tokens: {response.input_tokens}")
```

Call this before you send the actual request if you need accurate cost estimates or want to gate on context window size. `.split()` will give you a number 30-40% lower than reality.

### Anthropic prompt caching

Static content (schema context, few-shot examples, table descriptions) should be marked for caching. Cached tokens cost 90% less on re-use and skip prefill on cache hits. The cache TTL is 5 minutes.

```python
messages=[{
    "role": "user",
    "content": [
        {
            "type": "text",
            "text": schema_context,
            "cache_control": {"type": "ephemeral"}
        },
        {
            "type": "text",
            "text": question
        }
    ]
}]
```

The schema_context block is cached after the first call. Subsequent calls within 5 minutes skip its prefill entirely. For a data agent hitting the same schema repeatedly, this is the highest-leverage single change available on the API path.

### vLLM key settings for data agents

If you are past the 500 QPS threshold or handling sensitive data:

```bash
vllm serve BAAI/bge-large-en-v1.5 \
  --max-model-len 8192 \
  --gpu-memory-utilization 0.85 \
  --enable-prefix-caching \
  --max-num-seqs 256
```

`--enable-prefix-caching` reuses KV blocks for requests that share an identical prefix (e.g., the same system prompt). This is the vLLM equivalent of Anthropic's prompt caching. It is off by default and costs nothing to enable.

`--max-num-seqs 256` caps concurrent sequences. The KV cache for a 128K context window at bf16 is ~32GB per request. At 200 concurrent requests that is 6.4TB of KV state. That does not fit on four A10Gs (96GB total). vLLM's PagedAttention manages this by paging KV blocks like virtual memory, but you still need a realistic `--max-num-seqs` to avoid OOM at peak load. Start at 64 and raise it after measuring GPU memory at p95 concurrency.

### LoRA adapters per tenant

If you are fine-tuning per tenant rather than per use case:

```bash
vllm serve base-model --enable-lora --max-loras 8
```

Then per-request:

```python
extra_body={
    "lora_request": {
        "lora_name": "tenant_acme",
        "lora_path": "/adapters/acme"
    }
}
```

vLLM hot-swaps the adapter without reloading the base model. `--max-loras 8` keeps 8 adapters in GPU memory simultaneously. Tenants beyond that threshold are loaded from disk on demand, adding a few hundred milliseconds on the first request.

## Step 5 — Evals

| Test | Setup | Pass threshold |
|---|---|---|
| Prompt cache hit rate | 100 calls with identical schema_context block | > 90% cache hits in `usage.cache_read_input_tokens` |
| Token count accuracy | 50 prompts: compare `.split()` vs `count_tokens()` | Error < 5% (`.split()` will fail this) |
| Prefill vs decode latency | Stream responses, record time-to-first-token and time-to-last-token | Prefill < 50ms for 2K cached context |
| KV cache OOM at concurrency | Ramp to `--max-num-seqs` concurrent requests | No GPU OOM; p95 latency < 2× baseline |

## Step 6 — Failure modes

| Failure | Effect | Mitigation |
|---|---|---|
| `.split()` token count | 30-40% error, wrong cost estimates and rate limits | `anthropic.count_tokens()` or `tiktoken` |
| No prefix caching | Every request pays full prefill cost | `--enable-prefix-caching` on vLLM; `cache_control` on API |
| KV cache OOM at high concurrency | GPU OOM crash | PagedAttention (vLLM default); tune `--max-num-seqs` |
| Self-host at low QPS | 7-10x higher cost than API | Use API below 500 QPS threshold |
| Cache TTL miss | 5-min Anthropic cache expires between bursts | Structure batches to fit within TTL; monitor `cache_read_input_tokens` |
| Long decode on complex SQL | p99 latency spikes | Set `max_tokens` cap; stream to show progress |

## Step 7 — Rollout

**Week 1:** Add `count_tokens()` calls to your instrumentation. Record `input_tokens`, `output_tokens`, and `cache_read_input_tokens` on every call. Establish baseline cost per call and cache hit rate. If cache hit rate on your static schema context is below 90%, that is the first fix.

**Week 2:** Add `cache_control: ephemeral` to your schema context block. Measure cache hit rate. At > 90% hit rate on a 2,000-token schema, you cut input token cost by roughly 85% on cached calls. If you are on vLLM, add `--enable-prefix-caching` to the serve command and restart.

**Week 3:** Check your QPS. If you are under 500 QPS, stop. API is cheaper. If you are over 500 QPS or handling PII/PHI data, benchmark vLLM on 4× A10G with `--max-num-seqs 64`, watch GPU memory at p95 concurrency, and raise the limit incrementally.

One rule that does not change with scale: measure prefill and decode latency separately. Time-to-first-token is your prefill metric. Total response time minus time-to-first-token is your decode metric. A slow p99 on a data agent is almost always a prefill problem (long uncached context), not a decode problem. Fix the prefill path first.

---
*Next: when the data the agent reads contains injected instructions, how do you stop a malicious row from hijacking the agent? -> [Data Agent System Design](/tags/data-agent-system-design)*
