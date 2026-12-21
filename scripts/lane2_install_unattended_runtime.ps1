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
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument ("-NoProfile -ExecutionPolicy Bypass -File `"$Cycle`"") -WorkingDirectory $Root
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).Date.AddHours(8) -RepetitionInterval (New-TimeSpan -Minutes 15) -RepetitionDuration (New-TimeSpan -Hours 10)
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Force | Out-Null
$installed = Get-ScheduledTask -TaskName $TaskName
Write-Output "SCHEDULED_TASK=$TaskName"
Write-Output ("SCHEDULED_TASK_STATE=" + $installed.State)
Write-Output ("SCHEDULED_TASK_USER=" + $installed.Principal.UserId)
Write-Output "LIVE=DENIED"
Write-Output "SUBMIT_CALLS=0"
exit 0
