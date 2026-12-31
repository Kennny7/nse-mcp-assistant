# Run Guide: Ordered Commands

This guide takes you from a clean machine to a verified, running `nse-mcp-assistant` stack with exact ordered commands.

---

## Prerequisites

- Docker Desktop (or Docker Engine + Compose v2) with at least 4 GB RAM allocated
- Python 3.11+ (or `uv`) for running local tests/CLI benchmarks
- Git
- Optional: `kubectl` and `helm` for validating `k8s/` manifests
- Optional: `node`/`npx` for exporting Marp slides to PDF

---

## 1. Full Docker Stack (Recommended Demo Path)

```bash
# 1. Clone and enter repository
git clone https://github.com/Kennny7/nse-mcp-assistant.git nse-mcp-assistant && cd nse-mcp-assistant

# 2. Copy env template and configure secrets (never commit .env)
cp .env.example .env
# Edit .env and set HF_TOKEN (with Inference Providers permission) and/or GROQ_API_KEY / TOGETHER_API_KEY.

# 3. Create host-mounted volume directories
mkdir -p data/postgres data/redis data/qdrant data/eval/runs data/caddy

# 4. Start stateful infrastructure (PostgreSQL 16, Redis 7, Qdrant)
docker compose up -d postgres redis qdrant

# 5. Wait until all stateful services report healthy
docker compose ps

# 6. Run PostgreSQL Alembic migrations
docker compose run --rm api alembic upgrade head

# 7. Start the API, Redis Streams benchmark worker, and Caddy reverse proxy
docker compose up -d api worker caddy

# 8. (Optional) Start full observability stack (Tempo, Prometheus, Loki, Grafana)
docker compose -f docker-compose.yml -f docker-compose.observability.yml up -d

# 9. Verify containers, volumes, /healthz, and /readyz
bash scripts/verify.sh
```

Service URLs once running:

| Service | URL |
| --- | --- |
| Demo Web UI | http://localhost:8000/ |
| FastAPI OpenAPI Docs | http://localhost:8000/docs |
| Reverse Proxy (Caddy) | http://localhost:8080/ |
| Health & LLM Endpoint Table | http://localhost:8000/healthz |
| Strict Readiness | http://localhost:8000/readyz |
| Prometheus Metrics | http://localhost:8000/metrics |
| Grafana Dashboards | http://localhost:3000/ (default `admin` / `admin`) |
| Prometheus UI | http://localhost:9090/ |
| Tempo HTTP | http://localhost:3200/ |
| Loki HTTP | http://localhost:3100/ |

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

## 5. Kubernetes Validation (Dry-Run Only)

```bash
# Validate plain manifests
kubectl apply --dry-run=client -f k8s/manifests/all.yaml

# Validate Helm chart (requires Helm v3)
helm lint k8s/helm/nse-mcp-assistant
helm template nse-demo k8s/helm/nse-mcp-assistant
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
