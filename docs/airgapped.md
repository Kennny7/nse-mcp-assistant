# Air-Gapped Deployment Architecture

This document defines the end-to-end **design** for deploying `nse-mcp-assistant` inside an air-gapped enterprise network (no direct outbound internet from serving pods). Every stage maintains cryptographic integrity, auditability, and market-data provenance.

> Design document only — no air-gapped hardware build is required for the local Docker evaluation stack.

---

## 1. End-to-End Architecture Diagram

```mermaid
flowchart LR
    subgraph Ext["Internet Zone (External)"]
        HF["Hugging Face Hub\n(Model Weights + Tokenizers)"]
        Reg["Public Registries\n(Docker Hub / GHCR / PyPI)"]
        NSEMCP["NSE MCP Public Servers\nbhavcopy/cm/mcp & cmmkt/mcp"]
    end

    subgraph DMZ["Staging / Jump Host Zone (DMZ)"]
        Jump["Air-Gap Packager\n(hf snapshot + skopeo + syft + trivy)"]
        Ingest["NSE Market-Data Collector\n(Pull + Raw JSON + SHA-256 Sign)"]
        Sign["Artifact Signing Vault\n(Cosign / GPG HSM)"]
    end

    subgraph Diode["One-Way Transfer Boundary"]
        D1["Optical Data Diode /\nApproved Media Courier\n(Signed Tarballs + Manifests)"]
    end

    subgraph AirGap["Air-Gapped Production Zone (Zero Egress)"]
        IntReg["Internal Harbor Registry\n+ Wheelhouse + Model Bucket"]
        MCPMirror["Internal NSE MCP Mirror\n(Read-Only EOD + Snapshot Cache)"]
        VLLM["Internal vLLM Cluster\n(GPU Nodes, Open-Weight Model)"]
        Core["nse-mcp-assistant API + Worker\nPostgres 16 / Redis 7 / Qdrant"]
        Obs["Internal Observability\nTempo / Prometheus / Loki / Grafana"]
        Users["Internal Analysts / Browser"]
    end

    HF --> Jump
    Reg --> Jump
    NSEMCP --> Ingest
    Jump --> Sign
    Ingest --> Sign
    Sign --> D1
    D1 --> IntReg
    D1 --> MCPMirror
    Users -->|"mTLS"| Core
    Core -->|"Internal MCP HTTP"| MCPMirror
    Core -->|"OpenAI-compat HTTP"| VLLM
    VLLM --> IntReg
    Core --> IntReg
    Core --> Obs
```

---

## 2. Model Acquisition (Quarterly Cadence)

1. **Format policy**: Prefer `safetensors` weights (no arbitrary pickle execution) alongside tokenizer configs, chat templates, and generation configs. For CPU/low-VRAM fallbacks, permit verified `GGUF` artifacts with pinned revisions.
2. **Download on jump host**: Pin an immutable Hugging Face commit SHA (never `main`):
   ```bash
   huggingface-cli download Qwen/Qwen2.5-72B-Instruct \
     --revision <pinned-commit-sha> \
     --local-dir ./stage/models/qwen2.5-72b-instruct \
     --exclude "*.bin" "*.pt"
   ```
3. **Integrity & provenance manifest**:
   - Compute SHA-256 checksums for every weight shard and config file into `SHA256SUMS`.
   - Record licence metadata (Apache 2.0 / Llama Community Licence), model card snapshot, revision SHA, and download timestamp.
   - Sign `SHA256SUMS` and `model-manifest.json` using an offline HSM-backed Cosign or GPG key.
4. **Malware & policy checks**: Scan repository metadata and confirm zero Python `trust_remote_code=True` scripts are required.
5. **Import & verification**: After one-way transfer, verify Cosign/GPG signature and every shard SHA-256 before promoting weights to the internal MinIO/S3-compatible object store used by vLLM.

---

## 3. Software Acquisition (Monthly Cadence)

1. **Container image mirroring**: Use `skopeo` or `crane` on the jump host to mirror pinned digest references (`@sha256:...`, never mutable `:latest` tags):
   - `postgres:16-alpine`
   - `redis:7-alpine`
   - `qdrant/qdrant:v1.12.4`
   - `caddy:2.8-alpine`
   - `grafana/tempo`, `prom/prometheus`, `grafana/loki`, `grafana/grafana`
   - `vllm/vllm-openai` (pinned CUDA-matched release)
   - `nse-mcp-assistant` runtime image (built reproducibly from pinned wheelhouse)
2. **Offline Python wheelhouse & npm cache**: Export pinned hashes from `uv.lock` (`uv export --frozen --no-emit-project --no-dev --format requirements-txt -o lock.txt`), build the wheel bundle (`pip download --only-binary=:all: --require-hashes -r lock.txt`), and vendor static fonts/assets so no container makes outbound CDN calls.
3. **SBOM & Vulnerability Gate**:
   - Generate CycloneDX/SPDX SBOM per image using `syft`.
   - Run `trivy image --offline-scan --severity CRITICAL,HIGH --exit-code 1` before packaging.
   - Attach signed attestation (`cosign attest`) alongside the OCI tar archive.
4. **Import**: Push verified tarballs via `skopeo copy oci-archive:... docker://harbor.internal/...` inside the air-gap. Kubernetes admission controller (`Kyverno` or `OPA Gatekeeper`) rejects unsigned images or images from external registries.

---

## 4. Market Data Ingestion (Daily Cadence + Validity Window)

Because `mcp.nseindia.in` is internet-facing, an air-gapped deployment **cannot query it directly** from serving pods. Instead, deploy a **pull-then-push** mirroring pipeline:

1. **DMZ Collector (Pull)**:
   - Runs immediately after NSE market close (~18:30–19:30 IST) for `bhavcopy/cm/mcp`, and optionally every 5–15 minutes during trading hours (09:15–15:30 IST) if delayed CM snapshots are permitted by policy.
   - Invokes the real NSE MCP protocol, captures **raw JSON responses**, HTTP status, fetch timestamp, server URL, and computes `raw_hash = sha256(payload)`.
   - Also syncs the NSE trading-holiday calendar and corporate-action notices (splits/bonuses).
2. **Bundle & Sign**:
   - Packages daily delta parquet/JSONL + `provenance_index.json` + `valid_until` expiry timestamp + Cosign signature.
3. **One-Way Transfer (Data Diode / Controlled Push)**:
   - Transfers signed delta strictly inward over a hardware optical data diode (UDP/framed-file protocol with Reed-Solomon FEC and receiver-side reassembly) or couriered encrypted media for fully disconnected sites.
   - Receiver validates signature, schema version, row-count anomaly bounds (reject if symbol count drops >5% day-over-day), and checksum before atomic cutover.
4. **Internal NSE MCP Mirror**:
   - Exposes the **exact same MCP Streamable HTTP tool signatures** (`bhavcopy/cm/mcp` and `cmmkt/mcp`) backed by internal PostgreSQL 16 partitions.
   - Serving pods require zero code changes — only `NSE_MCP_BHAVCOPY_URL` and `NSE_MCP_CMMKT_URL` point to `https://mcp-mirror.internal/...`.
5. **Validity Window & Staleness Guard**:
   - Every mirrored snapshot carries `as_of` and `max_staleness_hours` (e.g., 24h on trading days for EOD; 15m for live snapshot mirror).
   - If the latest verified bundle exceeds the validity window, `nse-mcp-assistant` explicitly surfaces a staleness banner or fails closed (`DATA_STALE`) rather than silently serving old quotes as "current".

---

## 5. Internal Serving Topology

| Component | Air-Gapped Deployment | Redundancy / Isolation |
| --- | --- | --- |
| User Gateway | Internal Envoy/NGINX Ingress with corporate SSO (OIDC/LDAP) + mTLS | Active-active across 2+ nodes |
| Assistant API | Kubernetes Deployment (`nse-mcp-assistant-api`), HPA 2–10 pods | Zero egress NetworkPolicy except internal DB/Redis/Qdrant/vLLM/MCP mirror |
| Benchmark Worker | Kubernetes Deployment (`nse-mcp-assistant-worker`) | Consumes Redis Streams; writes signed eval reports to internal Postgres |
| LLM Serving | Internal vLLM cluster (tensor-parallel GPUs, prefix caching, continuous batching) | Multi-replica behind internal LoadBalancer; standby smaller model for brownouts |
| Market Data | Internal NSE MCP Mirror backed by read-only Postgres replica | Atomic blue/green daily cutover; keeps prior 5 trading days for instant rollback |
| Stateful Tier | HA PostgreSQL (Patroni), Redis Sentinel, Qdrant Cluster | Automated encrypted backups + PITR WAL archiving |
| Observability | Internal Tempo, Prometheus, Loki, Grafana + Alertmanager | Zero external telemetry; alerts routed to internal Pager/Email/Mattermost |

---

## 6. User Request Flow (Air-Gapped)

1. Analyst authenticates via corporate SSO and submits a question through the internal web UI or API.
2. Caddy/Ingress terminates internal TLS and forwards to `nse-mcp-assistant-api`.
3. Rate limiter (Redis), input sanitiser, and local policy classifier run completely offline (zero external calls).
4. Tool allow-list router queries **internal MCP mirror** (`mcp-mirror.internal`) using the exact `mcp` SDK; raw response + `raw_hash` + mirror bundle ID are logged to internal PostgreSQL `provenance`.
5. Deterministic analytics compute verified `Claim[]` (attaching original NSE `raw_hash` preserved across the diode!).
6. Internal vLLM cluster narrates concise prose over the verified claims (strict `temperature=0`, `seed=42`).
7. Numeric provenance verifier and output safety scanner run locally; unmatched figures or advisory language fail closed.
8. Response + provenance envelope + mirror freshness metadata (`as_of`, `bundle_id`, `data_mode="internal_mirror"`) return to the user; audit entry persists in PostgreSQL.

---

## 7. Update Cadence & Rollout Strategy

| Artifact | Cadence | Staging & Validation Gate | Canary Policy |
| --- | --- | --- | --- |
| Market data (`bhavcopy` / `cmmkt`) | Daily EOD (and optional 5–15m live snapshot) | Signature + schema + row-count drift check + replay golden queries | Atomic swap after staging smoke test passes |
| Software images & dependencies | Monthly (or urgent CVE patch < 48h) | Offline `trivy` scan + SBOM diff + unit/adversarial suites + contract test | 10% traffic for 24h -> 50% -> 100% |
| LLM weights & quantisations | Quarterly | Full 60-question benchmark + 30+ adversarial prompt suite + latency SLO test | Shadow traffic (10%) for 3–5 days, then canary promotion |
| Guardrail policies / refusal templates | As needed (ticketed) | Adversarial suite precision/recall regression check | Immediate blue/green rollout with versioned audit tag |

---

## 8. Failure Modes & Rollback

| Failure Mode | Detection | Automatic Response | Rollback Procedure |
| --- | --- | --- | --- |
| Corrupted / tampered transfer bundle | Cosign or SHA-256 verification fails | Quarantine bundle; alert SecOps; do not cut over | Keep previous verified version active |
| Data diode outage / missed daily drop | `bundle_age_hours > threshold` alert | Surface `DATA_STALE` warning / fail closed for "current" queries | Manually ingest approved encrypted courier drop; verify `raw_hash` |
| Model regression after quarterly upgrade | Eval accuracy drop >2% or refusal FPR spike | Block canary promotion in CI/CD gate | Flip Service selector back to previous pinned model Deployment tag (<60s) |
| Bad software release | Error rate >1% or `/readyz` failure | HPA/Deployment readiness halts rollout | `helm rollback nse-mcp-assistant <prev-rev>` + DB expand/contract compatibility |
| vLLM GPU node failure | Endpoint probe fails -> Redis cooldown | Router shifts to replica or smaller fallback model | Drain failed GPU node; autoscale/replace from warm pool |
| Compromised internal API pod | Zero-egress NetworkPolicy drop logs + runtime alert | Pod isolated; no internet exfiltration possible | Terminate pod, rotate Secrets/TLS certs, review immutable Postgres audit log |
