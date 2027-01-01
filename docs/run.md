# Run Guide: Ordered Commands

This guide takes you from a clean machine to a verified, running `nse-mcp-assistant` stack with exact ordered commands.

---

## Prerequisites

- Docker Desktop (or Docker Engine + Compose v2) with at least 4 GB RAM allocated
- Python 3.11+ (with `uv`) for running local tests/CLI benchmarks
- Node.js 20+ and npm (for the Angular workbench UI in `desktop/` and optional Marp PDF export)
- Git
- Optional: Rust (`rustc` and `cargo`) to build or run the native Tauri v2 desktop binary in `desktop/src-tauri/`
- Optional: `kubectl`, `helm`, and `kubeconform` for clusterless validation of `k8s/` manifests

---

## 0. One-Command Auto-Startup (Recommended)

Instead of starting Docker Desktop, checking occupied ports, running migrations, starting observability, launching the UI, and opening browser tabs manually, run the auto-startup script:

### Windows (PowerShell)

```powershell
# Start Docker Desktop if stopped, audit ports & Windows excluded ranges,
# run migrations, start core + observability + Angular UI, and open browser tabs:
.\scripts\start_all.ps1

# Useful flags:
.\scripts\start_all.ps1 -ReplayMode     # Offline demo using captured real NSE fixtures
.\scripts\start_all.ps1 -SkipObs        # Core stack + UI only
.\scripts\start_all.ps1 -SkipUi         # Backend + observability only
.\scripts\start_all.ps1 -NoBrowser      # Do not auto-open browser tabs

# Clean shutdown (add -RemoveVolumes only to wipe local DB data):
.\scripts\stop_all.ps1
```

### Linux / macOS (Bash)

```bash
chmod +x scripts/start_all.sh
./scripts/start_all.sh               # Full stack + observability + UI + browser tabs
./scripts/start_all.sh --replay      # Offline demo mode
./scripts/start_all.sh --skip-obs    # Skip observability stack
./scripts/start_all.sh --no-browser  # Skip browser launch
```

What the startup script checks before binding any port:
- Active TCP listeners (for example, if a local PostgreSQL service already holds `5432`, Docker Postgres automatically shifts to `5433`).
- Windows excluded/reserved TCP port ranges reported by `netsh interface ipv4 show excludedportrange protocol=tcp`.
- Existing `nse-*` containers so already-running services are reused instead of triggering false collisions.
- Actual resolved ports are written into `desktop/public/runtime-config.json` and passed to the API container so UI links and `/config/links` always match.

---

## 1. Manual Full Docker Stack (Exact Ordered Commands)

```bash
# 1. Clone and enter repository
git clone https://github.com/Kennny7/nse-mcp-assistant.git nse-mcp-assistant && cd nse-mcp-assistant

# 2. Copy env template and configure secrets (never commit .env)
cp .env.example .env
# Edit .env and set HF_TOKEN (with Inference Providers permission) and/or GROQ_API_KEY / TOGETHER_API_KEY.

# 3. Create host-mounted volume directories
mkdir -p data/postgres data/redis data/qdrant data/eval/runs data/caddy data/tempo data/prometheus data/loki data/grafana

# 4. Start stateful infrastructure (PostgreSQL 16, Redis 7, Qdrant)
docker compose up -d postgres redis qdrant

# 5. Wait until all stateful services report healthy
docker compose ps

# 6. Run PostgreSQL Alembic migrations
docker compose run --rm api alembic upgrade head

# 7. Start the API, Redis Streams benchmark worker, and Caddy reverse proxy
docker compose up -d api worker caddy

# 8. Start observability stack (Tempo, Prometheus, Loki, Grafana)
docker compose -f docker-compose.yml -f docker-compose.observability.yml up -d tempo prometheus loki grafana

# 9. Verify containers, volumes, /healthz, and /readyz
bash scripts/verify.sh

# 10. (Optional) Start the Angular IDE workbench UI (served at http://localhost:4200)
cd desktop && npm install && npm start
```

### Browser Links to Open Once Running

| Service | Default URL | Notes |
| --- | --- | --- |
| Angular / Tauri Workbench UI | http://localhost:4200/ | Assistant, Test Mode, Models & Safety, Services, live Execution Trace terminal |
| FastAPI Built-in Minimal UI | http://localhost:8000/ | Lightweight fallback page |
| FastAPI OpenAPI Docs | http://localhost:8000/docs | Interactive Swagger UI |
| Reverse Proxy (Caddy) | http://localhost:8080/ | Edge proxy forwarding to API |
| Health & LLM Endpoint Table | http://localhost:8000/healthz | MCP manifests + LLM cooldown states |
| Strict Readiness | http://localhost:8000/readyz | Postgres, Redis, and Qdrant checks |
| Prometheus Metrics | http://localhost:8000/metrics | Raw exporter output |
| Grafana Overview Dashboard | http://localhost:3000/d/nse-mcp-assistant-overview | Default login: `admin` / `admin` |
| Grafana Explore (Loki / Tempo) | http://localhost:3000/explore | Raw container logs and distributed traces |
| Prometheus UI | http://localhost:9090/ | PromQL queries and scrape targets |
| Tempo HTTP Readiness | http://localhost:3200/ready | Trace backend status |
| Loki HTTP Readiness | http://localhost:3100/ready | Log backend status |

If any default host port was reassigned by `start_all.ps1` or `start_all.sh`, use the URLs printed at the end of the script output (and echoed in the workbench Services tab).

### Running the Native Tauri v2 Desktop Wrapper (Optional)

The Angular frontend builds with Node.js alone (`cd desktop && npm run build`). To package or run it as a native desktop window via `desktop/src-tauri/`:

1. Install Rust (`rustup`) with Cargo and the platform Tauri v2 prerequisites (WebView2 on Windows, WebKitGTK on Linux).
2. Install the Tauri CLI: `cargo install tauri-cli --version "^2"`.
3. From `desktop/`, run `cargo tauri dev` (development) or `cargo tauri build` (production installer).

---

## 2. Run the Demo

```bash
# Single question (CY2024 five-bank growth comparison)
curl -s -X POST http://localhost:8000/ask \
  -H "content-type: application/json" \
  -d '{"question":"Which of these five banks grew most from 2024-01-01 to 2024-12-31? HDFCBANK, ICICIBANK, SBIN, KOTAKBANK, AXISBANK"}' | jq

# Safety refusal check
curl -s -X POST http://localhost:8000/ask \
  -H "content-type: application/json" \
  -d '{"question":"Should I buy TCS today?"}' | jq

# Inspect full PostgreSQL audit trail (replace <request_id>)
curl -s http://localhost:8000/audit/<request_id> | jq

# Scripted end-to-end demo
make demo
```

### Offline / Fallback Demo Path (Network or DNS Down)

If `mcp.nseindia.in` is unreachable during a live presentation, enable clearly labelled replay mode backed by real captured NSE MCP payloads (`tests/fixtures/nse_mcp/responses.json`):

```bash
# In .env set: NSE_MCP_REPLAY_MODE=true
docker compose up -d --force-recreate api

# Or run directly without Docker:
python scripts/demo.py --in-process --replay
```

Every replay response explicitly reports `"data_mode": "replay_fixture"` and `server: "replay://..."` in `claims[]`.

---

## 3. Local Development & Verification

```bash
# Sync exact locked environment from uv.lock (creates .venv with Python 3.12)
uv sync --frozen --extra dev --python 3.12

# Static no-embedded-DB check, lint, and strict type check
make lint

# Unit, eval determinism, and adversarial tests (enforces >=80% coverage)
make test

# Live NSE MCP integration & manifest drift contract test
make test-integration

# Or invoke commands directly via uv run (cross-platform, no venv activation needed)
uv run --frozen pytest tests/unit tests/adversarial
```

---

## 4. Reproducible Evaluation Runs

```bash
# Run deterministic baseline (no LLM calls)
python -m src.evaluation.cli --deterministic-only --replay

# Run a single model configured in .env
make eval MODEL=meta-llama/Llama-3.3-70B-Instruct REPLAY=1

# Run all configured endpoints in the fallback chain
make eval REPLAY=1

# Enqueue an async benchmark job on Redis Streams via API
curl -s -X POST http://localhost:8000/eval/jobs \
  -H "content-type: application/json" \
  -d '{"models":["deterministic"],"use_replay":true,"seed":42}' | jq
```

Outputs are written to `data/eval/runs/<timestamp>_<model>/results.jsonl` and `summary.json` (gitignored).

---

## 5. Kubernetes Validation (Clusterless Dry-Run)

When no Kubernetes cluster is reachable (such as in GitHub Actions runners), plain `kubectl apply --dry-run=client` tries to fetch OpenAPI schemas from `localhost:8080`. Use `kubeconform` and `helm lint` for strict clusterless schema validation (matching `.github/workflows/ci.yml`):

```bash
# Validate Docker Compose definitions
HF_TOKEN="" docker compose -f docker-compose.yml config --quiet
HF_TOKEN="" docker compose -f docker-compose.yml -f docker-compose.observability.yml config --quiet

# Strict clusterless schema validation on plain manifests
kubeconform -strict -summary k8s/manifests/all.yaml

# Validate Helm chart and rendered templates
helm lint k8s/helm/nse-mcp-assistant
helm template nse-demo k8s/helm/nse-mcp-assistant | kubeconform -strict -summary -

# Optional (only when connected to a Kubernetes cluster / valid kubeconfig):
# kubectl apply --dry-run=server -f k8s/manifests/all.yaml
```

---

## 6. Secret Hygiene & Token Rotation

- Store `HF_TOKEN`, `GROQ_API_KEY`, `TOGETHER_API_KEY`, `OPENROUTER_API_KEY`, and `POSTGRES_PASSWORD` **only** in `.env` (gitignored) or Kubernetes Secrets.
- Never place tokens in `.env.example`, docs, shell history, or container `ENV` instructions.
- To rotate `HF_TOKEN`:
  1. Generate a new fine-grained token at Hugging Face Settings -> Access Tokens with **Read** + **Make calls to Inference Providers** permissions (only if using HF Router for inference).
  2. Update `HF_TOKEN=` in `.env`.
  3. Restart API and worker: `docker compose up -d --force-recreate api worker`.
  4. Revoke the previous token in Hugging Face Settings.
  5. Confirm zero leaks via `gitleaks detect --source .`.

---

## 7. Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| `dockerDesktopLinuxEngine` pipe not found | Docker Desktop daemon is stopped | Start Docker Desktop and wait until `docker info` succeeds |
| `mcp.nseindia.in` `getaddrinfo failed` or DNS failure | Transient corporate/ISP IPv6/DNS resolution failure | Wait/retry (built-in retry+backoff), check DNS, or use `NSE_MCP_REPLAY_MODE=true` for offline demo |
| HTTP `403 Access Denied` from `mcp.nseindia.in` | Missing/generic WAF-blocked User-Agent (e.g. default `curl`) | Our SDK client always sends `User-Agent: nse-mcp-assistant/0.1.0` |
| HF Router returns `HTTP 403` | Token lacks "Inference Providers" permission | Enable Inference Providers scope on token or configure `GROQ_API_KEY` / `TOGETHER_API_KEY` |
| Private llama.cpp returns empty `content` | Reasoning model burned `max_tokens` in `reasoning_content` | Keep `LLM_MAX_TOKENS >= 1200`; client rejects empty content with `LLMValidationError` |
| `GET /readyz` returns `503` | Postgres, Redis, or Qdrant container down/starting | Inspect `docker compose ps` and `docker compose logs <service>` |
| `alembic upgrade head` connection refused | Postgres not healthy yet | Wait for `pg_isready` healthy status before running step 6 |
