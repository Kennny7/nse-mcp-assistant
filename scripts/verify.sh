#!/usr/bin/env bash
set -euo pipefail

echo "=== NSE MCP Assistant Verification ==="

REQUIRED_DIRS=("data/postgres" "data/redis" "data/qdrant")
for dir in "${REQUIRED_DIRS[@]}"; do
  if [[ ! -d "$dir" ]]; then
    echo "FAIL: Missing mounted volume directory: $dir" >&2
    exit 1
  fi
  echo "OK: volume directory present: $dir"
done

SERVICES=("nse-postgres" "nse-redis" "nse-qdrant" "nse-api" "nse-worker" "nse-caddy")
for svc in "${SERVICES[@]}"; do
  state="$(docker inspect -f '{{.State.Status}}' "$svc" 2>/dev/null || echo 'missing')"
  if [[ "$state" != "running" ]]; then
    echo "FAIL: Container $svc is '$state' (expected 'running')" >&2
    exit 1
  fi
  echo "OK: container running: $svc"
done

echo "--- Checking /healthz ---"
curl -fsS http://localhost:8000/healthz | python3 -m json.tool

echo "--- Checking /readyz ---"
curl -fsS http://localhost:8000/readyz | python3 -m json.tool

echo "ALL CHECKS PASSED."
