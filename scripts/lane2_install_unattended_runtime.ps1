#Requires -Version 5.1
# Install the Lane 2 unattended PAPER scheduled task as the current enrolled user.
# Does not submit an order. LIVE is denied.

[CmdletBinding()]
param(
    [string]$ExpectedCommit = "",
    [string]$ExpectedTree = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$TaskName = "swing-trading-lane2-paper-runtime"
$Cycle = Join-Path $Root "scripts\lane2_unattended_runtime_cycle.ps1"

$head = ((& git -C $Root rev-parse HEAD) | Out-String).Trim()
$tree = ((& git -C $Root rev-parse "HEAD^{tree}") | Out-String).Trim()
if ($ExpectedCommit -eq "" -or $ExpectedTree -eq "" -or $head -ne $ExpectedCommit -or $tree -ne $ExpectedTree) {
    Write-Output "LANE2_UNATTENDED_INSTALL_FAIL checkout is not the approved commit"
    exit 1
}
if (-not (Test-Path -LiteralPath $Cycle)) {
    Write-Output "LANE2_UNATTENDED_INSTALL_FAIL cycle script absent"
    exit 1
}
$logDir = Join-Path $env:ProgramData "swing-trading\lane2-paper-runtime"
$log = Join-Path $logDir "last-cycle.log"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$arg = "-NoProfile -ExecutionPolicy Bypass -Command `"& '$Cycle' *>&1 | Out-File -FilePath '$log' -Encoding utf8; exit `$LASTEXITCODE`""
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arg -WorkingDirectory $Root
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At "08:00"
$once = New-ScheduledTaskTrigger -Once -At "08:00" -RepetitionInterval (New-TimeSpan -Minutes 15) -RepetitionDuration (New-TimeSpan -Hours 9)
$trigger.Repetition = $once.Repetition
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
$installed = Get-ScheduledTask -TaskName $TaskName
Write-Output "SCHEDULED_TASK=$TaskName"
Write-Output ("SCHEDULED_TASK_STATE=" + $installed.State)
Write-Output ("SCHEDULED_TASK_USER=" + $installed.Principal.UserId)
Write-Output "LIVE=DENIED"
Write-Output "SUBMIT_CALLS=0"
exit 0
