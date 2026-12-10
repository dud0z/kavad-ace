param([string]$BackendImage = 'kavad-api', [string]$FrontendImage = 'kavad-frontend')
. (Join-Path $PSScriptRoot 'backup_common.ps1')
$token = [Guid]::NewGuid().ToString('N').Substring(0, 8)
$sourceProject = "kavad-backup-verify-$token"
$restoreProject = "kavad-restore-verify-$token"
$badProject = "kavad-restore-bad-$token"
Assert-KavadUnusedProject $sourceProject
Assert-KavadNewProject $restoreProject
$directory = Join-Path $KavadRepoRoot "backup/verification-$token"
New-Item -ItemType Directory -Path $directory | Out-Null
$override = Join-Path $directory 'source.yaml'
$image = Invoke-KavadDocker @('image', 'inspect', '--format', '{{.Id}}', $BackendImage)
$frontImage = Invoke-KavadDocker @('image', 'inspect', '--format', '{{.Id}}', $FrontendImage)
@"
services:
  migrate:
    image: $image
  api:
    image: $image
    environment:
      ADAPTER_MODE: mock
  worker:
    image: $image
    environment:
      ADAPTER_MODE: mock
  frontend:
    image: $frontImage
"@ | Set-Content -LiteralPath $override -Encoding utf8NoBOM
$sourceArgs = @('compose', '-p', $sourceProject, '-f', (Join-Path $KavadRepoRoot 'compose.yaml'), '-f', $override)
$beforeFront = [Environment]::GetEnvironmentVariable('FRONTEND_PORT', 'Process')
$beforeBack = [Environment]::GetEnvironmentVariable('BACKEND_PORT', 'Process')
$fixture = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'tests/backup_fixture.py') -Raw

function Invoke-Fixture([string]$Container, [string]$Action) {
    $reply = $fixture | & docker exec -i $Container python - $Action 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) { throw "검증 자료 처리 실패: $Action" }
    return $reply.Trim()
}
function Assert-Rejected([scriptblock]$Action) {
    $rejected = $false
    try { & $Action | Out-Null } catch { $rejected = $true }
    if (!$rejected) { throw '거부돼야 하는 백업·복구 요청이 통과했습니다.' }
}

try {
    $env:FRONTEND_PORT = '0'
    $env:BACKEND_PORT = '0'
    Invoke-KavadDocker ($sourceArgs + @('up', '-d', '--no-build', '--pull', 'never', '--wait', '--wait-timeout', '60')) '새 검증 환경 시작' | Out-Null
    $source = Get-KavadStack $sourceProject
    $seed = Invoke-Fixture $source.api.id 'seed' | ConvertFrom-Json
    $busy = Join-Path $directory 'busy'
    Assert-Rejected { & (Join-Path $PSScriptRoot 'backup_stack.ps1') -ProjectName $sourceProject -OutputDirectory $busy }
    if (Test-Path -LiteralPath $busy) { throw '진행 중인 작업 거부 전에 백업 폴더가 생성됐습니다.' }
    Invoke-Fixture $source.api.id 'finish' | Out-Null
    $backup = Join-Path $directory 'roundtrip'
    & (Join-Path $PSScriptRoot 'backup_stack.ps1') -ProjectName $sourceProject -OutputDirectory $backup | Out-Null
    $resumed = Get-KavadStack $sourceProject
    if (!$resumed.api.state.Running -or !$resumed.worker.state.Running -or $resumed.api.id -ne $source.api.id -or $resumed.worker.id -ne $source.worker.id) { throw '백업 후 원본 실행 상태가 보존되지 않았습니다.' }
    & (Join-Path $PSScriptRoot 'restore_stack.ps1') -BackupDirectory $backup -ProjectName $restoreProject -BackendImage $BackendImage -FrontendImage $FrontendImage -FrontendPort 0 -BackendPort 0 | Out-Null
    $restored = Get-KavadStack $restoreProject
    $results = Invoke-Fixture $restored.api.id 'check' | ConvertFrom-Json
    if (!$results.account_request_preserved -or !$results.session_presence_preserved) { throw '복구 후 계정 신청·세션 접속 관계 검증이 누락됐습니다.' }
    if ((Invoke-KavadDocker @('exec', $restored.redis.id, 'redis-cli', 'LLEN', 'celery')) -ne '0') { throw '복구 Redis 작업 큐가 비어 있지 않습니다.' }
    if ((Invoke-KavadDocker @('exec', $restored.worker.id, 'python', '-m', 'celery', '-A', 'celery_app:celery_app', 'inspect', 'ping', '--timeout', '10')) -notmatch 'pong') { throw '복구 Celery 워커의 Redis 연결 확인 실패' }
    $port = Invoke-KavadDocker @('inspect', '--format', '{{(index (index .NetworkSettings.Ports "8000/tcp") 0).HostPort}}', $restored.api.id)
    $anonymous = Invoke-WebRequest -Uri "http://127.0.0.1:$port/api/artifacts/$($seed.public_id)/download" -SkipHttpErrorCheck -TimeoutSec 10
    if ($anonymous.StatusCode -ne 401) { throw '복구 후 익명 다운로드가 차단되지 않습니다.' }
    # 비밀번호와 세션 응답은 메모리에만 유지하고 결과 파일·로그에는 포함하지 않는다.
    $loginBody = @{ username = $seed.username; password = $seed.password } | ConvertTo-Json -Compress
    try {
        $login = Invoke-WebRequest -Uri "http://127.0.0.1:$port/api/auth/login" -Method Post -ContentType 'application/json' -Body $loginBody -SessionVariable verificationSession -SkipHttpErrorCheck -TimeoutSec 10
    } catch { throw '복구 검증용 일회성 계정 로그인 요청이 실패했습니다.' }
    if ($login.StatusCode -ne 200) { throw '복구 검증용 일회성 계정으로 로그인할 수 없습니다.' }
    $loginBody = $null
    $seed.password = $null
    $login = $null
    $publicFile = Join-Path $directory 'downloaded.txt'
    Invoke-WebRequest -Uri "http://127.0.0.1:$port/api/artifacts/$($seed.public_id)/download" -WebSession $verificationSession -OutFile $publicFile -TimeoutSec 10
    if ((Get-FileHash -LiteralPath $publicFile -Algorithm SHA256).Hash.ToLowerInvariant() -ne $seed.sha256) { throw '복구 파일 API 다운로드 체크섬이 다릅니다.' }
    $restricted = Invoke-WebRequest -Uri "http://127.0.0.1:$port/api/artifacts/$($seed.restricted_id)/download" -WebSession $verificationSession -SkipHttpErrorCheck -TimeoutSec 10
    if ($restricted.StatusCode -ne 403) { throw '복구 후 제한 산출물 다운로드가 차단되지 않습니다.' }
    Assert-Rejected { & (Join-Path $PSScriptRoot 'restore_stack.ps1') -BackupDirectory $backup -ProjectName $restoreProject -BackendImage $BackendImage -FrontendImage $FrontendImage -FrontendPort 0 -BackendPort 0 }
    $tampered = Join-Path $directory 'tampered'
    New-Item -ItemType Directory -Path $tampered | Out-Null
    Get-ChildItem -LiteralPath $backup -File | Copy-Item -Destination $tampered
    [IO.File]::AppendAllText((Join-Path $tampered 'database.dump'), 'changed')
    Assert-Rejected { & (Join-Path $PSScriptRoot 'restore_stack.ps1') -BackupDirectory $tampered -ProjectName $badProject -BackendImage $BackendImage -FrontendImage $FrontendImage -FrontendPort 0 -BackendPort 0 }
    Assert-KavadNewProject $badProject
    Invoke-KavadDocker @('stop', $source.api.id, $source.worker.id) | Out-Null
    & (Join-Path $PSScriptRoot 'backup_stack.ps1') -ProjectName $sourceProject -OutputDirectory (Join-Path $directory 'stopped') | Out-Null
    $stopped = Get-KavadStack $sourceProject
    if ($stopped.api.state.Running -or $stopped.worker.state.Running) { throw '백업이 원래 정지된 서비스를 시작했습니다.' }
    Invoke-KavadDocker @('start', $source.api.id, $source.worker.id) | Out-Null
    Invoke-Fixture $source.api.id 'corrupt' | Out-Null
    $failed = Join-Path $directory 'failed'
    Assert-Rejected { & (Join-Path $PSScriptRoot 'backup_stack.ps1') -ProjectName $sourceProject -OutputDirectory $failed }
    $resumed = Get-KavadStack $sourceProject
    if (!$resumed.api.state.Running -or !$resumed.worker.state.Running -or (Test-Path -LiteralPath (Join-Path $failed 'manifest.json'))) { throw '실패 백업의 완료 표시 또는 실행 상태가 잘못됐습니다.' }
    $evidence = [ordered]@{
        source_project = $sourceProject; restore_project = $restoreProject
        relationships = $results.relationships; checksums = $results.checksums; sequence_ids = $results.sequence_ids
        account_preserved = $results.account_preserved; session_preserved = $results.session_preserved; audit_preserved = $results.audit_preserved
        account_request_preserved = $results.account_request_preserved; session_presence_preserved = $results.session_presence_preserved
        anonymous_download_401 = $true; authenticated_public_download_checksum = $true; public_download_checksum = $true; restricted_download_403 = $true
        redis_queue_empty = $true; celery_ping = $true
        busy_job_rejected = $true; overwrite_rejected = $true; corruption_rejected_before_creation = $true
        original_running_state_preserved = $true; original_stopped_state_preserved = $true; failed_backup_resumed = $true
    }
    $scriptHashes = [ordered]@{}
    foreach ($relative in @('scripts/backup_common.ps1', 'scripts/backup_stack.ps1', 'scripts/restore_stack.ps1', 'scripts/backup_snapshot.sql', 'scripts/backup_counts.sql', 'scripts/verify_backup.ps1', 'scripts/tests/backup_fixture.py', 'antigravity/backend/scripts/backup_bundle.py')) {
        $scriptHashes[$relative] = (Get-FileHash -LiteralPath (Join-Path $KavadRepoRoot $relative) -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    $evidence['script_sha256'] = $scriptHashes
    $evidence | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $directory 'result.json') -Encoding utf8NoBOM
    Write-Output "백업·복구 통합 검증 통과: $directory/result.json"
} finally {
    # 이번 스크립트가 새로 만든 두 검증 프로젝트만 볼륨까지 정리한다.
    try {
        foreach ($project in @($sourceProject, $restoreProject)) {
            Invoke-KavadDocker @('compose', '-p', $project, '-f', (Join-Path $KavadRepoRoot 'compose.yaml'), 'down', '--timeout', '3', '-v', '--remove-orphans') '검증 환경 정리' | Out-Null
        }
    } finally {
        [Environment]::SetEnvironmentVariable('FRONTEND_PORT', $beforeFront, 'Process')
        [Environment]::SetEnvironmentVariable('BACKEND_PORT', $beforeBack, 'Process')
    }
}
