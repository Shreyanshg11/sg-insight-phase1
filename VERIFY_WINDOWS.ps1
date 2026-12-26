<#
.SYNOPSIS
  Runs the real backend (pytest) and frontend (node tests, oxlint, vite build) verification for SG-Insight.

.DESCRIPTION
  * Compatible with Windows PowerShell 5.1 and PowerShell 7+ (no && / || / ?? / ternary; ASCII only).
  * Stops at the first failing stage; every native command's exit code is checked explicitly.
  * Final stage runs `npm run test:e2e` (frontend\e2e\run-e2e.mjs): the real WorkbenchPage rendered in jsdom against a
    live backend started on a free port with its own temporary data directory. It needs esbuild + jsdom (installed from
    the npm registry into a temp dir unless cached) and the backend virtual environment; it does NOT launch a browser.
    If those prerequisites are unavailable the stage is reported NOT VERIFIED (never PASS).
    (The separate real-Chromium script frontend\e2e\browser-e2e.cjs is a manual flow and is not run here.)
  * Exit codes: 0 = every stage passed, 1 = at least one stage failed, 2 = nothing failed but a stage is NOT VERIFIED.
  * Prints PASS / FAIL / SKIPPED per stage and a final summary. "ALL STAGES PASSED" is printed only if every
    stage passed, and the script exits 0 only in that case (non-zero otherwise).
  * All test data lives in one unique temporary directory. The original SG_INSIGHT_DATA_DIR value is saved and
    restored. D:\SG-Insight-UserData is never read, written or deleted; the script refuses to run if the
    temporary directory would resolve inside it.
  * The Python virtual environment is created inside the same temporary directory (not in the repository).

.PARAMETER KeepData
  Keep the temporary directory (test data + virtual environment) instead of removing it at the end.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\VERIFY_WINDOWS.ps1
  pwsh -NoProfile -File .\VERIFY_WINDOWS.ps1
#>
[CmdletBinding()]
param([switch]$KeepData)

Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'

$ProtectedUserData = 'D:\SG-Insight-UserData'
$RepoRoot = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }
$Results = New-Object System.Collections.ArrayList
$Failed = $false
$Unverified = $false

function Add-Result([string]$Name, [string]$Status, [string]$Detail) {
    [void]$Results.Add([pscustomobject]@{ Stage = $Name; Status = $Status; Detail = $Detail })
}

# Runs a native command and FAILS the stage unless its exit code is 0.
# Native stderr is deliberately not redirected: under 'Stop', Windows PowerShell 5.1 turns redirected stderr into
# terminating errors, and pip/npm write harmless warnings there. The exit code is the source of truth.
function Invoke-Native([string]$Exe, [string[]]$Arguments) {
    $global:LASTEXITCODE = 0
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { & $Exe @Arguments } finally { $ErrorActionPreference = $previous }
    $code = $global:LASTEXITCODE
    if ($code -ne 0) { throw ("'{0} {1}' exited with code {2}" -f $Exe, ($Arguments -join ' '), $code) }
}

function Invoke-Stage([string]$Name, [scriptblock]$Body) {
    if ($script:Failed) { Add-Result $Name 'SKIPPED' 'an earlier stage failed'; return }
    Write-Host ''
    Write-Host ('=== {0} ===' -f $Name) -ForegroundColor Cyan
    $clock = [Diagnostics.Stopwatch]::StartNew()
    try {
        & $Body
        Add-Result $Name 'PASS' ('{0:N1}s' -f $clock.Elapsed.TotalSeconds)
        Write-Host ('PASS: {0}' -f $Name) -ForegroundColor Green
    } catch {
        $message = $_.Exception.Message
        if ($message.StartsWith('NOTVERIFIED:')) {
            $script:Unverified = $true
            $detail = $message.Substring('NOTVERIFIED:'.Length).Trim()
            Add-Result $Name 'NOT VERIFIED' $detail
            Write-Host ('NOT VERIFIED: {0} - {1}' -f $Name, $detail) -ForegroundColor Yellow
        } else {
            $script:Failed = $true
            Add-Result $Name 'FAIL' $message
            Write-Host ('FAIL: {0} - {1}' -f $Name, $message) -ForegroundColor Red
        }
    }
}

# Every process-level variable this script may change; saved now, restored exactly (including "was not set") at the end.
$ClearedEnv = @('ENVIRONMENT', 'RENDER', 'CORS_ORIGINS', 'SG_INSIGHT_SESSION_SECRET', 'SG_INSIGHT_AUTH_PASSWORD_HASH',
    'SG_INSIGHT_BOOTSTRAP_TOKEN', 'SG_INSIGHT_ADMIN_USER_IDS', 'AI_PROVIDER', 'OLLAMA_BASE_URL', 'OLLAMA_API_KEY',
    'CLOUDFLARE_ACCOUNT_ID', 'CLOUDFLARE_API_TOKEN')
$ManagedEnv = @('SG_INSIGHT_DATA_DIR', 'PYTHON', 'TEMP', 'TMP') + $ClearedEnv
$SavedEnv = @{}
foreach ($name in $ManagedEnv) { $SavedEnv[$name] = [Environment]::GetEnvironmentVariable($name, 'Process') }
$OriginalLocation = (Get-Location).Path
$TempBase = [IO.Path]::GetTempPath().TrimEnd('\')
$TempRoot = Join-Path $TempBase ('sg-insight-verify-' + [guid]::NewGuid().ToString('N'))
$ExitCode = 1
# npm.cmd avoids npm.ps1, which a restrictive execution policy can block.
$Npm = if (Get-Command 'npm.cmd' -ErrorAction SilentlyContinue) { 'npm.cmd' } else { 'npm' }
$VenvPython = $null

try {
    # Tests must not inherit real credentials or production settings; all are restored at the end.
    foreach ($name in $ClearedEnv) { [Environment]::SetEnvironmentVariable($name, $null, 'Process') }

    Invoke-Stage 'Preflight (repo, safety guard, Python >= 3.12, Node >= 22)' {
        if (-not (Test-Path (Join-Path $RepoRoot 'backend\requirements.txt')) -or -not (Test-Path (Join-Path $RepoRoot 'frontend\package.json'))) {
            throw "Run this script from the repository root (backend\requirements.txt / frontend\package.json not found under $RepoRoot)."
        }
        $full = [IO.Path]::GetFullPath($TempRoot)
        $guard = [IO.Path]::GetFullPath($ProtectedUserData).TrimEnd('\')
        if ($full.Equals($guard, [StringComparison]::OrdinalIgnoreCase) -or $full.StartsWith($guard + '\', [StringComparison]::OrdinalIgnoreCase)) {
            throw "Refusing to run: the temporary directory would be inside $ProtectedUserData."
        }
        if (Test-Path -LiteralPath $TempRoot) { throw "Temporary directory already exists: $TempRoot" }
        New-Item -ItemType Directory -Path $TempRoot | Out-Null
        $data = Join-Path $TempRoot 'data'
        New-Item -ItemType Directory -Path $data | Out-Null
        [Environment]::SetEnvironmentVariable('SG_INSIGHT_DATA_DIR', $data, 'Process')
        Write-Host ('Temporary directory (all test data + venv): {0}' -f $TempRoot)
        Write-Host ('SG_INSIGHT_DATA_DIR for this run:          {0}' -f $data)

        # Python 3.12+ is required: the pinned numpy 2.5.x and scipy 1.18.x declare Requires-Python >=3.12.
        $script:PyExe = $null; $script:PyPre = @()
        $candidates = @(@('py', @('-3.12')), @('py', @('-3.13')), @('python', @()), @('python3', @()))
        foreach ($c in $candidates) {
            if (-not (Get-Command $c[0] -ErrorAction SilentlyContinue)) { continue }
            $launcher = $c[0]; $launcherArgs = @($c[1])
            $global:LASTEXITCODE = 0
            $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
            try { & $launcher @launcherArgs -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' *> $null } catch { $global:LASTEXITCODE = 1 } finally { $ErrorActionPreference = $prev }
            if ($global:LASTEXITCODE -eq 0) { $script:PyExe = $launcher; $script:PyPre = $launcherArgs; break }
        }
        if (-not $script:PyExe) { throw 'Python 3.12 or newer was not found (try: winget install Python.Python.3.12).' }
        Invoke-Native $script:PyExe ($script:PyPre + @('--version'))

        foreach ($tool in 'node', 'npm') { if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "$tool was not found on PATH." } }
        $nodeVersion = (& node --version)
        if ($LASTEXITCODE -ne 0) { throw 'node --version failed.' }
        $major = [int](($nodeVersion -replace '^v', '').Split('.')[0])
        if ($major -lt 22) { throw "Node $nodeVersion found; Node 22 or newer is required." }
        Write-Host ('Node {0}' -f $nodeVersion)
    }

    Invoke-Stage 'Create Python virtual environment (in temp dir)' {
        $venv = Join-Path $TempRoot 'venv'
        Invoke-Native $script:PyExe ($script:PyPre + @('-m', 'venv', $venv))
        $script:VenvPython = Join-Path $venv 'Scripts\python.exe'
        if (-not (Test-Path -LiteralPath $script:VenvPython)) { throw "Virtual environment python not found: $($script:VenvPython)" }
    }

    Invoke-Stage 'Install backend dependencies (pinned by constraints.txt)' {
        Push-Location (Join-Path $RepoRoot 'backend')
        try {
            Invoke-Native $script:VenvPython @('-m', 'pip', 'install', '--upgrade', 'pip')
            Invoke-Native $script:VenvPython @('-m', 'pip', 'install', '-r', 'requirements.txt', '-r', 'requirements-dev.txt', '-c', 'constraints.txt')
            Invoke-Native $script:VenvPython @('-c', 'import fastapi, slowapi, pydantic, httpx, pytest; print(''imports ok'')')
        } finally { Pop-Location }
    }

    Invoke-Stage 'Backend: tests/test_history_api.py (real FastAPI app)' {
        Push-Location (Join-Path $RepoRoot 'backend')
        try { Invoke-Native $script:VenvPython @('-m', 'pytest', 'tests/test_history_api.py', '-v') } finally { Pop-Location }
    }

    Invoke-Stage 'Backend: tenant isolation and owner migration tests' {
        Push-Location (Join-Path $RepoRoot 'backend')
        try { Invoke-Native $script:VenvPython @('-m', 'pytest', '-q', '-rs', 'tests/test_tenant_isolation_http.py', 'tests/test_owner_migration.py', 'tests/test_two_user_isolation.py', 'tests/test_feedback.py', 'tests/test_auth.py', 'tests/test_account_controls.py') }
        finally { Pop-Location }
    }

    Invoke-Stage 'Backend: complete pytest suite' {
        Push-Location (Join-Path $RepoRoot 'backend')
        try { Invoke-Native $script:VenvPython @('-m', 'pytest', '-q', '-rs') } finally { Pop-Location }
    }

    Invoke-Stage 'Frontend: npm ci' {
        Push-Location (Join-Path $RepoRoot 'frontend')
        try { Invoke-Native $Npm @('ci') } finally { Pop-Location }
    }
    Invoke-Stage 'Frontend: npm test' {
        Push-Location (Join-Path $RepoRoot 'frontend')
        try { Invoke-Native $Npm @('test') } finally { Pop-Location }
    }
    Invoke-Stage 'Frontend: npm run lint (oxlint)' {
        Push-Location (Join-Path $RepoRoot 'frontend')
        try { Invoke-Native $Npm @('run', 'lint') } finally { Pop-Location }
    }
    Invoke-Stage 'Frontend: npm run build (vite)' {
        Push-Location (Join-Path $RepoRoot 'frontend')
        try { Invoke-Native $Npm @('run', 'build') } finally { Pop-Location }
    }

    Invoke-Stage 'Frontend: npm run test:e2e (jsdom UI vs live backend)' {
        $frontend = Join-Path $RepoRoot 'frontend'
        foreach ($required in @((Join-Path $frontend 'e2e\run-e2e.mjs'), (Join-Path $frontend 'e2e\run.mjs'), (Join-Path $RepoRoot 'backend\tests\sample_data.py'))) {
            if (-not (Test-Path -LiteralPath $required)) { throw "E2E file missing: $required" }
        }
        # The backend environment must be able to start the app (run-e2e.mjs imports the same modules).
        Invoke-Native $script:VenvPython @('-c', 'import fastapi, pandas, sklearn, uvicorn; print(''backend imports ok'')')

        # run-e2e.mjs installs esbuild + jsdom into a temp dir unless they are cached under node_modules\.codex-e2e-deps.
        $cache = Join-Path $frontend 'node_modules\.codex-e2e-deps\node_modules'
        $cached = (Test-Path -LiteralPath (Join-Path $cache 'esbuild')) -and (Test-Path -LiteralPath (Join-Path $cache 'jsdom'))
        if (-not $cached) {
            $global:LASTEXITCODE = 0
            $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
            try { & $Npm ping --fetch-retries=0 --fetch-timeout=20000 *> $null } catch { $global:LASTEXITCODE = 1 } finally { $ErrorActionPreference = $prev }
            if ($global:LASTEXITCODE -ne 0) {
                throw 'NOTVERIFIED: the npm registry is unreachable and esbuild/jsdom are not cached, so the E2E harness cannot be installed. Run again with network access.'
            }
        }

        # Keep everything the harness creates (its mkdtemp work dir, the data dir, npm temp installs) inside our unique temp dir.
        $e2eTemp = Join-Path $TempRoot 'e2e-tmp'
        New-Item -ItemType Directory -Path $e2eTemp | Out-Null
        [Environment]::SetEnvironmentVariable('TEMP', $e2eTemp, 'Process')
        [Environment]::SetEnvironmentVariable('TMP', $e2eTemp, 'Process')
        [Environment]::SetEnvironmentVariable('PYTHON', $script:VenvPython, 'Process')
        Push-Location $frontend
        try { Invoke-Native $Npm @('run', 'test:e2e') } finally { Pop-Location }
    }
}
finally {
    Set-Location -LiteralPath $OriginalLocation
    foreach ($name in $ManagedEnv) { [Environment]::SetEnvironmentVariable($name, $SavedEnv[$name], 'Process') }
    $removable = $TempRoot -and (Test-Path -LiteralPath $TempRoot) -and
        ((Split-Path -Leaf $TempRoot) -like 'sg-insight-verify-*') -and
        ((Split-Path -Parent $TempRoot) -eq $TempBase)
    if ($KeepData) {
        if ($removable) { Write-Host ('Kept temporary directory: {0}' -f $TempRoot) }
    } elseif ($removable) {
        try { Remove-Item -LiteralPath $TempRoot -Recurse -Force -ErrorAction Stop }
        catch { Write-Host ('Note: could not remove {0} ({1}). It only contains this run''s test data.' -f $TempRoot, $_.Exception.Message) -ForegroundColor Yellow }
    }
}

Write-Host ''
Write-Host '================ SUMMARY ================'
foreach ($r in $Results) {
    $color = switch ($r.Status) { 'PASS' { 'Green' } 'FAIL' { 'Red' } default { 'Yellow' } }
    Write-Host ('{0,-8} {1}' -f $r.Status, $r.Stage) -ForegroundColor $color
    if ($r.Status -eq 'FAIL') { Write-Host ('         {0}' -f $r.Detail) -ForegroundColor Red }
    if ($r.Status -eq 'NOT VERIFIED') { Write-Host ('         {0}' -f $r.Detail) -ForegroundColor Yellow }
}
$passed = @($Results | Where-Object { $_.Status -eq 'PASS' }).Count
if (-not $Failed -and -not $Unverified -and $Results.Count -gt 0 -and $passed -eq $Results.Count) {
    Write-Host ('ALL STAGES PASSED ({0}/{0})' -f $passed) -ForegroundColor Green
    $ExitCode = 0
} elseif (-not $Failed -and $Unverified) {
    Write-Host ('INCOMPLETE: no stage failed, but at least one is NOT VERIFIED ({0}/{1} passed). This is not a pass.' -f $passed, $Results.Count) -ForegroundColor Yellow
    $ExitCode = 2
} else {
    Write-Host ('VERIFICATION FAILED ({0}/{1} stages passed). Do not treat this release as verified.' -f $passed, $Results.Count) -ForegroundColor Red
    $ExitCode = 1
}
exit $ExitCode
