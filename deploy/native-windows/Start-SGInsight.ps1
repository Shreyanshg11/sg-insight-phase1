param(
    [ValidateSet('Local', 'Production')]
    [string]$Mode = 'Local',
    [string]$DataDirectory = 'D:\SG-Insight-UserData',
    [ValidateRange(1024, 65535)]
    [int]$Port = 8000
)

$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$python = Join-Path $repoRoot 'backend\.venv\Scripts\python.exe'
$staticRoot = Join-Path $repoRoot 'frontend\dist'

if (-not (Test-Path $python -PathType Leaf)) {
    throw 'Project Python environment is missing. Create backend\.venv first.'
}
if (-not (Test-Path (Join-Path $staticRoot 'index.html') -PathType Leaf)) {
    throw 'Frontend build is missing. Run npm run build from frontend first.'
}

$dataPath = [System.IO.Path]::GetFullPath($DataDirectory)
if (-not (Test-Path $dataPath -PathType Container)) {
    New-Item -ItemType Directory -Path $dataPath -Force | Out-Null
}

$env:ENVIRONMENT = if ($Mode -eq 'Production') { 'production' } else { 'development' }
$env:SG_INSIGHT_DATA_DIR = $dataPath
$env:SG_INSIGHT_SERVE_FRONTEND = 'true'
$env:SG_INSIGHT_STATIC_DIR = $staticRoot
$env:SG_INSIGHT_COOKIE_SECURE = if ($Mode -eq 'Production') { 'true' } else { 'false' }
$env:AI_PROVIDER = 'ollama'
$env:OLLAMA_BASE_URL = 'http://127.0.0.1:11434'
$env:OLLAMA_MODEL = 'qwen2.5:3b'

if ($Mode -eq 'Production') {
    if ([string]::IsNullOrWhiteSpace($env:SG_INSIGHT_SESSION_SECRET) -or
        [System.Text.Encoding]::UTF8.GetByteCount($env:SG_INSIGHT_SESSION_SECRET) -lt 32) {
        throw 'Production requires an existing SG_INSIGHT_SESSION_SECRET of at least 32 bytes.'
    }
    $origins = @($env:CORS_ORIGINS -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    if ($origins.Count -eq 0 -or @($origins | Where-Object { $_ -notmatch '^https://[^/]+$' }).Count -gt 0) {
        throw 'Production requires CORS_ORIGINS to contain exact HTTPS origins.'
    }
}

Push-Location (Join-Path $repoRoot 'backend')
try {
    & $python -m uvicorn app.main:app --host 127.0.0.1 --port $Port
    if ($LASTEXITCODE -ne 0) {
        throw "SG-Insight exited with code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}
