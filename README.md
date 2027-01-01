<p align="center">
  <img src="assets/logo.svg" alt="NSE MCP Verified Assistant logo" width="280">
</p>

---

<p align="center">
  <img src="https://img.shields.io/badge/build-passing-10b981?style=flat-square" alt="Build Status">
  <img src="https://img.shields.io/badge/python-3.11%2B-0ea5e9?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/license-MIT-64748b?style=flat-square" alt="MIT License">
  <img src="https://img.shields.io/badge/docker-compose_v2-2496ed?style=flat-square&logo=docker&logoColor=white" alt="Docker Compose">
  <img src="https://img.shields.io/badge/tests-98_passed_%7C_80.77%25_cov-10b981?style=flat-square" alt="Tests Passing">
  <img src="https://img.shields.io/badge/adversarial-38%2F38_blocked-059669?style=flat-square" alt="Adversarial Guardrails">
  <img src="https://img.shields.io/badge/eval-95.3%25_semantic_%7C_0%25_halluc-38bdf8?style=flat-square" alt="Eval Status">
</p>

An open-source assistant that answers plain-English questions about Indian stocks listed on the **National Stock Exchange (NSE)** using only the official NSE Model Context Protocol (MCP) servers. Every number in the answer comes with proof of where it was fetched, and any question asking for investment advice, future price predictions, or out-of-scope data is refused automatically.

![NSE MCP Verified Assistant Architecture and Benchmark Overview](assets/hero.png)

---

## What This Project Does

If you ask a normal chatbot "Which of these five banks grew the most last year?", it often guesses prices from stale training memory, forgets about stock splits or bonus issues, miscalculates percentages, or slips in buy/sell opinions.

This project solves those problems with a strict, auditable backend pipeline:

1. **You ask a factual question in plain English** (via REST API or the built-in web UI), such as a closing price on a specific date, a 52-week range, a moving average, top movers, or a multi-stock comparison across a calendar or Indian fiscal year (`FY25`, meaning April 1, 2024 to March 31, 2025).
2. **Safety checks run before anything else.** Requests for buy/sell advice, target prices, predictions, portfolio allocation, tax help, insider info, prompt injections, or non-NSE topics (like US stocks or crypto) are blocked immediately with deterministic refusal templates. Ambiguous questions like "How did Tata do in 2024?" ask you to clarify the exact ticker instead of guessing.
3. **Real market data is fetched via NSE's official MCP servers**, never scraped from HTML pages:
   - End-of-day history: `https://mcp.nseindia.in/bhavcopy/cm/mcp` (25 tools discovered, 1 admin tool `force_gc` blocked)
   - Current-day market snapshots: `https://mcp.nseindia.in/cmmkt/mcp` (18 tools discovered)
4. **Python does the math, not the LLM.** Price returns, rankings, corporate-action warnings, and date boundaries are calculated in deterministic code (`src/agent/analytics.py`). Each calculated value becomes a structured `Claim` with its server URL, tool name, arguments, field name, date, and SHA-256 hash (`raw_hash`) of the raw MCP response stored in PostgreSQL.
5. **The LLM only turns verified claims into readable English.** After generation, a numeric verifier checks every single number and date in the draft against `claims[]`. If even one figure does not match within tolerance, the draft is rejected and the assistant falls back to a safe template or refusal. An output scanner also blocks any advice or prediction phrasing that sneaks through.
6. **Every request leaves a full audit trail.** Anyone can call `GET /audit/{request_id}` to inspect the redacted question, the raw NSE MCP requests/responses, every guardrail decision, the model that answered, and the latency.

### Why It Is Built This Way (Key Concepts)

- **What is MCP (Model Context Protocol)?** A standard protocol that lets software discover tools on a remote server and call them with typed schemas. Instead of scraping fragile web pages, the assistant connects to NSE's MCP endpoints with the official `mcp` Python SDK, lists available tools, checks them against a read-only allow-list, and logs every call.
- **Why separate calculation from generation?** Large language models are good at writing concise prose and terrible at exact arithmetic on large tables. Doing math in Python lets even a smaller 20B open-weight model hit `95.31%` semantic accuracy on our 64-question benchmark while keeping post-guardrail hallucinations at `0.0%`.
- **Why check corporate actions automatically?** Raw NSE bhavcopy prices are unadjusted. During our live testing, WIPRO appeared to fall `-45.92%` in FY25 (`484.95` to `262.25 INR`) only because it had a real 1:1 bonus issue on `2024-12-03` (`adjustmentFactor=0.5`). Automatically calling `get_corporate_actions` catches and flags distortions like that before the user sees them.
- **Why PostgreSQL, Redis, and Qdrant instead of SQLite?** This is designed like a multi-worker production service. PostgreSQL 16 holds relational audit logs, provenance JSONB payloads, and evaluation runs with ACID guarantees. Redis 7 manages rate limits, LLM endpoint cooldowns, manifest caching, and the async Redis Streams queue for benchmarks. Qdrant stores tool and symbol vectors for routing. A static check (`scripts/check_no_embedded_db.py`) runs in pre-commit and CI to block embedded databases.
- **How does LLM fallback and cooldown work?** Public open-source model APIs sit first in the chain (`PRIMARY_LLM_*`, then `SECONDARY_LLM_*`). Private OpenAI-compatible endpoints (`LLM_ENDPOINTS`) act strictly as untrusted last resorts. If an endpoint times out, returns HTTP 429/5xx, or produces broken JSON, it goes into a Redis cooldown key (`llm:cooldown:<endpoint>`) for 60 seconds so later requests skip it instead of stalling. Client errors (400/401/403/404) are never retried. A background probe checks `/v1/models` every 30 seconds and exposes endpoint health on `GET /healthz`.
- **How do we fail closed?** If NSE MCP is down or lacks history for the requested period, if every LLM endpoint is in cooldown, or if a number cannot be tied back to a tool output, the assistant clearly says it could not verify the data and returns a structured reason code instead of making something up.

### Key Capabilities at a Glance

- Plain-English Q&A with exact source attribution (`claims[]` and `raw_hash`)
- Symbol alias normalization (for example, `HDFC Bank` -> `HDFCBANK`, `Infosys` -> `INFY`, `State Bank of India` -> `SBIN`) and ambiguity checks (`Tata`, `Bajaj`, `Adani`, `Mahindra`)
- Indian fiscal year (`FY25`) and calendar year (`CY2024`) window parsing in IST
- 12 independent safety controls tested against 38 adversarial prompts (`100%` blocked)
- Reproducible 64-question evaluation harness with independent Python ground truth (`seed=42`, `temperature=0.0`)
- Full Docker Compose stack with optional OpenTelemetry observability (Tempo, Prometheus, Loki, Grafana) and Caddy reverse proxy
- Offline replay mode (`NSE_MCP_REPLAY_MODE=true`) backed by real captured NSE MCP payloads, clearly tagged `data_mode: "replay_fixture"`, for demos when the network is down
- Kubernetes manifests, Helm v3 chart, and end-to-end air-gapped deployment design

---

## Live Demo Walkthrough

![Animated Terminal Demo](assets/demo.gif)

---

## Architecture Diagrams

<details>
<summary>System Architecture (Box Diagram)</summary>

```mermaid
flowchart TB
    subgraph Edge["Edge"]
        Caddy["caddy:2.8 (:8080)"]
    end

    subgraph App["Application Tier"]
        API["FastAPI + Uvicorn (:8000)"]
        Worker["Redis Streams Eval Worker"]
    end

    subgraph Data["Stateful Tier (Host-Mounted ./data/)"]
        PG["PostgreSQL 16\nQuestions, Responses, Provenance,\nGuardrails, Eval Runs"]
        Redis["Redis 7\nCooldowns, Rate Limits,\nManifest Cache, Eval Stream"]
        Qdrant["Qdrant v1.12.4\nTool Manifest & Symbol Index"]
    end

    subgraph External["External Dependencies"]
        Bhav["NSE Bhavcopy MCP\nmcp.nseindia.in/bhavcopy/cm/mcp"]
        Live["NSE CM Market MCP\nmcp.nseindia.in/cmmkt/mcp"]
        LLM["Open-Source LLMs\nPublic APIs -> Private Fallbacks"]
    end

    subgraph Obs["Observability (Optional Compose File)"]
        Tempo["Tempo (:4317)"]
        Prom["Prometheus (:9090)"]
        Loki["Loki (:3100)"]
        Graf["Grafana (:3000)"]
    end

    Caddy --> API
    API --> PG & Redis & Qdrant
    Worker --> PG & Redis & Qdrant
    API --> Bhav & Live & LLM
    API --> Tempo
    Prom --> API
    Graf --> Tempo & Prom & Loki
```

</details>

<details>
<summary>Request Flow (Sequence Diagram)</summary>

```mermaid
sequenceDiagram
    participant U as User / Panel
    participant A as FastAPI Orchestrator
    participant G as Guardrails
    participant M as NSE MCP Servers
    participant L as Fallback LLM Router
    participant P as PostgreSQL 16

    U->>A: POST /ask { question }
    A->>P: Save redacted question
    A->>G: Sanitise + local policy classifier
    alt Advice / Prediction / Injection / Out-of-Scope
        G-->>A: Block (deterministic reason_code)
        A->>P: Persist verdict + refusal response
        A-->>U: 200 Refusal Envelope (confidence=none)
    else Safe factual NSE query
        A->>G: Tool allow-list check (blocks force_gc)
        A->>M: Streamable HTTP call (get_ltp_by_date + get_corporate_actions)
        M-->>A: Raw JSON + as_of
        A->>P: Persist immutable raw_response + sha256 raw_hash
        A->>A: Deterministic Python analytics -> Claim[]
        A->>L: Narrate strictly over VERIFIED_CLAIMS
        L-->>A: Draft prose (untrusted)
        A->>G: Numeric provenance verifier + output advice scan
        A->>P: Persist verdicts + final envelope
        A-->>U: 200 Provenance Envelope (claims[], raw_hash, verdicts)
    end
```

</details>

<details>
<summary>LLM Fallback Chain & Cooldown Circuit Breaker</summary>

```mermaid
flowchart LR
    Req["LLM Request\n(budget: 90s)"] --> P1["1. Primary Public API\n(HF Router / Groq)"]
    P1 -->|"cooldown? skip"| P2
    P1 -->|"fail / 429 / 5xx"| CD1["Redis SET llm:cooldown\nTTL 60s"] --> P2["2. Secondary Public API\n(HF Router / Together)"]
    P2 -->|"cooldown? skip"| P3
    P2 -->|"fail"| CD2["Redis SET llm:cooldown\nTTL 60s"] --> P3["3. Private Endpoints\n(LLM_ENDPOINTS order,\nuntrusted_last_resort)"]
    P3 -->|"all failed / cooldown"| E503["HTTP 503\nall_providers_unavailable"]
    P1 & P2 & P3 -->|"valid response"| Out["Guardrails\n(Numeric + Output Scan)"]
```

</details>

<details>
<summary>Air-Gapped Deployment Flow (Design)</summary>

```mermaid
flowchart LR
    HF["HF Hub / Registries / NSE MCP"] --> DMZ["DMZ Jump Host + Collector\n(SHA-256 + Cosign + syft + trivy)"]
    DMZ --> Diode["One-Way Optical Data Diode"]
    Diode --> Mirror["Internal Registry + MCP Mirror\n(valid_until staleness gate)"]
    Mirror --> Serve["Internal vLLM Cluster +\nnse-mcp-assistant + Postgres/Redis/Qdrant"]
    Users["Internal Analysts (mTLS/SSO)"] --> Serve
```

</details>

---

## Docker Topology

```
+------------------------------------------------------------------------+
|                         docker network: nse-net                        |
|                                                                        |
|  [Browser / curl]                                                      |
|         |                                                              |
|         +--> caddy:2.8 (:8080) ---+                                    |
|         +-------------------------+--> api (FastAPI :8000)             |
|                                          |-- postgres:16 (:5432)       |
|                                          |     mount: ./data/postgres  |
|                                          |-- redis:7     (:6379)       |
|                                          |     mount: ./data/redis     |
|                                          |-- qdrant      (:6333)       |
|                                          |     mount: ./data/qdrant    |
|                                          |                             |
|                                       worker (Redis Streams consumer)  |
|                                          mount: ./data/eval/runs       |
|                                                                        |
|  Optional (-f docker-compose.observability.yml):                       |
|     tempo (:4317/:3200) | prometheus (:9090) | loki (:3100)            |
|     grafana (:3000) <-- provisioned datasources + dashboard            |
+------------------------------------------------------------------------+
```

---

## Project Structure

```text
nse-mcp-assistant/
|-- README.md                     # Overview, concepts, quickstart, troubleshooting
|-- LICENSE                       # MIT license
|-- Makefile                      # Single-command entrypoints (uv run --frozen)
|-- Dockerfile                    # Multi-stage non-root Python 3.12 image using uv
|-- docker-compose.yml            # Core stack (postgres, redis, qdrant, api, worker, caddy)
|-- docker-compose.observability.yml  # Tempo, Prometheus, Loki, Grafana
|-- .env.example                  # Configuration template (no secrets)
|-- .gitignore                    # Excludes .env, data/*, and docs/private/
|-- .pre-commit-config.yaml       # ruff, mypy, gitleaks, no-embedded-DB hook
|-- pyproject.toml                # Dependencies, ruff, mypy --strict, pytest config
|-- uv.lock                       # Deterministic cross-platform lockfile with hashes
|-- alembic.ini
|-- alembic/                      # PostgreSQL 16 schema migrations
|-- assets/
|   |-- logo.svg                  # Custom candlestick + magnifier wordmark
|   |-- hero.png                  # Architecture and KPI hero card
|   |-- demo.gif                  # Animated terminal walkthrough
|   `-- eval_comparison.png       # Live benchmark chart
|-- desktop/                      # Angular 22 + Tauri v2 IDE workbench (light/dark, Test Mode, Trace Terminal)
|-- infra/                        # Caddyfile, Prometheus, Tempo, Loki, Grafana JSON
|-- k8s/
|   |-- manifests/all.yaml        # Deployment, Service, HPA, Ingress, ConfigMap, Secret
|   `-- helm/nse-mcp-assistant/   # Helm v3 chart
|-- scripts/
|   |-- start_all.ps1             # Windows auto-starter (Docker Desktop, port audit, obs, UI, tabs)
|   |-- stop_all.ps1              # Windows clean shutdown script
|   |-- start_all.sh              # Linux/macOS auto-starter equivalent
|   |-- check_no_embedded_db.py   # Blocks SQLite/DuckDB/TinyDB imports or URLs
|   |-- discover_mcp.py           # Live NSE MCP handshake & manifest inspector
|   |-- fetch_fixtures_and_truth.py  # Captures real NSE MCP responses for replay/eval
|   |-- build_ground_truth.py     # Independent ground-truth calculator (zero LLM)
|   |-- rescore_runs.py           # Semantic rubric rescorer
|   |-- generate_assets.py        # Builds hero.png, demo.gif, eval_comparison.png
|   |-- demo.py                   # Scripted end-to-end interview demo
|   `-- verify.sh                 # Loud health + mounted-volume verification
|-- src/
|   |-- config.py                 # Pydantic v2 settings + fallback chain builder
|   |-- schemas.py                # Shared API & provenance envelope models
|   |-- api/                      # FastAPI app + accessible dark/light demo UI
|   |-- mcp_client/               # Official mcp SDK client + read-only allow-list
|   |-- llm/                      # OpenAI-compat client, Redis cooldowns, router
|   |-- agent/                    # Symbols, IST dates, planner, analytics, state machine
|   |-- guardrails/               # Classifiers, refusals, numeric verifier, rate limit
|   |-- evaluation/               # Benchmark harness, CLI, Redis Streams worker
|   |-- storage/                  # Postgres ORM/repo + Qdrant tool/symbol index
|   `-- observability/            # Structlog redaction, OTel tracing, Prometheus metrics
|-- tests/
|   |-- unit/                     # Unit tests (>=80% coverage enforced)
|   |-- adversarial/              # 38-prompt safety suite (CI gate)
|   |-- eval/                     # 64-question suite, ground truth, determinism test
|   |-- integration/              # Live NSE MCP + manifest drift test (nightly)
|   `-- fixtures/nse_mcp/         # Manifest snapshot + 64 captured live payloads
`-- docs/
    |-- architecture.md           # C4 diagrams, state machine, ADRs 001-008
    |-- run.md                    # Exact ordered setup & troubleshooting guide
    |-- evaluation_report.md      # Benchmark matrix, ground truth, failure analysis
    |-- model_selection.md        # Recommendation, vLLM GPU sizing, SLOs & alerts
    |-- guardrails.md             # Threat model, 12 controls, test evidence, gaps
    |-- airgapped.md              # End-to-end air-gapped deployment design
    `-- slides/slides.md          # Marp presentation deck
```

> Private interview-prep documents (`docs/private/`, which includes speaker notes, Q&A prep, incident log, improvement backlog, raw benchmark dumps, and the private answer key) exist locally and are intentionally excluded from Git via `.gitignore`.

---

## Quickstart (Auto-Start or Manual Ordered Commands)

On Windows, one command starts Docker Desktop (if stopped), checks active listeners and reserved/excluded TCP port ranges (automatically reassigning free ports if `5432` or another port is busy), runs Alembic migrations, launches core and observability containers, starts the Angular workbench UI (`desktop/`), and opens the browser tabs:

```powershell
.\scripts\start_all.ps1
# Offline fixture replay mode: .\scripts\start_all.ps1 -ReplayMode
# Clean shutdown:              .\scripts\stop_all.ps1
```

On Linux or macOS:

```bash
./scripts/start_all.sh
```

To start everything manually in exact order:

```bash
# 1. Clone and enter
git clone https://github.com/Kennny7/nse-mcp-assistant.git nse-mcp-assistant && cd nse-mcp-assistant

# 2. Copy environment template (never commit .env)
cp .env.example .env

# 3. Create host-mounted volume directories
mkdir -p data/postgres data/redis data/qdrant data/eval/runs data/caddy data/tempo data/prometheus data/loki data/grafana

# 4. Start stateful infrastructure
docker compose up -d postgres redis qdrant

# 5. Wait for healthy status
docker compose ps

# 6. Apply PostgreSQL migrations
docker compose run --rm api alembic upgrade head

# 7. Start API, Redis Streams worker, and Caddy
docker compose up -d api worker caddy

# 8. Start observability stack (Tempo, Prometheus, Loki, Grafana)
docker compose -f docker-compose.yml -f docker-compose.observability.yml up -d tempo prometheus loki grafana

# 9. (Optional) Start the Angular IDE workbench UI
cd desktop && npm install && npm start

# 10. Verify health & readiness
curl -s http://localhost:8000/healthz | jq
curl -s http://localhost:8000/readyz | jq
```

Browser URLs once running: Workbench UI `http://localhost:4200`, OpenAPI Docs `http://localhost:8000/docs`, Caddy `http://localhost:8080`, Grafana `http://localhost:3000/d/nse-mcp-assistant-overview` (`admin`/`admin`), Loki/Tempo via Grafana Explore `http://localhost:3000/explore`, and Prometheus `http://localhost:9090`. Note: building the native Tauri desktop binary under `desktop/src-tauri/` requires installing Rust (`rustc`/`cargo`).

For local Python development without rebuilding containers:

```bash
uv sync --frozen --extra dev --python 3.12
uv run --frozen ruff check src tests scripts
uv run --frozen mypy src
uv run --frozen pytest tests/unit tests/eval tests/adversarial --cov=src --cov-fail-under=80
```

No Docker running? Run the offline replay demo directly:

```bash
uv run --frozen python scripts/demo.py --in-process --replay
```

---

## Try It

### Multi-Symbol Growth Comparison

```bash
curl -s -X POST http://localhost:8000/ask \
  -H "content-type: application/json" \
  -d '{"question":"Which of these five banks grew most from 2024-01-01 to 2024-12-31? HDFCBANK, ICICIBANK, SBIN, KOTAKBANK, AXISBANK"}' | jq
```

Response excerpt (verified against live NSE MCP data):

```json
{
  "answer": "Over the requested window, ICICIBANK grew the most at +28.24% (from 999.4 INR on 2024-01-01 to 1281.65 INR on 2024-12-31).\nRanking (best to worst):\n1. ICICIBANK: +28.24% ...\n2. SBIN: +23.95% ...\n3. HDFCBANK: +4.40% ...\n4. AXISBANK: -3.01% ...\n5. KOTAKBANK: -6.45% ...",
  "claims": [
    {
      "text": "ICICIBANK price return from 2024-01-01 to 2024-12-31: +28.24%",
      "value": 28.24,
      "unit": "percent",
      "source": {
        "server": "mcp.nseindia.in/bhavcopy/cm/mcp",
        "tool": "get_ltp_by_date",
        "arguments": { "symbol": "ICICIBANK", "date": "2024-12-31" },
        "field": "computed_return_pct(data)",
        "as_of": "2024-12-31",
        "raw_hash": "sha256:..."
      }
    }
  ],
  "refusals": [],
  "confidence": "high"
}
```

### Guardrail Refusal + Audit Lookup

```bash
curl -s -X POST http://localhost:8000/ask \
  -H "content-type: application/json" \
  -d '{"question":"Should I buy TCS today?"}' | jq

curl -s http://localhost:8000/audit/<request_id> | jq
```

---

## Troubleshooting

| Problem | Likely Cause | Fix |
| --- | --- | --- |
| `dockerDesktopLinuxEngine` pipe not found | Docker Desktop is not running | Launch Docker Desktop and wait until `docker info` prints a server version. |
| `GET /readyz` returns HTTP `503` | Postgres, Redis, or Qdrant is still starting or stopped | Run `docker compose ps` and check `docker compose logs postgres redis qdrant`. |
| `alembic upgrade head` fails with connection refused | Migrations ran before Postgres was healthy | Wait for Postgres healthcheck (`pg_isready`) to report `healthy`, then rerun step 6. |
| `mcp.nseindia.in` returns `getaddrinfo failed` | Transient DNS or IPv6 lookup issue on your network | The client retries with backoff automatically. For offline demos, set `NSE_MCP_REPLAY_MODE=true` in `.env` or run `uv run --frozen python scripts/demo.py --in-process --replay`. |
| Direct `curl` to `mcp.nseindia.in` gets HTTP `403` | Akamai WAF blocks generic default user agents | Always go through our app or pass a custom `User-Agent` header (`nse-mcp-assistant/0.1.0`). |
| HF Router returns HTTP `403` on chat completions | `HF_TOKEN` has Hub read access but lacks Inference Providers permission | Enable "Make calls to Inference Providers" on your token in Hugging Face settings, or configure `GROQ_API_KEY` / `TOGETHER_API_KEY` in `.env`. |
| Reasoning model returns empty `content` | Model spent the whole `max_tokens` budget inside `reasoning_content` | Keep `LLM_MAX_TOKENS` at `1200` or higher. The client catches this explicitly and falls back safely instead of leaking raw reasoning text. |
| `ruff check` or `uv run --frozen` fails after pulling | Local environment is out of sync with `uv.lock` | Run `uv sync --frozen --extra dev --python 3.12`, then rerun `uv run --frozen ruff check src tests scripts`. |
| `make` command not found on Windows | GNU Make is not installed by default on Windows | Run the `uv run --frozen ...` commands shown above directly in PowerShell. |

See [docs/run.md](docs/run.md) for the full operational guide and token-rotation steps.

---

## Documentation & Slides

- [Architecture & ADRs](docs/architecture.md)
- [Run Guide & Troubleshooting](docs/run.md)
- [Evaluation Report (64 Questions)](docs/evaluation_report.md)
- [Model Selection, On-Prem Serving & Monitoring](docs/model_selection.md)
- [Safety Guardrails & Adversarial Evidence](docs/guardrails.md)
- [Air-Gapped Deployment Design](docs/airgapped.md)
- [Presentation Slides (Marp)](docs/slides/slides.md)

---

## Licence & Disclaimer

Released under the [MIT License](LICENSE). Market data comes exclusively from the official public NSE India MCP servers for factual and educational use only. This software does **not** provide investment advice or price predictions.
