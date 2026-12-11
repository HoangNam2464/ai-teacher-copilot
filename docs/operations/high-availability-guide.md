# AI Teacher Copilot — High Availability (HA) Architecture, Runbook & Demo Guide

## 1. Architecture Overview

The HA stack ([docker-compose.ha.yml](../../infrastructure/docker-compose/docker-compose.ha.yml)) runs completely isolated from `atc-prod` (separate Docker project `atc-ha`, network `atc-ha-network`, volumes `ha_*`, ports `20080`/`20443`/`20404`).

```mermaid
flowchart TD
    Client["Browser / Teacher Client (HTTPS :20443)"] --> LB["Nginx Load Balancer (atc-ha-lb)"]
    LB -->|"Round-Robin + Failover"| Web1["Web Server 1 (atc-ha-web-1)"]
    LB -->|"Round-Robin + Failover"| Web2["Web Server 2 (atc-ha-web-2)"]
    LB -->|"/api/* Round-Robin + Failover"| App1["Spring Boot App 1 (atc-ha-backend-1)"]
    LB -->|"/api/* Round-Robin + Failover"| App2["Spring Boot App 2 (atc-ha-backend-2)"]
    App1 --> AI["FastAPI AI/RAG Service (atc-ha-ai-service)"]
    App2 --> AI
    App1 --> MinIO["Shared MinIO Object Storage (atc-ha-minio)"]
    App2 --> MinIO
    AI --> MinIO
    App1 --> Router["HAProxy Write-Primary Router (atc-ha-pg-router :5432)"]
    App2 --> Router
    AI --> Router
    Probe["Primary Role Probe (atc-ha-pg-probe :8008/:8009)"] -.->|"SELECT pg_is_in_recovery()"| PG1
    Probe -.->|"SELECT pg_is_in_recovery()"| PG2
    Router -.->|"HTTP Health Check"| Probe
    Router -->|"RW Primary Only"| PG1["PostgreSQL 16 + pgvector Primary (atc-ha-pg-primary)"]
    Router -.->|"Failover Only After Promotion"| PG2["PostgreSQL 16 + pgvector Standby (atc-ha-pg-standby)"]
    PG1 -->|"Streaming WAL Replication (ha_standby_slot)"| PG2
```

### Key Consistency & Anti-Split-Brain Guarantees
1. **Stateless Web & Application Tier**: `backend-1` and `backend-2` share the same `JWT_SECRET`, shared `minio`, and shared `pg-router`. Any JWT issued by Node 1 is immediately valid on Node 2.
2. **Single-Writer Database Topology**: `pg-standby` runs in read-only **Hot Standby** mode streaming WAL from `pg-primary`. Independent dual-primary writes are strictly forbidden.
3. **Primary-Only Routing**: `atc-ha-pg-router` (HAProxy) checks `atc-ha-pg-probe` (`SELECT pg_is_in_recovery() = false`) every 2s and uses `on-marked-down shutdown-sessions` to cut stale connections immediately on failover.
4. **Mandatory Fencing Before Promotion**: [promote_standby.ps1](../../scripts/ha/promote_standby.ps1) refuses to promote `pg-standby` while `pg-primary` is still running unless `-ForceFence` is passed to stop `pg-primary` first.

---

## 2. Quick Start Runbook

> **Safety Note:** Never delete `atc-prod` containers or volumes. All HA commands target `-p atc-ha` only.

### Start the HA Stack
```powershell
docker compose --env-file .env -f infrastructure/docker-compose/docker-compose.ha.yml -p atc-ha up -d --build
```

### Verify Cluster Health & Replication
```powershell
docker ps --filter "name=atc-ha-" --format "table {{.Names}}\t{{.Status}}"
docker exec atc-ha-pg-primary psql -U aiteacher -d aiteachercopilot -c "SELECT client_addr, state, sync_state, pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn) AS lag_bytes FROM pg_stat_replication;"
docker exec atc-ha-pg-standby psql -U aiteacher -d aiteachercopilot -c "SELECT pg_is_in_recovery(), pg_last_wal_replay_lsn();"
```

### Endpoints
- **HTTPS App & API (Load Balanced):** `https://localhost:20443`
- **HAProxy PostgreSQL Router Stats:** `http://127.0.0.1:20404/stats`

### Automated Verification Suites
```powershell
# 1. Full 11-MVP Acceptance Suite on HA cluster (real Gemini API, zero mocks)
$env:ATC_QA_HTTPS_BASE = "https://localhost:20443"
$env:ATC_QA_POSTGRES_CONTAINER = "atc-ha-pg-primary"
python scripts/qa/test_qa040_qa041_mvp_acceptance_and_demo.py

# 2. Live Web/App/DB Failover & Replication Verification
python scripts/qa/test_ha_failover.py
```

---

## 3. Thesis Defense Live Demo Script (Kịch bản Demo Bảo vệ Đồ án)

1. **Show Active-Active Architecture (1 min):**
   - Open `https://localhost:20443` in Chrome DevTools (Network tab) and `http://127.0.0.1:20404/stats` side by side.
   - Reload twice and highlight `X-Web-Node: web-1` → `web-2` and `X-LB-Upstream` alternating between `backend-1` and `backend-2`.
   - Show `pg-primary` **UP** (green) and `pg-standby` **DOWN** (standby, not receiving writes) in HAProxy Stats.

2. **Live Outage of Web/App Server 1 (1 min):**
   ```powershell
   docker stop atc-ha-web-1 atc-ha-backend-1
   ```
   - In Chrome, reload the workspace and create a new workspace — zero errors, traffic served seamlessly by `web-2` & `backend-2`.
   - Restart Node 1: `docker start atc-ha-web-1 atc-ha-backend-1`.

3. **Live Outage of Web/App Server 2 (1 min):**
   ```powershell
   docker stop atc-ha-web-2 atc-ha-backend-2
   ```
   - Verify previously created workspace is still visible (shared DB) and create another workspace — served seamlessly by `web-1` & `backend-1`, zero data loss, zero duplicates.
   - Restart Node 2: `docker start atc-ha-web-2 atc-ha-backend-2`.

4. **Live Database Primary Failure & Safe Standby Promotion (2 min):**
   ```powershell
   .\scripts\ha\promote_standby.ps1 -ForceFence
   ```
   - Show HAProxy Stats (`http://127.0.0.1:20404/stats`) automatically flipping `pg-primary` → **DOWN** and `pg-standby` → **UP** in ~3.5 seconds.
   - In Chrome, refresh `/dashboard/workspace` and create a new workspace — all pre-failover workspaces and pgvector document chunks are intact, and live writes succeed immediately on the promoted primary.

---

## 4. Single-Host Docker HA Demo vs. True Multi-Server Production HA

| Dimension | Single-Host Docker HA Demo (`docker-compose.ha.yml`) | True Multi-Server Production HA (2+ Physical/Cloud Hosts) |
|---|---|---|
| **Fault Domain** | Process / container failure only; **single host OS, disk, NIC, and power supply remain a SPOF**. | Independent servers across separate racks / Availability Zones (no shared hardware SPOF). |
| **Load Balancer** | Single Nginx container (`atc-ha-lb`) on `localhost:20443`. | Redundant L4/L7 Load Balancers (Cloud ALB/NLB or active/passive HAProxy + Keepalived VRRP VIP). |
| **Web & App Tier** | `web-1`/`web-2` and `backend-1`/`backend-2` containers on one Docker bridge network. | Deployed across Host A & Host B with independent health checks, auto-scaling, and rolling deployments. |
| **Database Failover** | PostgreSQL 16 streaming replication + HAProxy primary-only router + fenced operator promotion (`promote_standby.ps1`). | **Patroni + etcd/Consul** (3-node Raft quorum across 3 zones) for automated leader election, STONITH fencing, and automatic `pg_rewind` rejoin. |
| **Shared Object Storage** | Single MinIO container (`atc-ha-minio`) with local Docker volume. | Distributed MinIO cluster (4+ nodes erasure coding) or managed multi-AZ S3 / GCS. |
| **TLS & DNS** | Self-signed `local-demo` certificate on `localhost`. | Trusted CA certificate (Let's Encrypt / ACM) on a public domain with automated renewal and whitelisted OAuth origins. |
