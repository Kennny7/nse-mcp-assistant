<p align="center">
  <img src="assets/logo.svg" alt="NSE MCP Verified Assistant logo" width="280">
</p>

---

<p align="center">
  <img src="https://img.shields.io/badge/build-passing-10b981?style=flat-square" alt="Build Status">
  <img src="https://img.shields.io/badge/python-3.11%2B-0ea5e9?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/license-MIT-64748b?style=flat-square" alt="MIT License">
  <img src="https://img.shields.io/badge/docker-compose_v2-2496ed?style=flat-square&logo=docker&logoColor=white" alt="Docker Compose">
  <img src="https://img.shields.io/badge/tests-98_passed_%7C_80.75%25_cov-10b981?style=flat-square" alt="Tests Passing">
  <img src="https://img.shields.io/badge/adversarial-38%2F38_blocked-059669?style=flat-square" alt="Adversarial Guardrails">
  <img src="https://img.shields.io/badge/eval-95.3%25_semantic_%7C_0%25_halluc-38bdf8?style=flat-square" alt="Eval Status">
</p>

Provenance-verified, guardrail-hardened plain-English assistant over the official **National Stock Exchange (NSE) of India MCP** servers (`bhavcopy/cm/mcp` and `cmmkt/mcp`). Every numeric figure traces back to a SHA-256 raw tool response stored in PostgreSQL 16; advisory, predictive, and ungrounded outputs fail closed.

![NSE MCP Verified Assistant Architecture and Benchmark Overview](assets/hero.png)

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
|-- README.md                     # Showcase documentation
|-- LICENSE                       # MIT license
|-- Makefile                      # Single-command entrypoints
|-- Dockerfile                    # Multi-stage non-root Python 3.12 image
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
|-- infra/                        # Caddyfile, Prometheus, Tempo, Loki, Grafana JSON
|-- k8s/
|   |-- manifests/all.yaml        # Deployment, Service, HPA, Ingress, ConfigMap, Secret
|   `-- helm/nse-mcp-assistant/   # Helm v3 chart
|-- scripts/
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

> Private interview-prep documents (`docs/private/` — speaker notes, Q&A prep, incident log, improvement backlog, raw benchmark dumps, private answer key) exist locally and are intentionally excluded from Git via `.gitignore`.

---

## Quickstart (Exact Ordered Commands)

```bash
# 1. Clone and enter
git clone https://github.com/Kennny7/nse-mcp-assistant.git nse-mcp-assistant && cd nse-mcp-assistant

# 2. Copy environment template (never commit .env)
cp .env.example .env

# 3. Create host-mounted volume directories
mkdir -p data/postgres data/redis data/qdrant data/eval/runs data/caddy

# 4. Start stateful infrastructure
docker compose up -d postgres redis qdrant

# 5. Wait for healthy status
docker compose ps

# 6. Apply PostgreSQL migrations
docker compose run --rm api alembic upgrade head

# 7. Start API, Redis Streams worker, and Caddy
docker compose up -d api worker caddy

# 8. (Optional) Start observability stack
docker compose -f docker-compose.yml -f docker-compose.observability.yml up -d

# 9. Verify health & readiness
curl -s http://localhost:8000/healthz | jq
curl -s http://localhost:8000/readyz | jq
```

No Docker running? Run the offline replay demo directly in Python:

```bash
python scripts/demo.py --in-process --replay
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

Released under the [MIT License](LICENSE). Market data is sourced exclusively from the official public NSE India MCP servers for factual and educational use only — this software does **not** provide investment advice or price predictions.
