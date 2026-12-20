# One-time Operator setup for dedicated-service start/stop during the test campaign.
# This script does not start PostgreSQL, connect, migrate, grant, or revoke.
# Protected service postgresql-x64-16 is never modified.
param(
    [switch]$Apply
)

$ErrorActionPreference = "Stop"
$Dedicated = "postgresql-swingtrade-16"
$Protected = "postgresql-x64-16"

function Show-Service([string]$Name) {
    $svc = Get-Service -Name $Name
    $cim = Get-CimInstance Win32_Service -Filter "Name='$Name'"
    Write-Host ("{0} status={1} start={2}" -f $Name, $svc.Status, $cim.StartMode)
}

Write-Host "READ_ONLY dedicated and protected service observation"
Show-Service $Dedicated
Show-Service $Protected

$protected = Get-Service -Name $Protected
$protectedCim = Get-CimInstance Win32_Service -Filter "Name='$Protected'"
if ($protected.Status -ne "Running" -or $protectedCim.StartMode -ne "Auto") {
    Write-Host "PROTECTED_SERVICE_MODIFIED"
    exit 2
}

$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
$sid = $identity.User.Value
Write-Host ("windows_identity={0}" -f $identity.Name)
Write-Host ("windows_sid={0}" -f $sid)
Write-Host "This setup grants start/stop/query on postgresql-swingtrade-16 only."
Write-Host "It does not grant service-configuration authority to pytest."

if (-not $Apply) {
    Write-Host "READ_ONLY complete. Re-run elevated with -Apply to grant dedicated start/stop."
    exit 0
}

$principal = New-Object System.Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "ELEVATION_REQUIRED"
    exit 2
}

$sd = sc.exe sdshow $Dedicated
if ($LASTEXITCODE -ne 0) {
    Write-Host "SERVICE_QUERY_FAILED"
    exit 2
}
Write-Host "PRIVILEGED dedicated-service ACL update"
# RP=start, WP=stop, LC=query status. Dedicated service only.
$ace = "(A;;RPWPLC;;;$sid)"
$current = ($sd | Where-Object { $_ -match "^D:" }) -join ""
if ($current -notmatch [regex]::Escape($sid)) {
    $updated = $current + $ace
    sc.exe sdset $Dedicated $updated | Out-Host
    if ($LASTEXITCODE -ne 0) {
        Write-Host "SERVICE_ACL_UPDATE_FAILED"
        exit 2
    }
}
Write-Host "TEST_SERVICE_SETUP_APPLIED"
exit 0
