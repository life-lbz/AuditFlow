[CmdletBinding()]
param(
    [ValidateSet('Prepare', 'Api', 'Web', 'Smoke', 'ModelCheck')]
    [string]$Action = 'Prepare',
    [string]$Python = 'python',
    [switch]$Install,
    [ValidateSet('Stub', 'Remote')]
    [string]$Model = 'Stub'
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$runtime = Join-Path $project "data/_tmp_local_$($Model.ToLowerInvariant())"
$settings = @{
    ENVIRONMENT = 'development'
    DATABASE_URL = 'sqlite+aiosqlite:///' + ((Join-Path $runtime 'auditflow.db') -replace '\\', '/')
    DATA_DIR = $runtime
    STORAGE_BACKEND = 'local'
    LOCAL_STORAGE_DIR = Join-Path $runtime 'documents'
    MOCK_ERP_INPROCESS = 'true'
    ERP_BASE_URL = ' '
    AUTH_MODE = 'token'
    CASE_LOCK_BACKEND = 'memory'
    RATE_LIMIT_BACKEND = 'memory'
    CORS_ORIGINS = 'http://localhost:5173,http://127.0.0.1:5173'
    MODEL_PROVIDER = if ($Model -eq 'Stub') { 'stub' } else { 'openai_compatible' }
    VITE_API_BASE = 'http://127.0.0.1:8000'
    PYTHONUTF8 = '1'
}
$previousSettings = @{}

function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "命令执行失败（退出码 $LASTEXITCODE）：$Program"
    }
}

Push-Location $project
try {
    $null = New-Item -ItemType Directory -Force -Path $runtime
    foreach ($entry in $settings.GetEnumerator()) {
        $previousSettings[$entry.Key] = [Environment]::GetEnvironmentVariable($entry.Key)
        [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value)
    }

    switch ($Action) {
        'Prepare' {
            if ($Install) {
                Invoke-Checked $Python @('-m', 'pip', 'install', '-e', '.[dev]')
                Push-Location apps/web
                try { Invoke-Checked 'npm.cmd' @('ci') } finally { Pop-Location }
            }
            Invoke-Checked $Python @('-m', 'alembic', 'upgrade', 'head')
            Invoke-Checked $Python @('-m', 'infra.seed.run', 'all')
            Write-Host '初始化完成。请分别运行 Api 和 Web，再打开 http://127.0.0.1:5173 。'
        }
        'Api' {
            Invoke-Checked $Python @('-m', 'uvicorn', 'apps.api.main:app', '--host', '127.0.0.1', '--port', '8000')
        }
        'Web' {
            Push-Location apps/web
            try { Invoke-Checked 'npm.cmd' @('run', 'dev', '--', '--host', '127.0.0.1', '--strictPort') }
            finally { Pop-Location }
        }
        'Smoke' {
            Invoke-Checked $Python @('-m', 'infra.local_smoke')
        }
        'ModelCheck' {
            if ($Model -ne 'Remote') { throw '请使用 -Model Remote 检查 AutoDL 接入配置。' }
            Invoke-Checked $Python @('-m', 'infra.model_smoke')
        }
    }
} finally {
    foreach ($entry in $previousSettings.GetEnumerator()) {
        [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value)
    }
    Pop-Location
}
