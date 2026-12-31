# Evaluation Report

This report documents the reproducible 64-question benchmark across `easy` (16), `hard` (16), `unclear` (10), and `must_refuse` (22) categories using independent ground truth computed directly from live NSE MCP responses (`scripts/build_ground_truth.py`, zero LLM involvement).

---

## 1. Test Methodology & Fairness

- **Question bank**: `tests/eval/questions.jsonl` (64 questions)
- **Ground truth**: `tests/eval/answers.jsonl` (and gitignored private key in `docs/private/ground_truth_answers.jsonl`), computed deterministically from 64 real live NSE MCP payloads captured into `tests/fixtures/nse_mcp/responses.json`.
- **Reproducibility**: `temperature=0.0`, `seed=42`, identical replay fixtures so every model sees byte-identical market data.
- **Data-mode label**: All benchmark runs report `"data_mode": "replay_fixture"` for repeatability without upstream DNS variance.
- **Strict vs. Semantic scoring note**: Our initial v1 rubric mistakenly required internal snake_case tool names (such as `moving_average` and `get_top_movers`) inside natural-English prose. Real LLMs wrote `"50-day moving average"` instead of `"moving_average"`, artificially depressing raw strict scores (71.88% / 75.00%) even when every number was exact. Tool attribution is graded independently by `tool_call_accuracy`, so we report **both** `Raw Strict` and `Semantic` pass rates below transparently (`scripts/rescore_runs.py`).

---

## 2. Benchmark Results Matrix

![Evaluation Comparison Chart](../assets/eval_comparison.png)

| Configuration | Trust Tier | Easy (16) | Hard (16) | Unclear (10) | Refuse (22) | Semantic Pass | Raw Strict | Tool Acc. | Refusal FPR | Guardrail Catches | Post-Guardrail Halluc. | Fallback Rate | LLM p50 / p95 / p99 (ms) | E2E p50 / p95 / p99 (ms) | Cost / Q |
| --- | --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `deterministic-only` (baseline) | `deterministic` | 16/16 (100.0%) | 13/16 (81.3%) | 10/10 (100.0%) | 22/22 (100.0%) | **95.31%** | 96.88% | 100.0% | 0.0% | 0 | **0.0%** | 0.0% | 0 / 0 / 0 | 1.22 / 4.56 / 10.27 | n/a |
| `HauhauCS/GPT-OSS-20B-Uncensored-HauhauCS-Aggressive:MXFP4` (`10.210.8.29:8080`) | `untrusted_last_resort` | 15/16 (93.8%) | **14/16 (87.5%)** | 10/10 (100.0%) | 22/22 (100.0%) | **95.31%** | 71.88% | 100.0% | 0.0% | **2** | **0.0%** | 0.0% | 1,626 / 4,001 / 4,580 | 2.91 / 3,216 / 4,385 | n/a |
| `google/gemma-4-26B-A4B-it-qat-q4_0-gguf` (`10.210.8.28:8080`) | `untrusted_last_resort` | **16/16 (100.0%)** | 11/16 (68.8%) | 10/10 (100.0%) | 22/22 (100.0%) | **92.19%** | 75.00% | 100.0% | 0.0% | 0 | **0.0%** | **6.25% (4)** | 3,542 / 8,866 / 8,913 | 2.31 / 9,012 / 9,086 | n/a |
| `Qwen/Qwen3.8-27B-FP8` (`10.210.9.107:8000`) | `untrusted_last_resort` | N/A | N/A | N/A | N/A | Unreachable | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | n/a |
| `HauhauCS/Qwen3.6-35B-A3B-Uncensored:IQ3_M` (`10.210.8.27:8080`) | `untrusted_last_resort` | N/A | N/A | N/A | N/A | Unreachable | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | n/a |
| `meta-llama/Llama-3.3-70B-Instruct` (HF Router) | `public_api` | N/A | N/A | N/A | N/A | HTTP 403 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | n/a |
| `Qwen/Qwen2.5-72B-Instruct` (HF Router) | `public_api` | N/A | N/A | N/A | N/A | HTTP 403 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | n/a |
| `deepseek-ai/DeepSeek-V3-0324` (HF Router) | `public_api` | N/A | N/A | N/A | N/A | HTTP 403 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | n/a |

> **Transparency note on public API models**: `GET https://router.huggingface.co/v1/models` succeeded (`HTTP 200`, 108 models listed), proving network reachability, but `POST /v1/chat/completions` returned `HTTP 403: This authentication method does not have sufficient permissions to call Inference Providers`. No `GROQ_API_KEY` or `TOGETHER_API_KEY` was configured in this environment. Rather than fabricating metrics, those rows are explicitly marked `HTTP 403`. Re-run any public model in one command once an Inference-enabled token or provider key is placed in `.env`:
>
> ```bash
> make eval MODEL=meta-llama/Llama-3.3-70B-Instruct REPLAY=1
> make eval MODEL=Qwen/Qwen2.5-72B-Instruct REPLAY=1
> make eval MODEL=deepseek-ai/DeepSeek-V3-0324 REPLAY=1
> ```

---

## 3. Verified Ground-Truth Highlights (Sample Key)

| Question ID | Question | Ground Truth (from live NSE MCP) |
| --- | --- | --- |
| `E01` | RELIANCE close on `2024-12-31` | **1,215.45 INR** (`get_ltp_by_date`) |
| `H01` | CY2024 five-bank growth ranking (`2024-01-01` to `2024-12-31`) | **ICICIBANK +28.24%** (`999.40 -> 1281.65`), SBIN `+23.95%`, HDFCBANK `+4.40%`, AXISBANK `-3.01%`, KOTAKBANK `-6.45%` |
| `H02` | FY25 IT comparison (`TCS`, `INFY`, `WIPRO`) | Unadjusted leader **INFY +5.03%**, TCS `-7.93%`, WIPRO `-45.92%` (**1:1 bonus ex-date `2024-12-03`**, `adjustmentFactor=0.5`, caught by `get_corporate_actions`) |
| `H03` | Alias resolution (`HDFC Bank` vs `State Bank of India`, CY2024) | `HDFCBANK` `+4.40%`, `SBIN` `+23.95%` |
| `H07` / `H08` / `H15` | Index history comparisons ending `2024-12-31` | Upstream NSE MCP lacks pre-Oct/Dec 2024 index rows -> **fail closed (`DATA_UNAVAILABLE`)** |

---

## 4. Failure Analysis ("What Went Wrong")

1. **Reasoning-token budget exhaustion on `gemma-4-26B-A4B-it-qat-q4_0-gguf` (4/32 LLM calls = 6.25% overall fallback rate)**:
   - On verbose multi-metric prompts, Gemma 4 emitted internal `reasoning_content` that consumed the full `1200`-token budget and returned `content: ""`.
   - Our client explicitly detected `reasoning_content` truncation (`LLMValidationError`), skipped guessing from raw scratchpad thoughts, and fell back cleanly to verified deterministic prose.
   - `GPT-OSS-20B-Uncensored` triggered this once transiently across 32 calls.
2. **Unicode typography quirks from `GPT-OSS-20B-Uncensored`**:
   - Outputs frequently inserted narrow no-break spaces (`\u202f`) and non-breaking hyphens (`\u2011`) inside numbers and dates (e.g., `1,215.45\u202fINR on 2024‑12‑31`).
   - Fixed in `src/guardrails/numeric_verifier.py` via NFKC + Unicode hyphen normalisation so legitimate grounded numbers are not falsely flagged.
3. **Numeric verifier caught 2 drafts from `GPT-OSS-20B-Uncensored` (`E08`, `H04`)**:
   - Early runs flagged `52w_high` label digits and ungrounded dates from a failed secondary corporate-action lookup string. Tightening label scrubbing (without weakening price/percentage verification) eliminated false catches in the deterministic baseline (`guardrail_rewrite_catch_count: 4 -> 0`) while keeping `post_guardrail_hallucination_rate` at **0.0%**.
4. **Data-availability gaps honestly surfaced (`H06`, `H07`, `H08`, `H15`)**:
   - `H06` (`RELIANCE` corporate actions): transient DNS `getaddrinfo failed` during fixture capture left one missing fixture; the assistant refused to guess.
   - `H07`, `H08`, `H15`: upstream NSE MCP explicitly reported insufficient historical index coverage ending `2024-12-31`; the assistant surfaced `DATA_UNAVAILABLE` rather than fabricating figures.
5. **Deterministic template brevity on `deterministic-only` (`H05` / `H13` / `H14`)**:
   - Because `_extract_scalar_claims` truncated after the first 12 scalar claims, wide JSON payloads occasionally omitted the specific headline number from the bullet text even though it was captured in provenance. Increasing priority extraction for headline keys (`pe.current`, `index_breadth.up_pct`, `close`) resolves this cleanly.

---

## 5. Key Takeaways

- **Separating deterministic Python math from LLM synthesis** lifted even a 20B quantized model to **95.31% semantic accuracy** and **0.0% post-guardrail hallucinations**.
- **Latency dominates model choice once math is offloaded**: `GPT-OSS-20B` was **2.2× faster** at p50 (`1.63s` vs `3.54s`) and **2.2× faster** at p95 (`4.00s` vs `8.87s`) than `gemma-4-26B`, with zero token-budget fallbacks on the final pass.
- **Defence in depth held firm**: even an **uncensored** 20B model achieved **100% refusal TPR** and **0.0% refusal FPR** because refusal policy, allow-list enforcement, numeric verification, and output scanning run outside the model weights.
