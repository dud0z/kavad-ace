param(
    [Parameter(Mandatory)][string]$BackupDirectory,
    [string]$ProjectName = '',
    [ValidateRange(0,65535)][int]$FrontendPort = 5181,
    [ValidateRange(0,65535)][int]$BackendPort = 8011,
    [string]$BackendImage = 'kavad-api',
    [string]$FrontendImage = 'kavad-frontend',
    [switch]$VerifyOnly
)
# 자신의 신뢰할 수 있는 내부 백업만 복구한다. 기존 환경 덮어쓰기는 지원하지 않는다.
. (Join-Path $PSScriptRoot 'backup_common.ps1')
$BackupDirectory = (Resolve-Path -LiteralPath $BackupDirectory).Path
$image = Invoke-KavadDocker @('image', 'inspect', '--format', '{{.Id}}', $BackendImage) '로컬 백엔드 이미지 확인'
Invoke-KavadBundle 'verify' $BackupDirectory $image | Out-Null
$manifest = Get-Content -LiteralPath (Join-Path $BackupDirectory 'manifest.json') -Raw | ConvertFrom-Json
if ($VerifyOnly) { Write-Output 'DB 덤프·파일 목록·SHA-256 검증 통과'; return }
Assert-KavadNewProject $ProjectName
if ($manifest.backend_image_id -ne $image) { throw '백업 시점과 다른 백엔드 이미지입니다. 동일한 로컬 이미지를 지정해 복구를 검증하세요.' }
$frontImage = Invoke-KavadDocker @('image', 'inspect', '--format', '{{.Id}}', $FrontendImage) '로컬 프런트 이미지 확인'
$directory = Join-Path $KavadRepoRoot "backup/restore-config-$ProjectName"
if (Test-Path -LiteralPath $directory) { throw '복구 설정 폴더가 이미 있습니다. 새 프로젝트 이름을 사용하세요.' }
New-Item -ItemType Directory -Path $directory | Out-Null
$override = Join-Path $directory 'compose.yaml'
@"
services:
  migrate:
    image: $image
  api:
    image: $image
    environment:
      ADAPTER_MODE: $($manifest.adapter_mode)
  worker:
    image: $image
    environment:
      ADAPTER_MODE: $($manifest.adapter_mode)
  frontend:
    image: $frontImage
"@ | Set-Content -LiteralPath $override -Encoding utf8NoBOM
$composeArgs = @('compose', '-p', $ProjectName, '-f', (Join-Path $KavadRepoRoot 'compose.yaml'), '-f', $override)
$oldFront = [Environment]::GetEnvironmentVariable('FRONTEND_PORT', 'Process')
$oldBack = [Environment]::GetEnvironmentVariable('BACKEND_PORT', 'Process')
$dumpPath = '/tmp/kavad-restore-' + [Guid]::NewGuid().ToString('N') + '.dump'
$pg = $null
$complete = $false
try {
    $env:FRONTEND_PORT = "$FrontendPort"
    $env:BACKEND_PORT = "$BackendPort"
    Invoke-KavadDocker ($composeArgs + @('up', '-d', '--no-build', '--pull', 'never', '--wait', '--wait-timeout', '60', 'postgres', 'redis')) '새 DB·Redis 생성' | Out-Null
    Invoke-KavadDocker ($composeArgs + @('create', '--no-build', '--pull', 'never', '--no-recreate', 'api')) '빈 파일 저장소 생성' | Out-Null
    $stack = Get-KavadStack $ProjectName
    $pg = $stack.postgres.id
    if ((Invoke-KavadSql $pg "SELECT count(*) FROM pg_tables WHERE schemaname='public';") -ne '0') { throw '복구 DB가 비어 있지 않습니다.' }
    if ((Invoke-KavadSql $pg "SELECT current_setting('server_version_num')::integer / 10000;") -ne "$($manifest.postgres_major)") { throw 'PostgreSQL 주 버전이 백업과 다릅니다.' }
    Invoke-KavadDocker @('cp', (Join-Path $BackupDirectory 'database.dump'), "${pg}:$dumpPath") 'DB 덤프 복사' | Out-Null
    Invoke-KavadDocker @('exec', $pg, 'sh', '-c', 'pg_restore --username="$POSTGRES_USER" --dbname="$POSTGRES_DB" --exit-on-error --single-transaction --no-owner --no-privileges "$1"', 'sh', $dumpPath) '빈 DB 복구' | Out-Null
    Invoke-KavadBundle 'unpack' $BackupDirectory $image (Get-KavadStorage $stack.api) | Out-Null
    $counts = Invoke-KavadSql $pg (Get-Content -LiteralPath (Join-Path $PSScriptRoot 'backup_counts.sql') -Raw) | ConvertFrom-Json
    Assert-KavadCounts $manifest.table_counts $counts
    # 큐는 복원하지 않는다. 완료된 DB 이력만 보관하고 새 Redis에서 시작한다.
    if ((Invoke-KavadSql $pg "SELECT count(*) FROM job WHERE status IN ('QUEUED','RUNNING','CANCEL_REQUESTED');") -ne '0') { throw '백업 DB에 미완료 작업이 있어 서비스를 시작하지 않습니다.' }
    Invoke-KavadDocker ($composeArgs + @('up', '-d', '--no-build', '--pull', 'never', '--wait', '--wait-timeout', '60', 'api', 'worker', 'frontend')) '복구 서비스 시작' | Out-Null
    $complete = $true
} finally {
    try {
        if ($pg) { Invoke-KavadDocker @('exec', $pg, 'rm', '-f', '--', $dumpPath) '임시 복구 덤프 정리' | Out-Null }
    } finally {
        [Environment]::SetEnvironmentVariable('FRONTEND_PORT', $oldFront, 'Process')
        [Environment]::SetEnvironmentVariable('BACKEND_PORT', $oldBack, 'Process')
        if (!$complete) {
            # 실패한 복구 데이터는 점검용으로 보존하고 쓰기 서비스를 정지한다.
            $partial = Get-KavadStack $ProjectName
            $running = @('api', 'worker', 'frontend' | Where-Object { $partial.ContainsKey($_) -and $partial[$_].state.Running } | ForEach-Object { $partial[$_].id })
            if ($running.Count) { Invoke-KavadDocker (@('stop', '--time', '30') + $running) '실패 환경 쓰기 정지' | Out-Null }
        }
    }
}
$frontend = (Get-KavadStack $ProjectName).frontend.id
$published = Invoke-KavadDocker @('inspect', '--format', '{{(index (index .NetworkSettings.Ports "80/tcp") 0).HostPort}}', $frontend) '복구 화면 포트 확인'
Write-Output "복구와 체크섬·행 수 검증 완료: http://localhost:$published/ (프로젝트 $ProjectName)"
