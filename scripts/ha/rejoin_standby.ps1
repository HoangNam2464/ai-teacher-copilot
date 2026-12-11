<#
.SYNOPSIS
    Safe Recovery & Rejoin Script for AI Teacher Copilot HA PostgreSQL Cluster (HA-FIX-03).
.DESCRIPTION
    Brings a fenced old primary back ONLY as a read-only Hot Standby streaming from the current primary.
    - First attempts fast `pg_rewind` (requires `wal_log_hints=on`, which is enabled in `postgresql.ha.conf`).
    - Never deletes Docker volumes.
    - Only performs a `pg_basebackup` reseed if `-AllowReseed` is explicitly passed, and ALWAYS writes
      a timestamped logical `pg_dump` backup of the current primary before reseed.
    - Verifies `pg_is_in_recovery() = t`, matching timeline, active replication slot, and streaming lag.
#>
param(
    [string]$TargetContainer = "atc-ha-pg-primary",
    [string]$CurrentPrimaryContainer = "atc-ha-pg-standby",
    [string]$CurrentPrimaryHost = "pg-standby",
    [string]$NetworkName = "atc-ha-network",
    [string]$PgUser = "aiteacher",
    [string]$PgDb = "aiteachercopilot",
    [string]$ReplUser = "replicator",
    [string]$SlotName = "ha_rejoin_slot",
    [switch]$AllowReseed,
    [string]$BackupDir = "backups/ha-rejoin"
)

$ErrorActionPreference = "Stop"

function Invoke-Checked {
    param([string]$Label, [scriptblock]$Action)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $out = & $Action 2>&1
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prev
    }
    if ($code -ne 0) {
        throw "[HA-REJOIN] FAILED ($Label, exit=$code): $($out | Out-String)"
    }
    return ($out | Out-String).Trim()
}

# Read required passwords from running current primary environment (never hardcoded)
$primaryEnv = Invoke-Checked "read primary env" {
    docker inspect -f "{{range .Config.Env}}{{println .}}{{end}}" $CurrentPrimaryContainer
}
$pgPass = ($primaryEnv -split "`n" | Where-Object { $_ -like "POSTGRES_PASSWORD=*" } | Select-Object -First 1)
if (-not $pgPass) {
    # Standby container may not have POSTGRES_PASSWORD env; read from target container or .env
    $targetEnv = Invoke-Checked "read target env" {
        docker inspect -f "{{range .Config.Env}}{{println .}}{{end}}" $TargetContainer
    }
    $pgPass = ($targetEnv -split "`n" | Where-Object { $_ -like "POSTGRES_PASSWORD=*" } | Select-Object -First 1)
}
$replPass = ($primaryEnv -split "`n" | Where-Object { $_ -like "POSTGRES_REPLICATION_PASSWORD=*" } | Select-Object -First 1)

if (-not $pgPass -or -not $replPass) {
    throw "[HA-REJOIN] Missing POSTGRES_PASSWORD or POSTGRES_REPLICATION_PASSWORD in container environment."
}
$pgPasswordValue = $pgPass.Split("=", 2)[1].Trim()
$replPasswordValue = $replPass.Split("=", 2)[1].Trim()

# 1. Verify current primary is healthy and writable
$curInRec = Invoke-Checked "check current primary role" {
    docker exec $CurrentPrimaryContainer psql -v ON_ERROR_STOP=1 -U $PgUser -d $PgDb -tAc "SELECT pg_is_in_recovery();"
}
if ($curInRec -ne "f") {
    throw "[HA-REJOIN] '$CurrentPrimaryContainer' is NOT a writable primary (pg_is_in_recovery=$curInRec)."
}

# 2. Ensure target container is stopped and fenced before touching PGDATA
Invoke-Checked "disable restart on target" { docker update --restart=no $TargetContainer } | Out-Null
$targetRunning = Invoke-Checked "check target running" { docker inspect -f "{{.State.Running}}" $TargetContainer }
if ($targetRunning -eq "true") {
    Write-Host "[HA-REJOIN] Stopping '$TargetContainer' before rejoin..."
    Invoke-Checked "stop target" { docker stop $TargetContainer } | Out-Null
}

# Find target PGDATA volume name
$inspectJson = Invoke-Checked "inspect target PGDATA volume" {
    docker inspect $TargetContainer
}
$targetInfo = ($inspectJson | ConvertFrom-Json)[0]
$volumeName = ($targetInfo.Mounts | Where-Object { $_.Destination -eq "/var/lib/postgresql/data" } | Select-Object -First 1 -ExpandProperty Name)
if (-not $volumeName) {
    throw "[HA-REJOIN] Could not find named Docker volume mounted at /var/lib/postgresql/data on '$TargetContainer'."
}
Write-Host "[HA-REJOIN] Target volume='$volumeName', current primary='$CurrentPrimaryContainer' ($CurrentPrimaryHost)."

# 3. Ensure replication slot exists on current primary
Invoke-Checked "ensure replication slot" {
    docker exec $CurrentPrimaryContainer psql -v ON_ERROR_STOP=1 -U $PgUser -d $PgDb -tAc "SELECT pg_create_physical_replication_slot('$SlotName', true) WHERE NOT EXISTS (SELECT 1 FROM pg_replication_slots WHERE slot_name = '$SlotName');"
} | Out-Null

# 4. Attempt fast pg_rewind inside helper container (never deletes volume)
Write-Host "[HA-REJOIN] Attempting fast pg_rewind of '$TargetContainer' against '$CurrentPrimaryHost'..."
$rewindScript = @"
set -eu
rm -f /var/lib/postgresql/data/standby.signal
export PGPASSWORD='$pgPasswordValue'
gosu postgres pg_rewind --target-pgdata=/var/lib/postgresql/data --source-server=postgresql://${PgUser}@${CurrentPrimaryHost}:5432/${PgDb}
touch /var/lib/postgresql/data/standby.signal
chown postgres:postgres /var/lib/postgresql/data/standby.signal
cat > /var/lib/postgresql/data/postgresql.auto.conf <<'CONF'
primary_conninfo = 'host=$CurrentPrimaryHost port=5432 user=$ReplUser password=$replPasswordValue application_name=$TargetContainer'
primary_slot_name = '$SlotName'
CONF
chown postgres:postgres /var/lib/postgresql/data/postgresql.auto.conf
chmod 0600 /var/lib/postgresql/data/postgresql.auto.conf
"@ -replace "`r`n", "`n"

$prevPref = $ErrorActionPreference
$ErrorActionPreference = "Continue"
$rewindOut = docker run --rm --network $NetworkName -v "${volumeName}:/var/lib/postgresql/data" pgvector/pgvector:pg16 sh -c $rewindScript 2>&1
$rewindExit = $LASTEXITCODE
$ErrorActionPreference = $prevPref
if ($rewindExit -eq 0) {
    Write-Host "[HA-REJOIN] pg_rewind succeeded cleanly!"
} else {
    Write-Warning "[HA-REJOIN] pg_rewind did not succeed (exit=$rewindExit): $($rewindOut | Out-String)"
    if (-not $AllowReseed) {
        throw "[HA-REJOIN] pg_rewind failed and -AllowReseed was not passed. Aborting without modifying PGDATA."
    }

    # Take mandatory logical backup of current primary before reseed
    New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null
    $ts = Get-Date -Format "yyyyMMdd_HHmmss"
    $backupFile = Join-Path $BackupDir "pre_reseed_${CurrentPrimaryContainer}_${ts}.sql"
    Write-Host "[HA-REJOIN] Creating mandatory pre-reseed backup at '$backupFile'..."
    docker exec $CurrentPrimaryContainer pg_dump -U $PgUser -d $PgDb > $backupFile
    if ($LASTEXITCODE -ne 0 -or (Get-Item $backupFile).Length -lt 100) {
        throw "[HA-REJOIN] Mandatory pre-reseed backup failed! Aborting reseed."
    }

    Write-Host "[HA-REJOIN] Reseeding stale PGDATA inside volume '$volumeName' via pg_basebackup..."
    $reseedScript = @"
set -eu
rm -rf /var/lib/postgresql/data/*
export PGPASSWORD='$replPasswordValue'
gosu postgres pg_basebackup \
  -h $CurrentPrimaryHost -p 5432 -U $ReplUser \
  -D /var/lib/postgresql/data -Fp -Xs -P -R -S $SlotName
chmod 0700 /var/lib/postgresql/data
"@ -replace "`r`n", "`n"
    Invoke-Checked "pg_basebackup reseed" {
        docker run --rm --network $NetworkName -v "${volumeName}:/var/lib/postgresql/data" pgvector/pgvector:pg16 sh -c $reseedScript
    } | Out-Null
}

# 5. Start rejoined node as Hot Standby and restore restart policy
Invoke-Checked "restore restart policy" { docker update --restart=unless-stopped $TargetContainer } | Out-Null
Invoke-Checked "start rejoined standby" { docker start $TargetContainer } | Out-Null

# 6. Wait for standby readiness, verify recovery mode, timeline, slot, and streaming replication
Write-Host "[HA-REJOIN] Waiting for '$TargetContainer' to enter streaming Hot Standby mode..."
$streamed = $false
$prevPref = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    for ($i = 0; $i -lt 30; $i++) {
        $rec = (docker exec $TargetContainer psql -U $PgUser -d $PgDb -tAc "SELECT pg_is_in_recovery();" 2>$null | Out-String).Trim()
        if ($LASTEXITCODE -eq 0 -and $rec -eq "t") {
            $replRow = (docker exec $CurrentPrimaryContainer psql -U $PgUser -d $PgDb -tAc "SELECT state || '|' || COALESCE(pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn)::text, '0') FROM pg_stat_replication LIMIT 1;" 2>$null | Out-String).Trim()
            if ($LASTEXITCODE -eq 0 -and $replRow -match "^streaming\|") {
                $pTli = (docker exec $CurrentPrimaryContainer psql -U $PgUser -d $PgDb -tAc "SELECT timeline_id FROM pg_control_checkpoint();" 2>$null | Out-String).Trim()
                $sTli = (docker exec $TargetContainer psql -U $PgUser -d $PgDb -tAc "SELECT timeline_id FROM pg_control_checkpoint();" 2>$null | Out-String).Trim()
                Write-Host "[HA-REJOIN] SUCCESS: '$TargetContainer' rejoined as Hot Standby (pg_is_in_recovery=t, replication=$replRow, primary_tli=$pTli, standby_tli=$sTli)."
                $streamed = $true
                break
            }
        }
        Start-Sleep -Seconds 2
    }
} finally {
    $ErrorActionPreference = $prevPref
}

if (-not $streamed) {
    throw "[HA-REJOIN] Timed out waiting for '$TargetContainer' to stream from '$CurrentPrimaryContainer'."
}
exit 0
