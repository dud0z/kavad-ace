# 실제 Compose 구성의 관리자 연동을 격리 환경에서 반복 검증한다.
param(
    [ValidateRange(1024, 65535)][int]$ApiPort = 18080,
    [ValidateRange(1024, 65535)][int]$FrontendPort = 15175,
    [switch]$MigrationOnly
)
$ErrorActionPreference = 'Stop'
$workspacePath = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
$checkId = [guid]::NewGuid().ToString('N').Substring(0, 10)
$checkProject = "kavad-admin-check-$checkId"
$checkDirectory = Join-Path $workspacePath ".pytest_cache/admin-check-$checkId"
New-Item -ItemType Directory -Path $checkDirectory -Force | Out-Null
$checkEnv = Join-Path $checkDirectory 'check.env'
$checkOverride = Join-Path $checkDirectory 'compose.yaml'
$composeOptions = @('compose', '-p', $checkProject, '--env-file', $checkEnv, '-f', (Join-Path $workspacePath 'compose.yaml'), '-f', $checkOverride)

function New-CheckSecret {
    $bytes = New-Object byte[] 36
    $generator = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($bytes) } finally { $generator.Dispose() }
    return [Convert]::ToBase64String($bytes).Replace('+', '-').Replace('/', '_').TrimEnd('=')
}
function Invoke-CheckCompose {
    param([string[]]$DockerArguments, [string]$LogName)
    if ($LogName) {
        & docker @composeOptions @DockerArguments 2>&1 | Tee-Object -FilePath (Join-Path $checkDirectory $LogName)
    } else { & docker @composeOptions @DockerArguments }
    if ($LASTEXITCODE -ne 0) { throw "격리 Compose 검증 실패: $($DockerArguments[0])" }
}
function Invoke-CheckPhase {
    param([string]$Phase)
    Invoke-CheckCompose -DockerArguments @('exec', '-T', 'api', 'python', '-m', 'scripts.verify_admin_operations', '--phase', $Phase) -LogName "$Phase.log"
}

$utf8 = New-Object Text.UTF8Encoding($false)
[IO.File]::WriteAllText($checkEnv, (@(
    'POSTGRES_USER=kavad', "POSTGRES_DB=kavad_admin_check_$checkId",
    "POSTGRES_PASSWORD=$(New-CheckSecret)", "KAVAD_RUNTIME_PASSWORD=$(New-CheckSecret)",
    "KAVAD_ADMIN_CHECK_PASSWORD=$(New-CheckSecret)", "BACKEND_PORT=$ApiPort", "FRONTEND_PORT=$FrontendPort",
    'ADAPTER_MODE=real', "CORS_ORIGINS=http://localhost:$FrontendPort,http://127.0.0.1:$FrontendPort"
) -join "`n") + "`n", $utf8)
$sourcePath = (Join-Path $workspacePath 'antigravity/backend').Replace('\', '/')
$services = @{}
foreach ($serviceName in @('api', 'worker', 'migrate')) {
    $services[$serviceName] = @{
        image = 'kavad-api'; environment = @{ DATABASE_URL = '' }
        volumes = @("${sourcePath}:/app/backend:ro")
    }
}
$services.api.command = @('python', '-m', 'uvicorn', 'scripts._admin_probe:api', '--host', '0.0.0.0', '--port', '8000', '--no-access-log', '--no-proxy-headers')
$services.api.environment.KAVAD_ADMIN_CHECK_PASSWORD = '${KAVAD_ADMIN_CHECK_PASSWORD}'
$services.worker.command = @('python', '-m', 'celery', '-A', 'scripts._admin_probe:celery_app', 'worker', '--loglevel=INFO', '--concurrency=3', '--pool=prefork')
$services.frontend = @{ image = 'kavad-frontend' }
[IO.File]::WriteAllText($checkOverride, (@{ services = $services } | ConvertTo-Json -Depth 8), $utf8)

try {
    # 기존 로컬 이미지를 사용한다. 검증할 소스는 읽기 전용으로 연결한다.
    Invoke-CheckCompose -DockerArguments @('config', '--quiet')
    Invoke-CheckCompose -DockerArguments @('up', '-d', '--no-build', '--wait', '--wait-timeout', '120') -LogName 'startup.log'
    Invoke-CheckCompose -DockerArguments @('run', '--rm', '--no-deps', 'migrate', 'python', '-m', 'scripts.verify_access_migration') -LogName 'access-migration.log'
    if ($MigrationOnly) { Write-Output "접속 기록 이관 검증 통과. 기록: $checkDirectory"; return }
    Invoke-CheckPhase 'normal'
    Invoke-CheckCompose -DockerArguments @('stop', '--timeout', '15', 'worker')
    Invoke-CheckPhase 'worker-down'
    Invoke-CheckCompose -DockerArguments @('up', '-d', '--no-build', '--no-deps', 'worker')
    Invoke-CheckPhase 'recovered'
    Invoke-CheckCompose -DockerArguments @('stop', '--timeout', '10', 'redis')
    Invoke-CheckPhase 'broker-down'
    Invoke-CheckCompose -DockerArguments @('up', '-d', '--no-build', '--no-deps', 'redis')
    Invoke-CheckCompose -DockerArguments @('restart', '--no-deps', 'worker')
    Invoke-CheckCompose -DockerArguments @('exec', '-T', 'api', 'python', '-m', 'scripts.verify_admin_operations', '--phase', 'recovered') -LogName 'broker-recovered.log'
    Write-Output "실제 관리자 연동 검증 통과. 기록: $checkDirectory"
} finally {
    # 생성한 프로젝트만 정리하며 기존 서비스와 볼륨에는 접근하지 않는다.
    if ($checkProject -notmatch '^kavad-admin-check-[a-f0-9]{10}$') { throw '검증 프로젝트 이름이 올바르지 않습니다.' }
    Invoke-CheckCompose -DockerArguments @('down', '--volumes', '--timeout', '15') -LogName 'cleanup.log'
    Remove-Item -LiteralPath $checkEnv -Force
}
