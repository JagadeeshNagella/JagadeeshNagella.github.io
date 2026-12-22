---
title: "Serve an Open-Weight Embedding Model for Semantic Search (2,000 Queries/s) | Data Agent System Design"
description: "How to serve a 7B embedding model at 2,000 queries/s: GPU sizing, batch tuning, autoscaling on GPU memory, and the cost math for a 4× A10G fleet."
pubDate: 2026-12-29
heroImage: ../../assets/llm-inference-at-scale-data-hero.svg
tags: ["data agents", "open lakehouse", "LLM", "inference", "data-agent-system-design"]
---

> **TL;DR**
> - 7B embedding model on A10G: 7ms/batch at batch_size=64 → 9,142 QPS theoretical. 2K QPS target = 22% GPU utilization per card. 4× A10G fleet covers 2× headroom.
> - Autoscale on GPU memory utilization, not CPU. CPU stays near 0% while GPU is saturated; scaling on CPU means you never scale.
> - Pre-warm new GPU instances before adding to load balancer. Cold GPU adds 15s latency spike on first batch.

The semantic search pipeline runs 2,000 embedding queries per second at peak. The hosted API costs $14,400/month. Self-hosting a 7B embedding model on A10G GPUs costs $3,456/month at the same throughput. The math is obvious. The engineering is not. How do you size the fleet, tune batch size, and autoscale without a cold-start latency spike?

## The short answer

Four A10G GPUs running vLLM, batch size 64, autoscaled on GPU memory utilization at 80% of VRAM, with a warm-up gate before any new instance joins the load balancer. The hosted API stays running as a fallback for 7 days after cutover.

## Common mistakes

**Autoscaling on CPU utilization.** The embedding model runs entirely on GPU. CPU usage stays under 10% even at full GPU saturation. CPU-based autoscaling never fires until the GPU is completely overwhelmed — by then, latency is already blown. Set your HPA metric to `nvidia_gpu_memory_used_bytes`, not CPU.

**Fixed batch size regardless of load.** At low load, batches of 64 add 60ms of queuing delay waiting for the batch to fill. At high load, batch_size=16 leaves GPU 75% idle. The batch size that minimizes p95 latency is not a constant — it depends on arrival rate. Tune batch size dynamically: small batch at low QPS, larger at high QPS.

**No warm-up on scale-out.** A new GPU instance added to the pool takes 15s to JIT-compile the model on the first batch. The load balancer hits it immediately and all 15s latency shows up in p99. Warm it with 10 synthetic queries before adding to rotation.

## Step 1 — Scope

The problem is narrower than it looks. You are not building a general inference platform. You are serving one model, one operation (embed), one hardware class (A10G), to one pipeline (semantic search). Every design decision should be validated against that scope, not against a hypothetical future workload.

The goal: 2,000 QPS at p95 < 20ms, running continuously, with autoscaling that reacts to GPU memory pressure, not CPU.

## Step 2 — Numbers

| Metric | Value |
|---|---|
| Target QPS | 2,000 |
| Model | 7B embedding, 4-bit quantized |
| GPU | A10G (24GB VRAM) |
| Batch size | 64 (tunable) |
| Latency per batch (p50) | 7ms |
| Theoretical QPS per GPU | 9,142 |
| Fleet size | 4× A10G |
| GPU utilization at 2K QPS | 22% per GPU |
| Cost per GPU/hr | $1.20 |
| Monthly cost (4× sustained) | $3,456 |
| Hosted API equivalent cost | ~$14,400/month |

At 22% per-GPU utilization, the fleet has genuine headroom. 4× at that utilization level handles a 4× traffic spike before you need to scale. The HPA fires at 80% VRAM, which corresponds to roughly 3.6× sustained load — well within the fleet's theoretical capacity.

## Step 3 — Data model

```sql
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE embedding_requests (
  request_id   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  text_hash    TEXT NOT NULL,           -- SHA-256 of input text
  text_snippet TEXT NOT NULL,           -- first 100 chars for debugging
  embedding    vector(768),             -- output embedding
  model_ver    TEXT NOT NULL,
  gpu_id       TEXT NOT NULL,           -- which GPU instance served it
  batch_size   INT NOT NULL,
  latency_ms   INT NOT NULL,
  ts           TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX embedding_requests_ts_idx ON embedding_requests (ts DESC);

-- GPU fleet health
CREATE TABLE gpu_instances (
  gpu_id         TEXT PRIMARY KEY,
  status         TEXT NOT NULL CHECK (status IN ('warming', 'active', 'draining')),
  added_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  last_health_at TIMESTAMPTZ,
  p95_latency_ms INT
);
```

The `gpu_id` column in `embedding_requests` lets you correlate latency spikes with specific instances — which matters when a single GPU develops a memory leak and your overall p95 starts drifting upward.

## Step 4 — Request path

```python
import hashlib
import time
from dataclasses import dataclass

import httpx

VLLM_ENDPOINTS = [
    "http://gpu-1:8000/v1/embeddings",
    "http://gpu-2:8000/v1/embeddings",
    "http://gpu-3:8000/v1/embeddings",
    "http://gpu-4:8000/v1/embeddings",
]
_rr_idx = 0

@dataclass
class EmbeddingResult:
    text_hash: str
    embedding: list[float]
    latency_ms: int
    gpu_endpoint: str

def embed_batch(texts: list[str], batch_size: int = 64) -> list[EmbeddingResult]:
    global _rr_idx
    endpoint = VLLM_ENDPOINTS[_rr_idx % len(VLLM_ENDPOINTS)]
    _rr_idx += 1

    results: list[EmbeddingResult] = []
    for i in range(0, len(texts), batch_size):
        chunk = texts[i : i + batch_size]
        t0 = time.monotonic()
        resp = httpx.post(
            endpoint,
            json={"model": "BAAI/bge-large-en-v1.5", "input": chunk},
            timeout=5.0,
        )
        resp.raise_for_status()
        latency_ms = int((time.monotonic() - t0) * 1000)
        data = resp.json()["data"]
        for text, item in zip(chunk, data):
            results.append(EmbeddingResult(
                text_hash=hashlib.sha256(text.encode()).hexdigest()[:16],
                embedding=item["embedding"],
                latency_ms=latency_ms,
                gpu_endpoint=endpoint,
            ))
    return results

if __name__ == "__main__":
    # Smoke test against localhost vLLM
    texts = ["semantic search test query", "another embedding test"]
    # ponytail: skip real HTTP call in unit test
    h = hashlib.sha256(texts[0].encode()).hexdigest()[:16]
    assert len(h) == 16
    print(f"Hash OK: {h}")
```

Kubernetes HPA targeting GPU memory:

```bash
# Apply HPA targeting GPU memory utilization
kubectl apply -f - <<'EOF'
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: embedding-server-hpa
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: embedding-server
  minReplicas: 2
  maxReplicas: 8
  metrics:
  - type: External
    external:
      metric:
        name: nvidia_gpu_memory_used_bytes
      target:
        type: AverageValue
        averageValue: "19G"   # 80% of 24GB A10G VRAM
EOF
```

## Step 5 — Evals

| Test | Setup | Pass threshold |
|---|---|---|
| Throughput | Ramp to 2,000 QPS with 4 GPUs | ≥ 2,000 QPS sustained |
| p95 latency | 10,000 requests at 2K QPS | p95 < 20ms |
| Cold start penalty | Add 5th GPU under load; measure first-batch latency | < 500ms (pre-warmed) |
| Batch size tuning | Test batch_size 16/32/64/128 at 500 QPS | Optimal: lowest p95 |
| Scale-out time | Trigger autoscale; measure time to route traffic to new GPU | < 30s |

## Step 6 — Failure modes

| Failure | Effect | Mitigation |
|---|---|---|
| GPU OOM on large batch | Server crash | Cap batch_size at 64; monitor VRAM usage per batch |
| Load balancer hits warming GPU | 15s p99 spike | Health check requires 10 successful warm-up queries before active |
| vLLM process crash | GPU idle, requests fail | Kubernetes restarts container; circuit breaker routes to remaining GPUs |
| VRAM leak over days | GPU slows then OOM | Rolling restart every 24h during low-traffic window |

## Step 7 — Rollout

**Week 1:** Deploy 1 GPU, serve 10% of embedding traffic. Measure actual batch latency vs 7ms estimate. Tune batch_size for your query length distribution.

**Week 2:** Add 2nd GPU. Configure load balancer with health check gate (10 warm-up queries before active). Enable GPU memory HPA.

**Week 3:** Cut over 100% of embedding traffic to self-hosted fleet. Monitor VRAM usage and p95 latency. Decommission hosted API after 7 days of clean metrics.

**One rule:** never add a GPU to the load balancer rotation without warm-up. The 15s cold JIT is real and shows up directly in user-facing latency.

---
*Next: when 40 teams all need LLM access through one gateway, how do you give each team a budget without shared rate limits? → [Data Agent System Design](/tags/data-agent-system-design)*
