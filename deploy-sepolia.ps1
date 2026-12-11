<#
    deploy-sepolia.ps1
    ------------------
    One-command deployment of the Blockchain-AI Enhanced ONDC contracts to the
    Ethereum Sepolia testnet, from Windows PowerShell.

    USAGE (from the project root):
        .\deploy-sepolia.ps1              # preflight, compile, migrate, smoke test
        .\deploy-sepolia.ps1 -SkipTests   # deploy only, no smoke suite
        .\deploy-sepolia.ps1 -CheckOnly   # preflight only, deploy nothing
        .\deploy-sepolia.ps1 -Reset       # force a fresh deployment of both contracts

    If PowerShell refuses to run this file, allow local scripts for this window
    only:
        Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

    SECURITY
    --------
    This script never asks for, prints, or logs a private key. It reads .env the
    same way Truffle does and reports only whether values are present and
    well-formed. Nothing secret appears in its output, so the transcript is safe
    to paste into a report.
#>

[CmdletBinding()]
param(
    [switch]$SkipTests,
    [switch]$CheckOnly,
    [switch]$Reset
)

$ErrorActionPreference = "Stop"
$ProjectRoot = $PSScriptRoot
$BlockchainDir = Join-Path $ProjectRoot "blockchain"
$BackendDir = Join-Path $ProjectRoot "backend"

function Write-Head($text) {
    Write-Host ""
    Write-Host ("=" * 70) -ForegroundColor Cyan
    Write-Host "  $text" -ForegroundColor Cyan
    Write-Host ("=" * 70) -ForegroundColor Cyan
}
function Write-Step($text) { Write-Host "`n>> $text" -ForegroundColor White }
function Write-Ok($text) { Write-Host "   [ok]   $text" -ForegroundColor Green }
function Write-Warn2($text) { Write-Host "   [warn] $text" -ForegroundColor Yellow }
function Write-Bad($text) { Write-Host "   [FAIL] $text" -ForegroundColor Red }

function Stop-With($message) {
    Write-Host ""
    Write-Bad $message
    Write-Host ""
    Write-Host "Nothing was deployed. Fix the problem above and run this script again." -ForegroundColor Red
    exit 1
}

Write-Head "SEPOLIA DEPLOYMENT  -  Blockchain-AI Enhanced ONDC"
Write-Host "  Project root: $ProjectRoot"
Write-Host "  No private key is ever printed by this script."

# ---------------------------------------------------------------- 1. tooling
Write-Step "Step 1 of 6  -  checking your tools"

foreach ($tool in @("node", "npm", "python")) {
    $found = Get-Command $tool -ErrorAction SilentlyContinue
    if (-not $found) {
        Stop-With "'$tool' was not found on your PATH. Install it, then open a NEW PowerShell window."
    }
}
$nodeVersion = (node --version)
Write-Ok "node $nodeVersion"
Write-Ok "npm  $(npm --version)"
Write-Ok "python $((python --version) -replace 'Python ','')"

$versionParts = ($nodeVersion -replace '^v', '') -split '\.'
$major = 0
[void][int]::TryParse($versionParts[0], [ref]$major)
if ($major -gt 0 -and $major -lt 16) {
    Stop-With "Node $nodeVersion is too old for Truffle. Install Node 18 LTS or newer."
}
if ($major -ge 23) {
    Write-Warn2 "Node $nodeVersion is newer than Truffle was tested against. If the migration behaves oddly, try Node 18 LTS."
}

# ------------------------------------------------------------------ 2. files
Write-Step "Step 2 of 6  -  checking the project files"

if (-not (Test-Path $BlockchainDir)) { Stop-With "blockchain\ folder not found. Run this script from the project root." }
$envPath = Join-Path $ProjectRoot ".env"
if (-not (Test-Path $envPath)) {
    Write-Bad ".env not found."
    Write-Host ""
    Write-Host "   Create it by copying the template:" -ForegroundColor Yellow
    Write-Host "       Copy-Item .env.example .env" -ForegroundColor Yellow
    Write-Host "       notepad .env" -ForegroundColor Yellow
    Write-Host ""
    Write-Host "   Then fill in BLOCKCHAIN_NETWORK, SEPOLIA_RPC_URL," -ForegroundColor Yellow
    Write-Host "   DEPLOYER_PRIVATE_KEY and BACKEND_SIGNER_PRIVATE_KEY." -ForegroundColor Yellow
    exit 1
}
Write-Ok ".env found"

if (-not (Test-Path (Join-Path $BlockchainDir "node_modules"))) {
    Write-Warn2 "blockchain\node_modules is missing - installing dependencies (this takes a few minutes)..."
    Push-Location $BlockchainDir
    try { npm install } finally { Pop-Location }
    if ($LASTEXITCODE -ne 0) { Stop-With "npm install failed in blockchain\." }
}
Write-Ok "blockchain dependencies present"

# -------------------------------------------------------------- 3. preflight
Write-Step "Step 3 of 6  -  preflight validation (checks .env and your funding)"

Push-Location $BackendDir
try {
    python (Join-Path $BackendDir "scripts\preflight_sepolia.py")
    $preflight = $LASTEXITCODE
} finally {
    Pop-Location
}
if ($preflight -ne 0) {
    Stop-With "Preflight found blocking problems (listed above). No gas was spent."
}
Write-Ok "Preflight passed"

if ($CheckOnly) {
    Write-Head "CHECK ONLY  -  everything is ready, nothing was deployed"
    Write-Host "  Run .\deploy-sepolia.ps1 (without -CheckOnly) to deploy."
    exit 0
}

# ---------------------------------------------------------------- 4. compile
Write-Step "Step 4 of 6  -  compiling the contracts"

Push-Location $BlockchainDir
try {
    npx truffle compile
    if ($LASTEXITCODE -ne 0) { Stop-With "Compilation failed. Read the Solidity error above." }
    Write-Ok "TrustRegistry.sol and MarketplaceEscrow.sol compiled"

    # ------------------------------------------------------------ 5. migrate
    Write-Step "Step 5 of 6  -  deploying to Sepolia"
    Write-Host "   This spends real Sepolia gas and takes 1-4 minutes." -ForegroundColor Yellow
    Write-Host "   Leave this window alone until it finishes." -ForegroundColor Yellow
    Write-Host ""

    $migrateArgs = @("truffle", "migrate", "--network", "sepolia")
    if ($Reset) { $migrateArgs += "--reset" }

    $started = Get-Date
    npx @migrateArgs
    if ($LASTEXITCODE -ne 0) {
        Stop-With "Deployment failed. See docs\SEPOLIA-DEPLOYMENT-WINDOWS.md, 'Troubleshooting'."
    }
    $elapsed = [math]::Round(((Get-Date) - $started).TotalSeconds, 1)
    Write-Ok "Migration finished in $elapsed seconds"

    $summaryPath = Join-Path $BlockchainDir "build\deployment-sepolia.json"
    if (Test-Path $summaryPath) {
        $summary = Get-Content $summaryPath -Raw | ConvertFrom-Json
        Write-Host ""
        Write-Host "   Deployed addresses" -ForegroundColor Green
        Write-Host "     TrustRegistry     $($summary.contracts.TrustRegistry)"
        Write-Host "     MarketplaceEscrow $($summary.contracts.MarketplaceEscrow)"
        Write-Host "     chain id          $($summary.chainId)"
        Write-Host ""
        Write-Host "   Verify on Etherscan (open these in your browser)" -ForegroundColor Green
        Write-Host "     $($summary.explorer.TrustRegistry)"
        Write-Host "     $($summary.explorer.MarketplaceEscrow)"
    } else {
        Write-Warn2 "build\deployment-sepolia.json was not written. Check the migration output above."
    }

    # --------------------------------------------------------------- 6. test
    if ($SkipTests) {
        Write-Step "Step 6 of 6  -  smoke suite SKIPPED (-SkipTests)"
    } else {
        Write-Step "Step 6 of 6  -  running the Sepolia smoke suite"
        Write-Host "   About 8 real transactions, 2-5 minutes. Timings are measured, not estimated." -ForegroundColor Yellow
        Write-Host ""
        npx truffle test test/sepolia_smoke.test.js --network sepolia
        if ($LASTEXITCODE -ne 0) {
            Write-Bad "The smoke suite reported a failure."
            Write-Host "   The contracts ARE deployed. See the troubleshooting guide before re-running." -ForegroundColor Yellow
            exit 1
        }
        Write-Ok "Smoke suite passed. Timings written to blockchain\build\sepolia-smoke-timings.json"
    }
} finally {
    Pop-Location
}

Write-Head "SEPOLIA DEPLOYMENT COMPLETE"
Write-Host @"
  What to do next
  ---------------
  1. Confirm BLOCKCHAIN_NETWORK=sepolia in .env, then start the backend:
         cd backend
         uvicorn app.main:app --reload --port 8000

  2. Open http://127.0.0.1:8000 and check the blockchain status panel.
     It should show the Sepolia addresses and 'Connected'.

  3. Add Sepolia to MetaMask, import the same test account, and complete one
     purchase in the browser.

  4. Record the real numbers in docs\KPI-RESULTS.md - the addresses, the
     transaction hashes, and the timings from sepolia-smoke-timings.json.

  Full walkthrough: docs\SEPOLIA-DEPLOYMENT-WINDOWS.md
"@ -ForegroundColor White
