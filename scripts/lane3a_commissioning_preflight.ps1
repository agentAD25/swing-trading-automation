# PowerShell 5.1 attended Lane 3A preflight. Does not send mail or read tokens.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$commit = git rev-parse HEAD
$tree = git rev-parse "HEAD^{tree}"
Write-Host "LANE3A_COMMIT=$commit"
Write-Host "LANE3A_TREE=$tree"
$status = git status --porcelain
if ($status) { throw "WORKTREE_DIRTY" }
$prod = git -C "D:\swing-trading-automation" rev-parse HEAD
Write-Host "PRODUCTION_HEAD=$prod"
if ($prod -ne "70e20d191d0f0abe9a5ad12562fafc2aaee2b63a") {
  throw "PRODUCTION_CHECKOUT_CHANGED"
}
$env:PYTHONPATH = Join-Path $Root "src"
py -3 (Join-Path $Root "scripts\lane3a_commissioning_preflight.py")
