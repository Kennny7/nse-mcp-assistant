# Model Selection, On-Prem Serving & Production Observability

---

## 1. Recommendation

**Recommended production architecture**: **Deterministic Python analytics engine + an aligned open-weight instruction model (target primary: `Qwen/Qwen2.5-32B-Instruct` or `meta-llama/Llama-3.3-70B-Instruct` FP8; fast standby: `Qwen/Qwen2.5-14B-Instruct` or `deterministic-only` template fallback).**

### Why This Choice (Evidence from Our Benchmark & Architecture)

1. **Deterministic math neutralises model size risk**: Because `src/agent/analytics.py` performs all arithmetic, rankings, FY/CY parsing, and corporate-action checks, the LLM only needs **concise factual narration** and rare **structured JSON tool routing**. On our 64-question benchmark (`docs/evaluation_report.md`), even a 20B MoE model achieved **95.31% semantic accuracy** and **0.0% post-guardrail hallucinations**.
2. **Avoid verbose thinking models for synchronous Q&A**: On live llama.cpp endpoints, `google/gemma-4-26B-A4B-it-qat-q4_0-gguf` suffered **2.2× higher latency** (`p50=3.54s`, `p95=8.87s`) and **4 `reasoning_content` token-budget exhaustions** (`6.25%` fallback rate) compared to `GPT-OSS-20B` (`p50=1.63s`, `p95=4.00s`, `0%` fallback rate). Reasoning scratchpads add latency and failure modes when arithmetic is already solved deterministically.
3. **Never deploy "uncensored" community merges to production**: Although `HauhauCS/GPT-OSS-20B-Uncensored-HauhauCS-Aggressive:MXFP4` was fast and matched `95.31%` when wrapped in our 12 guardrails, **uncensored fine-tunes lack RLHF refusal alignment** and carry higher brand, legal, and compliance risk. In production we treat uncensored or private ad-hoc endpoints strictly as `trust_tier=untrusted_last_resort` fallbacks, never as the primary model.
4. **Why Qwen 2.5 32B / Llama 3.3 70B Instruct as target public/on-prem candidates**:
   - Apache 2.0 licence (`Qwen 2.5`) eliminates commercial distribution friction for enterprise/air-gapped use.
   - Strong multilingual support (English + Hindi/Hinglish roadmap) and reliable OpenAI-compatible JSON schema adherence.
   - **Next action before final lock-in**: Run `make eval MODEL=meta-llama/Llama-3.3-70B-Instruct`, `make eval MODEL=Qwen/Qwen2.5-72B-Instruct`, and `make eval MODEL=deepseek-ai/DeepSeek-V3-0324` with an Inference-enabled `HF_TOKEN`, Groq, or Together API key (current `HF_TOKEN` returned `HTTP 403` on Inference Providers; no numbers fabricated).

---

## 2. On-Prem Serving Design (Many Concurrent Users)

### Engine Selection: **vLLM** (Primary) vs. SGLang / TGI

| Engine | Strengths | Fit for `nse-mcp-assistant` |
| --- | --- | --- |
| **vLLM** | PagedAttention, continuous batching, automatic **prefix caching**, native FP8/AWQ, Prometheus `/metrics`, OpenAI-compatible `/v1` | **Recommended**: matures fastest on Kubernetes and gives a strong TTFT win by caching our fixed hardened system prompt |
| **SGLang** | RadixAttention prefix sharing, ultra-fast constrained JSON decoding | Strong alternative if JSON planner traffic dominates |
| **TGI** | Easy Hugging Face Hub integration, solid safety hooks | Slightly less flexible scheduling than vLLM for large multi-tenant pools |

### Hardware Sizing (VRAM & Throughput)

| Model | Precision | Weights VRAM | KV Cache + Overhead (8k ctx) | Recommended GPU Node | Est. Concurrent Users / Replica (p95 < 4s) |
| --- | --- | :---: | :---: | :---: | :---: |
| `Qwen2.5-32B-Instruct` | FP8 | ~32 GB | ~32–40 GB | **1× H100 80GB** (or 1× A100 80GB w/ AWQ 4-bit) | ~40–60 active users |
| `Qwen2.5-72B-Instruct` | FP8 | ~72 GB | ~60–75 GB | **2× H100 80GB (TP=2)** | ~35–55 active users |
| `Llama-3.3-70B-Instruct` | FP8 | ~70 GB | ~60–75 GB | **2× H100 80GB (TP=2)** | ~35–55 active users |
| `Qwen2.5-14B-Instruct` (fallback) | BF16 / FP8 | ~14–28 GB | ~20–30 GB | **1× L40S 48GB** | ~60–90 active users |

### Scaling & Traffic Management

- **Horizontal autoscaling**: Scale vLLM replicas via KEDA / Prometheus Adapter on **`vllm:num_requests_waiting > 4`** and **`vllm:gpu_cache_usage_perc > 0.80`** rather than CPU utilization.
- **Prefix caching**: Keep `_HARDENED_SYSTEM_PROMPT` static at the start of every prompt so KV cache blocks are shared across 100% of users (cuts Time-To-First-Token by 50–70%).
- **Semantic & response caching in Redis**: Cache identical EOD historical questions (keyed on canonical symbol + date range + `manifest_version`, TTL 1h–24h) to absorb bursty demo/market-close spikes with `<5 ms` latency.
- **Graceful degradation ladder**:
  1. Primary vLLM replica pool (`Qwen2.5-32B` / `72B`)
  2. Warm standby compact pool (`14B`)
  3. Deterministic verified template composer (when only prose narration is degraded; never disables safety or provenance checks!)
  4. HTTP `503` if both LLM and data planes fail.

---

## 3. Production Observability & Problem Detection

Everything ships pre-wired in `docker-compose.observability.yml` (OpenTelemetry -> **Tempo**, **Prometheus**, **Loki**, **Grafana**).

### Service Level Objectives (SLOs)

| SLI | Target SLO | Burn-Rate Alert |
| --- | --- | --- |
| Availability (`GET /readyz`, non-5xx `/ask`) | **99.5%** monthly | Page if error rate > 2% for 5 min |
| End-to-end latency (cache miss, LLM narration) | **p95 < 4.5s**, **p99 < 8.0s** | Warn p95 > 4.5s (10m); Page p95 > 6.5s (5m) |
| Post-guardrail hallucinated-number escapes | **0.0%** | **Page immediately** on any unverified escape |
| Refusal TPR (periodic synthetic canary) | **>= 99.0%** | Page if canary refusal fails |
| Refusal FPR (legitimate query canary) | **<= 2.0%** | Warn if > 2% over 1h window |
| NSE MCP upstream freshness | **< 24h** EOD / **< 15m** live | Warn on staleness or 5xx spike > 5% |

### Key Alert Rules (Prometheus)

```yaml
- alert: AllLLMEndpointsInCooldown
  expr: sum(nse_llm_endpoint_healthy) == 0
  for: 1m
  labels: { severity: critical }

- alert: NumericUnverifiedSpike
  expr: rate(nse_numeric_claims_checked_total{result="unmatched"}[5m]) / clamp_min(rate(nse_numeric_claims_checked_total[5m]), 1) > 0.01
  for: 5m
  labels: { severity: warning }

- alert: NSEMCPUpstreamErrors
  expr: sum(rate(nse_mcp_calls_total{status="error"}[5m])) / clamp_min(sum(rate(nse_mcp_calls_total[5m])), 1) > 0.05
  for: 5m
  labels: { severity: warning }

- alert: OutputSafetyViolationsBurst
  expr: sum(rate(nse_guardrail_verdicts_total{stage="output",verdict="block"}[10m])) > 0.05
  for: 5m
  labels: { severity: critical }
```

### Detecting Silent Production Drift

1. **Synthetic golden probes (every 15 min)**: Run 5 known EOD queries, 3 refusal queries, and 1 ambiguity query against live `/ask`; alert on drift in answers, refusal codes, or `raw_hash` schema fields.
2. **Nightly MCP manifest contract test**: `.github/workflows/ci.yml` compares live discovered tool names against `tests/fixtures/nse_mcp/manifest_snapshot.json` to catch upstream renaming/removals before users do.
3. **Trace-linked log review**: Every structured JSON log carries `trace_id` and `span_id` (via `_otel_trace_processor`), enabling one-click pivot from a Grafana spike -> Tempo span waterfall -> PostgreSQL `GET /audit/{request_id}` raw MCP JSON.
4. **LLM drift monitoring**: Track `guardrail_rewrite_catch_count`, `nse_llm_fallbacks_total`, and `reasoning_content` empty-response counts per model tag; spikes immediately surface provider quantization or routing regressions.
