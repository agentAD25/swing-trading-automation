# Windows PowerShell 5.1 attended Lane 4 runner. Do not store passwords.
$ErrorActionPreference = "Stop"
$Root = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\.."))
$MigrationsInit = Join-Path $Root "migrations_dev\__init__.py"
$PackageInit = Join-Path $Root "src\swingtrade\__init__.py"
$Python = "C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe"
$Runner = Join-Path $PSScriptRoot "attended_dev_bootstrap_windows.py"

function Show-Target {
    Write-Host "Lane 4 attended development bootstrap"
    Write-Host "Host 127.0.0.1"
    Write-Host "Port 5433"
    Write-Host "Database swingtrade_receipt_dev"
    Write-Host "System identifier 7707684291752896980"
    Write-Host "Administrative actor swingtrade_cluster_admin"
    Write-Host "Migration role swingtrade_migrator"
    Write-Host "Application role swingtrade_app"
    Write-Host "Revision ceiling 0004_instruction_receipts"
    Write-Host "Reduced assurance: shared Windows identity; no cryptographic human proof"
}

if (-not (Test-Path -LiteralPath $MigrationsInit) -or -not (Test-Path -LiteralPath $PackageInit)) {
    Write-Host "SOURCE_ROOT_REJECTED"
    exit 2
}
if (-not (Test-Path -LiteralPath $Runner)) {
    Write-Host "SOURCE_ROOT_REJECTED"
    exit 2
}

Show-Target
if ($args.Count -lt 1) {
    Write-Host "Commands: sit certify atomic-writer execute reconcile preflight run-suite update-source status"
    Write-Host "Launching execute is the attended authorization for the bounded sitting."
    exit 2
}

$PreviousLocation = Get-Location
$HadPythonPath = Test-Path Env:PYTHONPATH
$PreviousPythonPath = $env:PYTHONPATH
$Src = Join-Path $Root "src"
$Prefix = "$Root;$Src"
$ExitCode = 1
try {
    Set-Location -LiteralPath $Root
    if ($HadPythonPath -and $PreviousPythonPath) {
        $env:PYTHONPATH = "$Prefix;$PreviousPythonPath"
    }
    else {
        $env:PYTHONPATH = $Prefix
    }
    & $Python $Runner @args
    if ($null -ne $LASTEXITCODE) {
        $ExitCode = $LASTEXITCODE
    }
    if ($ExitCode -ne 0) {
        if ($args[0] -eq "sit") {
            Write-Host "SIT_FAILED"
        }
        elseif ($args[0] -eq "certify") {
            Write-Host "CERTIFICATION_FAILED"
        }
        elseif ($args[0] -eq "atomic-writer") {
            Write-Host "ATOMIC_WRITER_FAILED"
        }
        else {
            Write-Host "PROCESS_FAILED"
        }
        Write-Host ("NATIVE_EXIT_CODE=" + $ExitCode)
    }
}
finally {
    if ($HadPythonPath) {
        $env:PYTHONPATH = $PreviousPythonPath
    }
    else {
        Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
    }
    Set-Location -LiteralPath $PreviousLocation
}
exit $ExitCode
