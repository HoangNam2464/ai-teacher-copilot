<#
.SYNOPSIS
    Safe, fenced PostgreSQL Standby Promotion Script for AI Teacher Copilot HA stack.
.DESCRIPTION
    Prevents split-brain by verifying `atc-ha-pg-primary` is stopped (fenced) before
    promoting `atc-ha-pg-standby` to Read-Write Primary, then waits for `atc-ha-pg-router`
    to route writes exclusively to the promoted node.
#>
param(
    [switch]$ForceFence,
    [string]$PrimaryContainer = "atc-ha-pg-primary",
    [string]$StandbyContainer = "atc-ha-pg-standby",
    [string]$ProbeContainer = "atc-ha-pg-probe",
    [string]$PgUser = "aiteacher",
    [string]$PgDb = "aiteachercopilot"
)

$ErrorActionPreference = "Stop"

$primaryRunning = docker inspect -f "{{.State.Running}}" $PrimaryContainer 2>$null
if ($primaryRunning -eq "true") {
    if ($ForceFence) {
        Write-Host "[HA-FAILOVER] Fencing primary container '$PrimaryContainer' (docker stop)..."
        docker stop $PrimaryContainer | Out-Null
    } else {
        throw "REFUSING PROMOTION: Primary '$PrimaryContainer' is still running! Stop it first or pass -ForceFence to prevent split-brain."
    }
}

Write-Host "[HA-FAILOVER] Checking standby recovery state before promotion..."
$inRecovery = (docker exec $StandbyContainer psql -U $PgUser -d $PgDb -tAc "SELECT pg_is_in_recovery();").Trim()
if ($inRecovery -ne "t") {
    Write-Host "[HA-FAILOVER] '$StandbyContainer' is already a writable primary (pg_is_in_recovery=$inRecovery)."
} else {
    $replayLsn = (docker exec $StandbyContainer psql -U $PgUser -d $PgDb -tAc "SELECT pg_last_wal_replay_lsn();").Trim()
    Write-Host "[HA-FAILOVER] Promoting '$StandbyContainer' at replay LSN $replayLsn..."
    docker exec $StandbyContainer psql -U $PgUser -d $PgDb -tAc "SELECT pg_promote(true, 60);" | Out-Null
}

Write-Host "[HA-FAILOVER] Waiting for pg-probe & pg-router to observe promoted primary..."
for ($i = 0; $i -lt 20; $i++) {
    $statusJson = docker exec $ProbeContainer python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8009/status').read().decode())"
    Write-Host "[HA-FAILOVER] Probe status: $statusJson"
    if ($statusJson -match '"pg-standby":\s*"PRIMARY"') {
        Write-Host "[HA-FAILOVER] Promotion verified! HAProxy pg-router is now routing writes to pg-standby."
        exit 0
    }
    Start-Sleep -Seconds 1
}

throw "Timed out waiting for pg-standby to report PRIMARY on pg-probe."
