#Requires -Version 5.1
# Consolidated Lane 2 unattended acceptance, activation, and runtime verification.
# Requests the PostgreSQL Migrator Password once. Uses DPAPI for the App Password.
# Does not request the App Password or the RSA Signing Key Password.
# Does not retry direct_aapl_test_a. Does not submit an order. LIVE is denied.
# Run in an interactive Windows PowerShell console after the named successor is canonical:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\lane2_final_unattended_acceptance.ps1 `
#     -ExpectedCommit "<integrated sha>" -ExpectedTree "<integrated tree>"

[CmdletBinding()]
param(
    [string]$ExpectedCommit = "",
    [string]$ExpectedTree = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$TaskName = "swing-trading-lane2-paper-runtime"
$Cycle = Join-Path $Root "scripts\lane2_unattended_runtime_cycle.ps1"
$LogDir = Join-Path $env:ProgramData "swing-trading\lane2-paper-runtime"
$Log = Join-Path $LogDir "last-cycle.log"
$StandingDir = Join-Path $env:ProgramData "swing-trading\lane2-paper-standing"
$ActivationPath = Join-Path $StandingDir "unattended-activation.json"
$PacketPath = $MyInvocation.MyCommand.Path
$SidecarPath = $PacketPath + ".sha256"
$script:MigratorSecure = $null
$script:FailedSitting = $false
$script:ChildExit = 0

function Stop-Packet([string]$Reason) {
    Write-Output ("LANE2_FINAL_UNATTENDED_STOP " + $Reason)
    Write-Output ("CHILD_EXIT=" + $script:ChildExit)
    Write-Output "LIVE=DENIED"
    Write-Output "SUBMIT_CALLS=0"
    if ($script:ChildExit -ne 0) { exit $script:ChildExit }
    exit 1
}

function Clear-Secrets {
    Remove-Item Env:SWINGTRADE_TEST_POSTGRES_URL -ErrorAction SilentlyContinue
    Remove-Item Env:SWINGTRADE_LANE2_RUNTIME_APP_ROLE_PASSWORD -ErrorAction SilentlyContinue
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    Remove-Item Env:SWINGTRADE_LANE2_FINAL_WRITER_POSTGRES_GRANT -ErrorAction SilentlyContinue
    Remove-Item Env:SWINGTRADE_LANE2_RELEASE_CONSUME_POSTGRES_GRANT -ErrorAction SilentlyContinue
    Remove-Item Env:SWINGTRADE_LANE2_RUNTIME_APP_ROLE_GRANT -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_TRACK -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_INSTRUCTION_ID -ErrorAction SilentlyContinue
    if ($script:MigratorSecure) {
        $script:MigratorSecure.Dispose()
        $script:MigratorSecure = $null
    }
}

function Set-MigratorUrl {
    if (-not $script:MigratorSecure) { return $false }
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($script:MigratorSecure)
    $plain = $null
    $encoded = $null
    try {
        $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
        $encoded = [Uri]::EscapeDataString($plain)
        $env:SWINGTRADE_TEST_POSTGRES_URL = "postgresql+psycopg://swingtrade_migrator:" + $encoded + "@127.0.0.1:5433/swingtrade_receipt_test"
    } finally {
        $plain = $null
        $encoded = $null
        if ($pointer -ne [IntPtr]::Zero) {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
        }
    }
    return $true
}

function Test-MigratorAuthentication {
    if (-not (Set-MigratorUrl)) { return "MIGRATOR_AUTH_FAILED" }
    $probe = @'
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool
import os
url = os.environ.get("SWINGTRADE_TEST_POSTGRES_URL", "")
engine = create_engine(url, poolclass=NullPool)
try:
    with engine.connect() as connection:
        row = connection.execute(text(
            "SELECT current_user || '|' || current_database() || '|' || inet_server_port()::text || '|' || "
            "(SELECT system_identifier::text FROM pg_control_system())"
        )).scalar_one()
    print("MIGRATOR_AUTH_OK" if row == "swingtrade_migrator|swingtrade_receipt_test|5433|7707684291752896980" else "MIGRATOR_AUTH_MISMATCH")
except Exception:
    print("MIGRATOR_AUTH_FAILED")
finally:
    engine.dispose()
'@
    $probePath = Join-Path $env:TEMP ("lane2-migrator-probe-" + [guid]::NewGuid().ToString("N") + ".py")
    Set-Content -LiteralPath $probePath -Value $probe -Encoding ascii
    try {
        $result = ((& py -3 $probePath) | Out-String).Trim()
    } finally {
        Remove-Item -LiteralPath $probePath -Force -ErrorAction SilentlyContinue
    }
    return $result
}

function Read-MigratorPassword {
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        $secure = Read-Host -AsSecureString -Prompt "PostgreSQL Migrator Password (swingtrade_migrator / 127.0.0.1:5433 / swingtrade_receipt_test)"
        if ($script:MigratorSecure) { $script:MigratorSecure.Dispose() }
        $script:MigratorSecure = $secure
        $result = Test-MigratorAuthentication
        Write-Host $result
        if ($result -eq "MIGRATOR_AUTH_OK") { return $true }
        Write-Host ("MIGRATOR_AUTH_RETRY=" + $attempt)
    }
    return $false
}

function Set-AppPasswordFromDpapi {
    $secretPath = Join-Path $env:TEMP ("lane2-app-secret-" + [guid]::NewGuid().ToString("N") + ".txt")
    $loader = @'
import sys
from swingtrade.alpaca_paper_runtime_custody import read_app_runtime_password
password = read_app_runtime_password()
with open(sys.argv[1], "w", encoding="utf-8", newline="") as handle:
    handle.write(password)
password = ""
print("APP_PASSWORD_LOADED")
'@
    $loaderPath = Join-Path $env:TEMP ("lane2-app-loader-" + [guid]::NewGuid().ToString("N") + ".py")
    Set-Content -LiteralPath $loaderPath -Value $loader -Encoding ascii
    try {
        $loaded = ((& py -3 $loaderPath $secretPath) | Out-String).Trim()
        if ($loaded -ne "APP_PASSWORD_LOADED" -or -not (Test-Path -LiteralPath $secretPath)) {
            return $false
        }
        $env:SWINGTRADE_LANE2_RUNTIME_APP_ROLE_PASSWORD = (Get-Content -LiteralPath $secretPath -Raw).Trim()
    } finally {
        Remove-Item -LiteralPath $loaderPath -Force -ErrorAction SilentlyContinue
        if (Test-Path -LiteralPath $secretPath) {
            Remove-Item -LiteralPath $secretPath -Force
        }
    }
    return ($env:SWINGTRADE_LANE2_RUNTIME_APP_ROLE_PASSWORD -ne "")
}

function Register-RuntimeTask {
    if (-not (Test-Path -LiteralPath $Cycle)) { Stop-Packet "cycle script absent" }
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
    $arg = "-NoProfile -ExecutionPolicy Bypass -Command `"& '$Cycle' *>&1 | Out-File -FilePath '$Log' -Encoding utf8; exit `$LASTEXITCODE`""
    $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arg -WorkingDirectory $Root
    $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At "08:00"
    $once = New-ScheduledTaskTrigger -Once -At "08:00" -RepetitionInterval (New-TimeSpan -Minutes 15) -RepetitionDuration (New-TimeSpan -Hours 9)
    $trigger.Repetition = $once.Repetition
    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    $principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
}

try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
    $env:PYTHONDONTWRITEBYTECODE = "1"
    $env:PYTHONNOUSERSITE = "1"
    $env:PYTHONUTF8 = "1"
    $env:PYTHONIOENCODING = "utf-8"
    $env:PYTHONPATH = Join-Path $Root "src"
    if ($ExpectedCommit -eq "" -or $ExpectedTree -eq "") { Stop-Packet "expected source identity absent" }
    if (-not (Test-Path -LiteralPath $SidecarPath)) { Stop-Packet "hash sidecar absent" }
    $actualHash = (Get-FileHash -LiteralPath $PacketPath -Algorithm SHA256).Hash.ToLower()
    $expectedHash = (Get-Content -LiteralPath $SidecarPath -Raw).Trim().ToLower()
    if ($actualHash -ne $expectedHash) { Stop-Packet "packet hash mismatch" }
    Write-Output ("PACKET_SHA256=" + $actualHash)
    $head = ((& git -C $Root rev-parse HEAD) | Out-String).Trim()
    $tree = ((& git -C $Root rev-parse "HEAD^{tree}") | Out-String).Trim()
    $origin = ((& git -C $Root rev-parse origin/main) | Out-String).Trim()
    $porcelain = @(& git -C $Root status --porcelain)
    if ($head -ne $ExpectedCommit -or $tree -ne $ExpectedTree -or $origin -ne $ExpectedCommit -or $porcelain.Count -gt 0) {
        Stop-Packet "runtime checkout is not the integrated successor"
    }
    Write-Output ("SOURCE_COMMIT=" + $head)
    Write-Output ("SOURCE_TREE=" + $tree)
    if (-not [Environment]::UserInteractive) { Stop-Packet "Migrator Password prompt unavailable" }
    $migratorReady = Read-MigratorPassword
    if (-not $migratorReady) { Stop-Packet "Migrator Password authentication failed" }

    $env:SWINGTRADE_LANE2_FINAL_WRITER_POSTGRES_GRANT = "1"
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "scripts\lane2_final_writer_postgres_acceptance.ps1") -ExpectedCommit $ExpectedCommit -ExpectedTree $ExpectedTree -AuthorizationName "OPERATOR_LANE2_FINAL_PAPER_WRITER_CONSUMER_TEST_ONLY_AUTHORIZED"
    $script:ChildExit = $LASTEXITCODE
    if ($script:ChildExit -ne 0) { $script:FailedSitting = $true; Stop-Packet "final writer acceptance failed" }
    Remove-Item Env:SWINGTRADE_LANE2_FINAL_WRITER_POSTGRES_GRANT -ErrorAction SilentlyContinue

    if (-not (Set-MigratorUrl)) { Stop-Packet "Migrator Password unavailable for release consumption" }
    $env:SWINGTRADE_LANE2_RELEASE_CONSUME_POSTGRES_GRANT = "1"
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "scripts\lane2_release_consume_postgres_acceptance.ps1") -ExpectedCommit $ExpectedCommit -ExpectedTree $ExpectedTree -AuthorizationName "OPERATOR_LANE2_RELEASE_CONSUME_POSTGRES_TEST_ONLY_AUTHORIZED"
    $script:ChildExit = $LASTEXITCODE
    if ($script:ChildExit -ne 0) { $script:FailedSitting = $true; Stop-Packet "release consumption acceptance failed" }
    Remove-Item Env:SWINGTRADE_LANE2_RELEASE_CONSUME_POSTGRES_GRANT -ErrorAction SilentlyContinue
    Remove-Item Env:SWINGTRADE_TEST_POSTGRES_URL -ErrorAction SilentlyContinue

    if (-not (Set-AppPasswordFromDpapi)) { Stop-Packet "DPAPI App Password unavailable" }
    $env:SWINGTRADE_LANE2_RUNTIME_APP_ROLE_GRANT = "1"
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "scripts\lane2_runtime_app_role_acceptance.ps1") -ExpectedCommit $ExpectedCommit -ExpectedTree $ExpectedTree -AuthorizationName "OPERATOR_LANE2_RUNTIME_APP_ROLE_TEST_ONLY_AUTHORIZED"
    $script:ChildExit = $LASTEXITCODE
    if ($script:ChildExit -ne 0) { $script:FailedSitting = $true; Stop-Packet "runtime application-role acceptance failed" }
    Remove-Item Env:SWINGTRADE_LANE2_RUNTIME_APP_ROLE_PASSWORD -ErrorAction SilentlyContinue
    Remove-Item Env:SWINGTRADE_LANE2_RUNTIME_APP_ROLE_GRANT -ErrorAction SilentlyContinue

    $evidence = & py -3 -c "from swingtrade.alpaca_paper_evidence import classify_final_writer_evidence, classify_release_consume_evidence, classify_runtime_evidence; from swingtrade.alpaca_paper_acceptance_cli import promote_trusted_acceptance; print(classify_final_writer_evidence()); print(classify_release_consume_evidence()); print(classify_runtime_evidence()); print(promote_trusted_acceptance())"
    $evidenceExit = $LASTEXITCODE
    $evidenceLines = @($evidence | ForEach-Object { "$_".Trim() } | Where-Object { $_ -ne "" })
    $evidenceLines | ForEach-Object { Write-Output $_ }
    if ($evidenceExit -ne 0 -or $evidenceLines.Count -lt 4 -or $evidenceLines[0] -ne "EVIDENCE_BOUND" -or $evidenceLines[1] -ne "EVIDENCE_BOUND" -or $evidenceLines[2] -ne "EVIDENCE_BOUND" -or $evidenceLines[3] -ne "TRUSTED_EVIDENCE_PROMOTION_READY") {
        $script:ChildExit = $evidenceExit
        Stop-Packet "trusted evidence is not bound"
    }
    New-Item -ItemType Directory -Force -Path $StandingDir | Out-Null
    $activation = @{
        activated = $true
        campaign_id = "paper-campaign-1"
        decision = "OPERATOR_LANE2_STANDING_PAPER_RUNTIME_AUTHORIZED"
        live = "DENIED"
    } | ConvertTo-Json
    Set-Content -LiteralPath $ActivationPath -Value $activation -Encoding utf8
    $activationState = ((& py -3 -c "from swingtrade.alpaca_paper_production_runtime import production_activation_effective; print('ACTIVATION=' + str(production_activation_effective()))") | Out-String).Trim()
    Write-Output $activationState
    if ($activationState -ne "ACTIVATION=True") { Stop-Packet "activation record is not effective" }

    Register-RuntimeTask
    $task = Get-ScheduledTask -TaskName $TaskName
    $info = Get-ScheduledTaskInfo -TaskName $TaskName
    Write-Output ("SCHEDULED_TASK=" + $TaskName)
    Write-Output ("SCHEDULED_TASK_STATE=" + $task.State)
    Write-Output ("SCHEDULED_TASK_USER=" + $task.Principal.UserId)
    Write-Output ("NEXT_RUN=" + $info.NextRunTime.ToString("yyyy-MM-dd HH:mm:ss"))
    if (Test-Path -LiteralPath $Log) {
        $stamp = Get-Date -Format "yyyyMMddTHHmmss"
        Copy-Item -LiteralPath $Log -Destination (Join-Path $LogDir ("last-cycle.predecessor-" + $stamp + ".log")) -Force
    }
    Start-ScheduledTask -TaskName $TaskName
    $deadline = (Get-Date).AddSeconds(50)
    do {
        Start-Sleep -Seconds 2
        $state = (Get-ScheduledTask -TaskName $TaskName).State
    } while ($state -eq "Running" -and (Get-Date) -lt $deadline)
    $info = Get-ScheduledTaskInfo -TaskName $TaskName
    Write-Output ("TASK_EXECUTED_STATE=" + $state)
    Write-Output ("LAST_RESULT=" + $info.LastTaskResult)
    $script:ChildExit = [int]$info.LastTaskResult
    if (-not (Test-Path -LiteralPath $Log)) { Stop-Packet "scheduled cycle produced no log" }
    Get-Content -LiteralPath $Log | ForEach-Object { Write-Output $_ }
    $logText = (Get-Content -LiteralPath $Log -Raw)
    if ($logText -notmatch "UNATTENDED_SUBMIT_CALLS=0" -or $logText -notmatch "LIVE=DENIED") {
        Stop-Packet "scheduled cycle did not fail closed"
    }
    if ($logText -match "direct_aapl_test_a") { Stop-Packet "historical Test A appeared in the cycle log" }
    if ($logText -match "RUNTIME_WINDOW_CLOSED") {
        Write-Output "AFTER_HOURS_GUARD_VERIFIED"
        Write-Output "IN_WINDOW_CYCLE_VERIFIED=NO"
    } elseif ($logText -match "UNATTENDED_STATUS=ACTIVATED" -and $info.LastTaskResult -eq 0) {
        Write-Output "IN_WINDOW_CYCLE_VERIFIED=YES"
    } else {
        Stop-Packet "scheduled cycle result was not an authorized after-hours denial or activation"
    }
    Write-Output "BROKER_SUBMISSION=NO"
    Write-Output "LANE2_FINAL_UNATTENDED_ACCEPTANCE_COMPLETE"
    exit 0
} finally {
    Clear-Secrets
}
