#!/usr/bin/env bash
set -euo pipefail

SKIP_OBS=0
SKIP_UI=0
NO_BROWSER=0
REPLAY_MODE=0

for arg in "$@"; do
  case "$arg" in
    --skip-obs) SKIP_OBS=1 ;;
    --skip-ui) SKIP_UI=1 ;;
    --no-browser) NO_BROWSER=1 ;;
    --replay) REPLAY_MODE=1 ;;
  esac
done

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT"

mkdir -p data/postgres data/redis data/qdrant data/eval/runs data/caddy data/tempo data/prometheus data/loki data/grafana
if [[ ! -f .env ]]; then
  cp .env.example .env
  echo "[WARN] Created .env from .env.example. Add API keys if needed."
fi

if ! docker info >/dev/null 2>&1; then
  echo "[WARN] Docker daemon not running. Attempting to start..."
  if [[ "$(uname -s)" == "Darwin" ]]; then
    open -a Docker || true
  else
    sudo systemctl start docker || true
  fi
  for _ in $(seq 1 40); do
    docker info >/dev/null 2>&1 && break
    sleep 3
  done
  docker info >/dev/null 2>&1 || { echo "FAIL: Docker daemon did not start."; exit 1; }
fi

is_port_free() {
  python3 - "$1" <<'PY'
import socket, sys
port = int(sys.argv[1])
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
    try:
        s.bind(("127.0.0.1", port))
        sys.exit(0)
    except OSError:
        sys.exit(1)
PY
}

pick_port() {
  local env_name="$1"
  local def_port="$2"
  local container="$3"
  if [[ -n "$container" ]] && docker inspect -f '{{json .NetworkSettings.Ports}}' "$container" 2>/dev/null | grep -q "\"HostPort\":\"$def_port\""; then
    export "$env_name=$def_port"
    echo "  [OK] $env_name=$def_port (reused $container)"
    return
  fi
  local p="$def_port"
  while ! is_port_free "$p"; do
    p=$((p + 1))
  done
  export "$env_name=$p"
  if [[ "$p" != "$def_port" ]]; then
    echo "  [WARN] $env_name reassigned $def_port -> $p (port busy)"
  else
    echo "  [OK] $env_name=$p"
  fi
}

echo "==> Checking host ports"
pick_port POSTGRES_HOST_PORT 5432 nse-postgres
pick_port REDIS_HOST_PORT 6379 nse-redis
pick_port QDRANT_HTTP_HOST_PORT 6333 nse-qdrant
pick_port QDRANT_GRPC_HOST_PORT 6334 nse-qdrant
pick_port API_HOST_PORT 8000 nse-api
pick_port CADDY_HOST_PORT 8080 nse-caddy
if [[ "$SKIP_OBS" -eq 0 ]]; then
  pick_port TEMPO_HTTP_HOST_PORT 3200 nse-tempo
  pick_port TEMPO_OTLP_GRPC_HOST_PORT 4317 nse-tempo
  pick_port TEMPO_OTLP_HTTP_HOST_PORT 4318 nse-tempo
  pick_port PROMETHEUS_HOST_PORT 9090 nse-prometheus
  pick_port LOKI_HOST_PORT 3100 nse-loki
  pick_port GRAFANA_HOST_PORT 3000 nse-grafana
fi
if [[ "$SKIP_UI" -eq 0 ]]; then
  pick_port UI_HOST_PORT 4200 ""
fi

if [[ "$REPLAY_MODE" -eq 1 ]]; then
  export NSE_MCP_REPLAY_MODE=true
fi

echo "==> Starting stateful infrastructure"
docker compose up -d postgres redis qdrant
sleep 5
docker compose run --rm api alembic upgrade head
docker compose up -d api worker caddy

if [[ "$SKIP_OBS" -eq 0 ]]; then
  echo "==> Starting observability stack"
  docker compose -f docker-compose.yml -f docker-compose.observability.yml up -d tempo prometheus loki grafana
fi

API_URL="http://localhost:${API_HOST_PORT}"
UI_URL=""
if [[ "$SKIP_UI" -eq 0 ]]; then
  mkdir -p desktop/public
  cat > desktop/public/runtime-config.json <<EOF
{
  "apiBaseUrl": "${API_URL}",
  "proxyUrl": "http://localhost:${CADDY_HOST_PORT}",
  "grafanaUrl": "$( [[ "$SKIP_OBS" -eq 0 ]] && echo "http://localhost:${GRAFANA_HOST_PORT}/d/nse-mcp-assistant-overview" || echo "" )",
  "lokiUrl": "$( [[ "$SKIP_OBS" -eq 0 ]] && echo "http://localhost:${GRAFANA_HOST_PORT}/explore" || echo "" )",
  "promUrl": "$( [[ "$SKIP_OBS" -eq 0 ]] && echo "http://localhost:${PROMETHEUS_HOST_PORT}" || echo "" )",
  "tempoUrl": "$( [[ "$SKIP_OBS" -eq 0 ]] && echo "http://localhost:${TEMPO_HTTP_HOST_PORT}/ready" || echo "" )"
}
EOF
  UI_URL="http://localhost:${UI_HOST_PORT}"
  (cd desktop && [[ -d node_modules ]] || npm install)
  (cd desktop && npx ng serve --host 127.0.0.1 --port "${UI_HOST_PORT}" >/tmp/nse-ui.log 2>&1 &)
fi

open_url() {
  local url="$1"
  if command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$url" >/dev/null 2>&1 &
  elif command -v open >/dev/null 2>&1; then
    open "$url" >/dev/null 2>&1 &
  fi
}

if [[ "$NO_BROWSER" -eq 0 ]]; then
  [[ -n "$UI_URL" ]] && open_url "$UI_URL"
  open_url "${API_URL}/docs"
  if [[ "$SKIP_OBS" -eq 0 ]]; then
    open_url "http://localhost:${GRAFANA_HOST_PORT}/d/nse-mcp-assistant-overview"
    open_url "http://localhost:${PROMETHEUS_HOST_PORT}"
  fi
fi

echo "==> Done. API=${API_URL} | Docs=${API_URL}/docs | UI=${UI_URL:-skipped}"
