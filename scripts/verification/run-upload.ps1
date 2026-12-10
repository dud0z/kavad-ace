# 임의 이름의 Linux Compose 프로젝트만 생성하고 finally에서 해당 자원을 정리한다.
$ErrorActionPreference = 'Stop'
$composeFile = Join-Path $PSScriptRoot 'compose.upload.yaml'
$projectSuffix = [Convert]::ToHexString([System.Security.Cryptography.RandomNumberGenerator]::GetBytes(12)).ToLowerInvariant()
$projectName = "kavad_upload_verify_$projectSuffix"
$emptyEnv = Join-Path $PSScriptRoot ".upload-verify-$projectSuffix.env"
$password = [Convert]::ToHexString([System.Security.Cryptography.RandomNumberGenerator]::GetBytes(32)).ToLowerInvariant()
$environmentNames = @('COMPOSE_FILE', 'COMPOSE_PROJECT_NAME', 'COMPOSE_ENV_FILES', 'COMPOSE_PROFILES',
    'COMPOSE_PATH_SEPARATOR', 'COMPOSE_DISABLE_ENV_FILE', 'KAVAD_UPLOAD_VERIFY_PASSWORD', 'KAVAD_UPLOAD_VERIFY_DATABASE')
$savedEnvironment = @{}
$ownedProject = $false
$result = 0

function Invoke-UploadCompose {
    & docker @script:composeArguments @args
    if ($LASTEXITCODE -ne 0) { throw "격리 Compose 명령이 실패했습니다: $($args[0])" }
}

try {
    foreach ($name in $environmentNames) {
        $savedEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $null, 'Process')
    }
    $env:COMPOSE_DISABLE_ENV_FILE = '1'
    $env:KAVAD_UPLOAD_VERIFY_PASSWORD = $password
    $env:KAVAD_UPLOAD_VERIFY_DATABASE = "kavad_upload_check_$projectSuffix"
    [System.IO.File]::WriteAllText($emptyEnv, '')
    $script:composeArguments = @('compose', '--env-file', $emptyEnv, '--project-directory', $PSScriptRoot,
        '--project-name', $projectName, '--file', $composeFile)
    $dockerMode = & docker info --format '{{.OSType}}'
    if ($LASTEXITCODE -ne 0 -or $dockerMode -ne 'linux') { throw '실행 중인 Linux Docker 엔진이 필요합니다.' }
    foreach ($kind in @('container', 'volume', 'network')) {
        $existing = if ($kind -eq 'container') {
            @(& docker ps --all --quiet --filter "label=com.docker.compose.project=$projectName")
        } else {
            @(& docker $kind ls --quiet --filter "label=com.docker.compose.project=$projectName")
        }
        if ($LASTEXITCODE -ne 0 -or $existing.Count -ne 0) { throw '같은 이름의 기존 자원이 있어 실행을 거부합니다.' }
    }
    $ownedProject = $true
    foreach ($image in @('kavad-resource-tests:a2', 'kavad-resource-frontend:a2', 'postgres:17-bookworm', 'redis:7-alpine')) {
        $imageId = & docker image inspect --format '{{.Id}}' $image
        if ($LASTEXITCODE -ne 0) { throw "검증 이미지가 준비되지 않았습니다: $image" }
        Write-Output "검증 이미지: $image $imageId"
    }
    Write-Output "격리 HTTP 검증 프로젝트: $projectName"
    Invoke-UploadCompose config --quiet
    Invoke-UploadCompose up --detach --wait --wait-timeout 120 api worker frontend
    $containerIds = @(& docker @script:composeArguments ps --quiet)
    if ($LASTEXITCODE -ne 0 -or $containerIds.Count -ne 5) { throw '격리 실행 컨테이너 수를 확인할 수 없습니다.' }
    foreach ($containerId in $containerIds) {
        $bindings = (& docker container inspect --format '{{json .HostConfig.PortBindings}}' $containerId) | ConvertFrom-Json -AsHashtable
        if ($LASTEXITCODE -ne 0 -or ($bindings -and $bindings.Count -ne 0)) { throw '검증 스택에 호스트 공개 포트가 있습니다.' }
    }
    $networkIds = @(& docker network ls --quiet --filter "label=com.docker.compose.project=$projectName")
    if ($LASTEXITCODE -ne 0 -or $networkIds.Count -ne 1) { throw '전용 네트워크 구성을 확인할 수 없습니다.' }
    $internalNetwork = & docker network inspect --format '{{.Internal}}' $networkIds[0]
    if ($LASTEXITCODE -ne 0 -or $internalNetwork -ne 'true') { throw '외부 통신이 차단된 내부 네트워크가 아닙니다.' }
    Write-Output '검증 통과: 호스트 공개 포트 0개·전용 내부 네트워크'
    Invoke-UploadCompose exec --no-TTY frontend nginx -t
    Invoke-UploadCompose run --rm --no-deps verify
} catch {
    $result = 1
    Write-Error -Message $_.Exception.Message -ErrorAction Continue
    if ($ownedProject) {
        # 실패 시에도 이 프로젝트의 상태만 확인하고 이어서 정리한다.
        & docker @script:composeArguments logs --no-color --tail 50 worker
        & docker @script:composeArguments logs --no-color --tail 10 api
        & docker @script:composeArguments exec --no-TTY postgres psql -U kavad_upload_owner -d $env:KAVAD_UPLOAD_VERIFY_DATABASE --command 'SELECT id,job_type,status,worker,error_class FROM job; SELECT state,wait_event_type,wait_event,left(query,160) FROM pg_stat_activity WHERE datname=current_database();'
    }
} finally {
    if ($ownedProject) {
        & docker @script:composeArguments down --volumes --remove-orphans --timeout 10
        if ($LASTEXITCODE -ne 0) { $result = 1 }
        foreach ($kind in @('container', 'volume', 'network')) {
            $remaining = if ($kind -eq 'container') {
                @(& docker ps --all --quiet --filter "label=com.docker.compose.project=$projectName")
            } else {
                @(& docker $kind ls --quiet --filter "label=com.docker.compose.project=$projectName")
            }
            if ($LASTEXITCODE -ne 0 -or $remaining.Count -ne 0) { $result = 1 }
        }
        if ($result -eq 0) { Write-Output '검증 통과: 전용 컨테이너·볼륨·네트워크 정리 완료' }
    }
    # 비어 있는 env 파일만 삭제하며 임의로 계산한 재귀 경로를 정리하지 않는다.
    if (Test-Path -LiteralPath $emptyEnv) { Remove-Item -LiteralPath $emptyEnv -Force }
    foreach ($name in $environmentNames) {
        if ($savedEnvironment.ContainsKey($name)) {
            [Environment]::SetEnvironmentVariable($name, $savedEnvironment[$name], 'Process')
        }
    }
    $password = $null
}
exit $result
