# AI Teacher Copilot — High Availability (HA) Architecture, Runbook & Demo Guide

## 1. Architecture Overview

The HA stack ([docker-compose.ha.yml](../../infrastructure/docker-compose/docker-compose.ha.yml)) runs completely isolated from `atc-prod` (separate Docker project `atc-ha`, network `atc-ha-network`, volumes `ha_*`, localhost-only ports `20080`/`20443`/`20404`).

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
    Probe["Fail-Closed Primary Probe (atc-ha-pg-probe :8008/:8009)"] -.->|"SELECT pg_is_in_recovery()"| PG1
    Probe -.->|"SELECT pg_is_in_recovery()"| PG2
    Router -.->|"HTTP Health Check + Docker DNS"| Probe
    Router -->|"Single Writable Primary Only"| PG1["PostgreSQL 16 + pgvector Primary (atc-ha-pg-primary)"]
    Router -.->|"Failover Only After Fenced Promotion"| PG2["PostgreSQL 16 + pgvector Standby (atc-ha-pg-standby)"]
    PG1 -->|"Async Streaming WAL Replication (ha_standby_slot)"| PG2
```

### Key Consistency & Anti-Split-Brain Guarantees
1. **Stateless Web & Application Tier**: `backend-1` and `backend-2` share the same `JWT_SECRET`, shared `minio`, and shared `pg-router`. Any JWT issued by Node 1 is immediately valid on Node 2.
2. **Fail-Closed Dual-Primary Protection ([pg_primary_probe.py](../../infrastructure/ha/pg-router/pg_primary_probe.py))**: Every probe request inspects **both** PostgreSQL nodes concurrently. HTTP `200 OK` is returned **only** when exactly **one** writable `PRIMARY` exists and the peer is strictly `STANDBY` or `DOWN`. If both nodes report `PRIMARY` (split-brain) or either node is `UNKNOWN`, both `:8008` and `:8009` return `503 Service Unavailable` (`SPLIT_BRAIN_DUAL_PRIMARY`), causing HAProxy to block all writes until fenced.
3. **Dynamic Docker DNS Resolution ([haproxy.cfg](../../infrastructure/ha/pg-router/haproxy.cfg))**: HAProxy uses `resolvers docker_dns` (`127.0.0.11:53`, `hold valid 5s`) and `on-marked-down shutdown-sessions` so restarted containers with reassigned IPs are always reached and stale sessions are immediately cut on failover.
4. **Mandatory Fencing & Real Write Verification ([promote_standby.ps1](../../scripts/ha/promote_standby.ps1))**: Disables restart policy (`--restart=no`) and stops the old primary before promoting the standby, checks exact `pg_promote()` result (`t`), and verifies a real SQL write transaction routed through `pg-router:5432` lands on the promoted node's IP.
5. **Safe Rejoin Without Volume Deletion ([rejoin_standby.ps1](../../scripts/ha/rejoin_standby.ps1))**: Brings a fenced old primary back strictly as a read-only **Hot Standby** using fast `pg_rewind` (with `wal_log_hints=on` and `--data-checksums`). Only reseeds via `pg_basebackup` when `-AllowReseed` is explicitly passed and after taking a mandatory logical `pg_dump` backup first.

---

## 2. Security & Environment Configuration

- **No hardcoded replication password**: `POSTGRES_REPLICATION_PASSWORD` is mandatory via `.env` or shell environment (`${POSTGRES_REPLICATION_PASSWORD:?...}`). See [.env.example](../../.env.example).
- **Loopback-only exposure**: `127.0.0.1:20080`, `127.0.0.1:20443`, and HAProxy Stats `127.0.0.1:20404/stats` bind strictly to localhost (`127.0.0.1`), never `0.0.0.0`.
- **Mailpit in HA Demo ONLY**: `backend-1` and `backend-2` configure `MAIL_HOST=mailpit`, `MAIL_PORT=1025`, `MAIL_SMTP_AUTH=false`, `MAIL_STARTTLS=false` strictly for isolated HA demonstration. **Never** use Mailpit to replace Gmail SMTP in real production.

---

## 3. Data Consistency, WAL Retention, RTO & RPO Analysis

- **Replication Mode**: **Asynchronous streaming replication** (`wal_level=replica`, `hot_standby=on`, `wal_log_hints=on`, `wal_keep_size=256MB`, `max_slot_wal_keep_size=1GB`, physical replication slot `ha_standby_slot`).
- **Why RPO is NOT guaranteed to be 0**: Even though measured replication lag at idle is `0 bytes`, asynchronous replication acknowledges commits on the primary before WAL is flushed on the standby. In an abrupt primary crash (power loss / SIGKILL) under active write load, a small window of recently committed WAL records not yet shipped to the standby can be lost (**RPO > 0**). Achieving strict **RPO = 0** requires synchronous replication (`synchronous_standby_names = '*'`, `synchronous_commit = remote_apply`), which trades write latency and stalls writes if the standby goes offline unless a 3-node quorum is deployed.
- **Measured Metrics (Live `atc-ha` Tests)**:
  - **Web/App Node Outage RTO**: `< 2s` (automatic Nginx `proxy_next_upstream` failover across `web-1`/`web-2` and `backend-1`/`backend-2`; `0` lost or duplicated writes).
  - **Controlled Fenced DB Failover RTO**: `3.54s – 8.10s` (stop/fence primary → `pg_promote(true)` → HAProxy `pg-router` cutover & real SQL write verified).
  - **Controlled Fenced DB Failover RPO**: `0` committed transactions lost in controlled `docker stop` failover tests (`lag_bytes = 0` prior to stop; all pre-failover workspaces & pgvector chunks preserved).

---

## 4. Quick Start & Repeatable Recovery Runbook

> **Safety Note:** Never touch `atc-prod` containers or delete Docker volumes.

### Start the HA Stack
```powershell
# Ensure POSTGRES_REPLICATION_PASSWORD is set in .env (or shell env)
docker compose --env-file .env -f infrastructure/docker-compose/docker-compose.ha.yml -p atc-ha up -d --build
```

### Verify Health & Replication
```powershell
docker ps --filter "name=atc-ha-" --format "table {{.Names}}\t{{.Status}}"
docker exec atc-ha-pg-primary psql -U aiteacher -d aiteachercopilot -c "SELECT state, sync_state, pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn) AS lag_bytes FROM pg_stat_replication;"
```

### Safe Rejoin & Switchback (Reset Demo Topology Without Deleting Volumes)
After failing over from `pg-primary` → `pg-standby`:
```powershell
# 1. Rejoin old primary as Hot Standby of pg-standby (fast pg_rewind)
.\scripts\ha\rejoin_standby.ps1 -TargetContainer atc-ha-pg-primary -CurrentPrimaryContainer atc-ha-pg-standby -CurrentPrimaryHost pg-standby -SlotName ha_rejoin_slot

# 2. (Optional) Switch back to original topology: pg-primary as Primary, pg-standby as Standby
.\scripts\ha\promote_standby.ps1 -ForceFence -PrimaryContainer atc-ha-pg-standby -StandbyContainer atc-ha-pg-primary
.\scripts\ha\rejoin_standby.ps1 -TargetContainer atc-ha-pg-standby -CurrentPrimaryContainer atc-ha-pg-primary -CurrentPrimaryHost pg-primary -SlotName ha_standby_slot
```

---

## 5. Thesis Defense Live Demo Script (Kịch bản Demo Bảo vệ Đồ án)

1. **Active-Active Load Balancing (1 min):** Open `https://localhost:20443` (Chrome DevTools Network tab) and `http://127.0.0.1:20404/stats`. Reload twice to show `X-Web-Node` (`web-1` ↔ `web-2`) and `X-LB-Upstream` (`backend-1` ↔ `backend-2`).
2. **Web/App Node 1 & Node 2 Outage (2 min):**
   - `docker stop atc-ha-web-1 atc-ha-backend-1` → reload & create workspace → served by Node 2 (`200`/`201`). Restart Node 1.
   - `docker stop atc-ha-web-2 atc-ha-backend-2` → verify data intact & create workspace → served by Node 1, zero loss/duplicates. Restart Node 2.
3. **Database Fenced Failover & Fast `pg_rewind` Rejoin (2 min):**
   - Demonstrate negative fencing safety: `.\scripts\ha\promote_standby.ps1` without `-ForceFence` refuses promotion while primary is running.
   - Run `.\scripts\ha\promote_standby.ps1 -ForceFence` → HAProxy Stats flips `pg-standby` UP in ~4–8s; real SQL write verified via `pg-router:5432`.
   - Run `.\scripts\ha\rejoin_standby.ps1` → old primary rejoins cleanly as read-only Hot Standby (`pg_is_in_recovery=t`, `state=streaming`).

---

## 6. Single-Host Docker HA Demo vs. True Multi-Server Production HA

| Dimension | Single-Host Docker HA Demo (`docker-compose.ha.yml`) | True Multi-Server Production HA (2+ Independent Hosts) |
|---|---|---|
| **Fault Domain** | Process/container failure only; **single host OS, disk, NIC, and power remain a SPOF**. | Independent physical/cloud hosts across separate Availability Zones. |
| **Load Balancer** | Single Nginx container (`atc-ha-lb`) on `127.0.0.1:20443`. | Redundant L4/L7 LBs (Cloud ALB/NLB or active/passive HAProxy + Keepalived VRRP). |
| **Database Failover** | Async streaming replication + fail-closed probe + fenced operator promotion (`promote_standby.ps1`) + `pg_rewind` rejoin. | **Patroni + etcd/Consul** (3-node Raft quorum across 3 AZs), automated STONITH fencing, optional synchronous commit for RPO=0. |
| **Shared Storage** | Single MinIO container (`atc-ha-minio`) with local volume. | Distributed MinIO (4+ nodes erasure coding) or multi-AZ S3 / GCS. |
| **Email & TLS** | Isolated Mailpit + `local-demo` self-signed cert. | Production Gmail/Transactional SMTP + trusted CA TLS cert on public domain. |
