<#
.SYNOPSIS
    Hardened, fenced PostgreSQL Standby Promotion Script for AI Teacher Copilot HA stack (HA-FIX-02).
.DESCRIPTION
    1. Enforces strict exit-code checking on every Docker and PostgreSQL command.
    2. Prevents split-brain by disabling restart policy (`--restart=no`) and verifying the old primary
       is genuinely stopped before promoting the standby.
    3. Refuses promotion if fencing fails or primary state cannot be determined.
    4. Checks exact `pg_promote()` result (`t`).
    5. Verifies real SQL write routing through HAProxy (`pg-router:5432`) to the promoted node's IP,
       not merely the HTTP role probe.
#>
param(
    [switch]$ForceFence,
    [string]$PrimaryContainer = "atc-ha-pg-primary",
    [string]$StandbyContainer = "atc-ha-pg-standby",
    [string]$ProbeContainer = "atc-ha-pg-probe",
    [string]$RouterHost = "pg-router",
    [string]$PgUser = "aiteacher",
    [string]$PgDb = "aiteachercopilot"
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
        throw "[HA-FAILOVER] FAILED ($Label, exit=$code): $($out | Out-String)"
    }
    return ($out | Out-String).Trim()
}

# 1. Inspect old primary state (fail-closed if unknown)
$inspectOut = Invoke-Checked "inspect old primary" {
    docker inspect -f "{{.State.Running}}|{{.HostConfig.RestartPolicy.Name}}" $PrimaryContainer
}
$parts = $inspectOut.Split("|")
if ($parts.Length -ne 2) {
    throw "[HA-FAILOVER] REFUSING PROMOTION: Could not determine state of '$PrimaryContainer' (got '$inspectOut')."
}
$primaryRunning = $parts[0].Trim()
$restartPolicy = $parts[1].Trim()

if ($primaryRunning -eq "true" -or $restartPolicy -ne "no") {
    if ($ForceFence) {
        Write-Host "[HA-FAILOVER] Fencing '$PrimaryContainer': disabling restart policy (--restart=no)..."
        Invoke-Checked "disable restart policy" { docker update --restart=no $PrimaryContainer } | Out-Null
        if ($primaryRunning -eq "true") {
            Write-Host "[HA-FAILOVER] Fencing '$PrimaryContainer': stopping container..."
            Invoke-Checked "stop old primary" { docker stop $PrimaryContainer } | Out-Null
        }
    } else {
        throw "[HA-FAILOVER] REFUSING PROMOTION: '$PrimaryContainer' is not safely fenced (running=$primaryRunning, restartPolicy=$restartPolicy). Stop it with --restart=no or pass -ForceFence."
    }
}

# Re-verify fencing post-condition (must be stopped AND restartPolicy=no)
$postFence = Invoke-Checked "verify fencing" {
    docker inspect -f "{{.State.Running}}|{{.HostConfig.RestartPolicy.Name}}" $PrimaryContainer
}
if ($postFence -ne "false|no") {
    throw "[HA-FAILOVER] REFUSING PROMOTION: Fencing verification failed for '$PrimaryContainer' (state='$postFence', expected 'false|no')."
}
Write-Host "[HA-FAILOVER] Verified old primary '$PrimaryContainer' is fenced (running=false, restartPolicy=no)."

# 2. Verify standby is running and promote it
$standbyRunning = Invoke-Checked "inspect standby" {
    docker inspect -f "{{.State.Running}}" $StandbyContainer
}
if ($standbyRunning -ne "true") {
    throw "[HA-FAILOVER] REFUSING PROMOTION: Standby '$StandbyContainer' is not running."
}
$standbyIp = Invoke-Checked "get standby IP" {
    docker inspect -f "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}" $StandbyContainer
}

$inRecovery = Invoke-Checked "check standby recovery" {
    docker exec $StandbyContainer psql -v ON_ERROR_STOP=1 -U $PgUser -d $PgDb -tAc "SELECT pg_is_in_recovery();"
}
if ($inRecovery -eq "t") {
    $replayLsn = Invoke-Checked "read standby replay LSN" {
        docker exec $StandbyContainer psql -v ON_ERROR_STOP=1 -U $PgUser -d $PgDb -tAc "SELECT pg_last_wal_replay_lsn();"
    }
    Write-Host "[HA-FAILOVER] Promoting '$StandbyContainer' (IP=$standbyIp) at replay LSN $replayLsn..."
    $promoteResult = Invoke-Checked "pg_promote" {
        docker exec $StandbyContainer psql -v ON_ERROR_STOP=1 -U $PgUser -d $PgDb -tAc "SELECT pg_promote(true, 60);"
    }
    if ($promoteResult -ne "t") {
        throw "[HA-FAILOVER] pg_promote() returned unexpected value '$promoteResult' (expected 't')."
    }
} elseif ($inRecovery -eq "f") {
    Write-Host "[HA-FAILOVER] '$StandbyContainer' is already writable primary (pg_is_in_recovery=f)."
} else {
    throw "[HA-FAILOVER] Unexpected pg_is_in_recovery() value '$inRecovery' on '$StandbyContainer'."
}

$postRecovery = Invoke-Checked "verify standby promoted" {
    docker exec $StandbyContainer psql -v ON_ERROR_STOP=1 -U $PgUser -d $PgDb -tAc "SELECT pg_is_in_recovery();"
}
if ($postRecovery -ne "f") {
    throw "[HA-FAILOVER] Promotion did not complete: pg_is_in_recovery() is still '$postRecovery'."
}

# 3. Verify REAL write routing through HAProxy pg-router:5432 to the promoted standby IP
Write-Host "[HA-FAILOVER] Verifying real SQL write routing through HAProxy '${RouterHost}:5432' -> '$standbyIp'..."
$pyVerify = @"
import asyncio, os, asyncpg
async def check():
    conn = await asyncio.wait_for(
        asyncpg.connect(
            host='$RouterHost', port=5432,
            user=os.environ.get('POSTGRES_USER', '$PgUser'),
            password=os.environ.get('POSTGRES_PASSWORD', ''),
            database=os.environ.get('POSTGRES_DB', '$PgDb'),
        ),
        timeout=3.0,
    )
    try:
        in_rec, srv_ip, ro = await conn.fetchrow(
            "SELECT pg_is_in_recovery(), host(inet_server_addr()), current_setting('transaction_read_only')"
        )
        await conn.execute("CREATE TEMP TABLE _ha_write_verify(id int); INSERT INTO _ha_write_verify VALUES (1);")
        cnt = await conn.fetchval("SELECT count(*) FROM _ha_write_verify;")
        print(f"OK|{in_rec}|{srv_ip}|{ro}|{cnt}")
    finally:
        await conn.close()
asyncio.run(check())
"@ -replace "`r`n", "`n"

$verified = $false
$prevPref = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    for ($i = 0; $i -lt 20; $i++) {
        $res = $pyVerify | docker exec -i $ProbeContainer python - 2>&1
        if ($LASTEXITCODE -eq 0) {
            $line = ($res | Out-String).Trim()
            if ($line -eq "OK|False|$standbyIp|off|1") {
                Write-Host "[HA-FAILOVER] SUCCESS: HAProxy '${RouterHost}:5432' routed real SQL write to '$StandbyContainer' ($standbyIp)!"
                $verified = $true
                break
            }
            Write-Host "[HA-FAILOVER] Waiting for router target match (got '$line', expected IP '$standbyIp')..."
        }
        Start-Sleep -Seconds 1
    }
} finally {
    $ErrorActionPreference = $prevPref
}

if (-not $verified) {
    throw "[HA-FAILOVER] Timed out verifying real SQL write routing through '${RouterHost}:5432' to '$StandbyContainer' ($standbyIp)."
}
exit 0
