# Monday M12 PAPER order procedure. Windows PowerShell 5.1.
# Invoke with -File. This script performs no broker request and no database
# connection. Stages A-D stay NOT_RUN until their own grants exist. Stages E
# and F stay blocked. A completed earlier stage does not enable Stage E.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\m12_paper_order_acceptance.ps1 -Stage A
#
# Stage A: authenticated PAPER reads. Requires signed operational activation.
# Stage B: isolated PostgreSQL consumer test. Requires the M11 named grant
#          and scripts\m11_postgres_consumer_acceptance.ps1.
# Stage C: swingtrade_receipt_dev as swingtrade_app. Requires a separate
#          application-authentication grant. Migrator evidence does not transfer.
# Stage D: no-send rehearsal. Requires Stage A and Stage B results plus the
#          unsent plan. It still cannot POST.
# Stage E: one AAPL PAPER limit order. Blocked by ORDER_DURABILITY_UNAVAILABLE.
# Stage F: broker lookup after that order. Blocked with Stage E.

[CmdletBinding()]
param(
    [string]$Stage = ""
)

$ErrorActionPreference = "Stop"

if ($MyInvocation.InvocationName -eq ".") {
    Write-Output "M12_STAGE_DENIED"
    exit 1
}

if ($Stage -eq "A") {
    Write-Output "M12_STAGE_A_NOT_RUN SIGNED_OPERATIONAL_ACTIVATION_NOT_EXERCISED"
    exit 2
}
if ($Stage -eq "B") {
    Write-Output "M12_STAGE_B_NOT_RUN SWINGTRADE_M11_POSTGRES_GRANT"
    exit 2
}
if ($Stage -eq "C") {
    Write-Output "M12_STAGE_C_NOT_RUN APPLICATION_AUTHENTICATION_ABSENT"
    exit 2
}
if ($Stage -eq "D") {
    Write-Output "M12_STAGE_D_NOT_RUN PRE_DISPATCH_AUTHORIZATION_REQUIRED"
    exit 2
}
if ($Stage -eq "E") {
    Write-Output "M12_STAGE_E_BLOCKED ORDER_DURABILITY_UNAVAILABLE"
    exit 1
}
if ($Stage -eq "F") {
    Write-Output "M12_STAGE_F_BLOCKED ORDER_DURABILITY_UNAVAILABLE"
    exit 1
}
Write-Output "M12_STAGE_DENIED"
exit 1
