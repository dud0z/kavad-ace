param([switch]$InfrastructureOnly, [switch]$WorkerRestartOnly)
# 임의 이름의 Linux Compose 프로젝트만 생성하고 finally에서 해당 자원을 정리한다.
$ErrorActionPreference = 'Stop'
if ($InfrastructureOnly -and $WorkerRestartOnly) { throw '검증 단계 전용 옵션은 하나만 지정할 수 있습니다.' }
$composeFile = Join-Path $PSScriptRoot 'compose.execution.yaml'
$projectSuffix = [Convert]::ToHexString([System.Security.Cryptography.RandomNumberGenerator]::GetBytes(12)).ToLowerInvariant()
$projectName = "kavad_execution_verify_$projectSuffix"
$emptyEnv = Join-Path $PSScriptRoot ".execution-verify-$projectSuffix.env"
$password = [Convert]::ToHexString([System.Security.Cryptography.RandomNumberGenerator]::GetBytes(32)).ToLowerInvariant()
$environmentNames = @('COMPOSE_FILE', 'COMPOSE_PROJECT_NAME', 'COMPOSE_ENV_FILES', 'COMPOSE_PROFILES',
    'COMPOSE_PATH_SEPARATOR', 'COMPOSE_DISABLE_ENV_FILE', 'KAVAD_EXECUTION_VERIFY_PASSWORD', 'KAVAD_EXECUTION_VERIFY_DATABASE', 'KAVAD_RUNTIME_PASSWORD')
$savedEnvironment = @{}
$ownedProject = $false
$pausedPostgres = $null
$result = 0

function Invoke-ExecutionCompose {
    & docker @script:composeArguments @args
    if ($LASTEXITCODE -ne 0) { throw "격리 Compose 명령이 실패했습니다: $($args[0])" }
}

function Get-OwnedWorkerState {
    $workerIds = @(& docker @script:composeArguments ps --all --quiet worker)
    if ($LASTEXITCODE -ne 0 -or $workerIds.Count -ne 1) { throw '이 프로젝트의 단일 워커 컨테이너를 확인할 수 없습니다.' }
    $workerId = $workerIds[0]
    $workerProject = & docker container inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' $workerId
    $workerService = & docker container inspect --format '{{index .Config.Labels "com.docker.compose.service"}}' $workerId
    if ($LASTEXITCODE -ne 0 -or $workerProject -cne $script:projectName -or $workerService -cne 'worker') {
        throw '이 프로젝트 소유 워커가 아니므로 중단·재시작을 거부합니다.'
    }
    $workerState = (& docker container inspect --format '{{json .State}}' $workerId) | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0) { throw '소유 워커의 Docker 상태를 조회하지 못했습니다.' }
    return [pscustomobject]@{ Id = $workerId; State = $workerState }
}

try {
    foreach ($name in $environmentNames) {
        $savedEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $null, 'Process')
    }
    $env:COMPOSE_DISABLE_ENV_FILE = '1'
    $env:KAVAD_EXECUTION_VERIFY_PASSWORD = $password
    $env:KAVAD_EXECUTION_VERIFY_DATABASE = "kavad_execution_check_$projectSuffix"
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
    foreach ($image in @('kavad-resource-tests:d', 'kavad-resource-frontend:d', 'postgres:17-bookworm', 'redis:7-alpine')) {
        $imageId = & docker image inspect --format '{{.Id}}' $image
        if ($LASTEXITCODE -ne 0) { throw "검증 이미지가 준비되지 않았습니다: $image" }
        Write-Output "검증 이미지: $image $imageId"
    }
    Write-Output "격리 prefork 실행 검증 프로젝트: $projectName"
    Invoke-ExecutionCompose config --quiet
    Invoke-ExecutionCompose up --detach --wait --wait-timeout 120 api worker frontend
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
    Invoke-ExecutionCompose exec --no-TTY frontend nginx -t
    if (-not $InfrastructureOnly -and -not $WorkerRestartOnly) {
    Invoke-ExecutionCompose run --rm --no-deps verify python -m scripts.verify_execution_http --normal
    Invoke-ExecutionCompose exec --no-TTY worker python -m scripts.verify_execution_http --assert-stopped normal
    Invoke-ExecutionCompose run --rm --no-deps verify python -m scripts.verify_execution_http --budgets
    Invoke-ExecutionCompose exec --no-TTY worker python -m scripts.verify_execution_http --assert-stopped budgets
    foreach ($phase in @('supervisor', 'child')) {
        Invoke-ExecutionCompose run --rm --no-deps verify python -m scripts.verify_execution_http --prepare $phase
        Invoke-ExecutionCompose exec --no-TTY worker python -m scripts.verify_execution_http --kill $phase
        Invoke-ExecutionCompose run --rm --no-deps verify python -m scripts.verify_execution_http --check $phase
        Invoke-ExecutionCompose exec --no-TTY worker python -m scripts.verify_execution_http --assert-stopped $phase
    }
    }
    if (-not $InfrastructureOnly) {
        # 미확인 예약을 보존한 채 새 작업 1개가 실행되도록 DB pause보다 먼저 워커를 재시작한다.
        Invoke-ExecutionCompose run --rm --no-deps verify python -m scripts.verify_execution_http --prepare worker
        $workerBefore = Get-OwnedWorkerState
        if (-not $workerBefore.State.Running -or $workerBefore.State.Pid -le 0) { throw '중단할 소유 워커가 실행 중이 아닙니다.' }
        Invoke-ExecutionCompose kill --signal SIGKILL worker
        $workerKilled = Get-OwnedWorkerState
        if ($workerKilled.State.Running -or $workerKilled.State.ExitCode -ne 137 -or $workerKilled.State.OOMKilled) {
            throw '소유 워커의 SIGKILL 종료 상태를 확인하지 못했습니다.'
        }
        Write-Output (([ordered]@{ passed = 'Docker 관측: 소유 워커 컨테이너 SIGKILL 종료';
            source = 'docker'; project = $projectName; container_id = $workerKilled.Id;
            exit_code = $workerKilled.State.ExitCode; application_termination_confirmed = $false }) | ConvertTo-Json -Compress)
        # Docker 컨테이너 ID와 시작 시각으로 이전 실행과 구별한다. PID와 namespace 번호는 재사용될 수 있다.
        Invoke-ExecutionCompose up --detach --wait --wait-timeout 90 --no-deps --force-recreate worker
        $workerAfter = Get-OwnedWorkerState
        if (-not $workerAfter.State.Running -or $workerAfter.State.Pid -le 0 -or
            $workerAfter.Id -eq $workerBefore.Id -or $workerAfter.State.StartedAt -eq $workerBefore.State.StartedAt) {
            throw '소유 워커 컨테이너의 새로운 시작을 확인하지 못했습니다.'
        }
        Write-Output (([ordered]@{ passed = 'Docker 관측: 소유 워커 컨테이너 재시작'; source = 'docker';
            project = $projectName; old_container_id = $workerBefore.Id; new_container_id = $workerAfter.Id;
            old_started_at = $workerBefore.State.StartedAt; new_started_at = $workerAfter.State.StartedAt;
            old_host_pid = $workerBefore.State.Pid; new_host_pid = $workerAfter.State.Pid }) | ConvertTo-Json -Compress)
        # 재시작 뒤 PID 조회로 옛 PID 부재를 증명하지 않고 앱의 UNVERIFIED 보존을 확인한다.
        Invoke-ExecutionCompose run --rm --no-deps verify python -m scripts.verify_execution_http --check worker
    }
    if (-not $InfrastructureOnly -and -not $WorkerRestartOnly) {
    Invoke-ExecutionCompose run --rm --no-deps verify python -m scripts.verify_execution_http --prepare database
    $postgresId = (& docker @script:composeArguments ps --quiet postgres).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $postgresId) { throw '이 프로젝트의 PostgreSQL 컨테이너를 확인할 수 없습니다.' }
    $postgresProject = & docker container inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' $postgresId
    $postgresService = & docker container inspect --format '{{index .Config.Labels "com.docker.compose.service"}}' $postgresId
    if ($LASTEXITCODE -ne 0 -or $postgresProject -cne $projectName -or $postgresService -cne 'postgres') {
        throw '이 프로젝트 소유 PostgreSQL이 아니므로 정지를 거부합니다.'
    }
    & docker pause $postgresId
    if ($LASTEXITCODE -ne 0) { throw '격리 PostgreSQL 일시 정지를 완료하지 못했습니다.' }
    $pausedPostgres = $postgresId
    try {
        # DB 접근 없이 워커의 같은 PID 네임스페이스에서 로컬 watchdog 종료를 확인한다.
        Invoke-ExecutionCompose exec --no-TTY worker python -m scripts.verify_execution_http --assert-stopped database
    } finally {
        & docker unpause $pausedPostgres
        if ($LASTEXITCODE -ne 0) { throw '격리 PostgreSQL 일시 정지를 해제하지 못했습니다.' }
        $pausedPostgres = $null
    }
    Invoke-ExecutionCompose run --rm --no-deps verify python -m scripts.verify_execution_http --check database
    }
    if (-not $WorkerRestartOnly) {
    # 동일 검증 클러스터에서만 기존 인프라 CLI의 별도 임시 DB·큐 호환성을 검사한다.
    $env:KAVAD_RUNTIME_PASSWORD = $password
    Invoke-ExecutionCompose run --rm --no-deps --env KAVAD_RUNTIME_PASSWORD --env 'KAVAD_VERIFY_SCOPE=' initialize python -m scripts.verify_infrastructure
    }
} catch {
    $result = 1
    Write-Error -Message $_.Exception.Message -ErrorAction Continue
    if ($ownedProject) {
        # 실패 시에도 이 프로젝트의 상태만 확인하고 이어서 정리한다.
        & docker @script:composeArguments logs --no-color --tail 50 worker
        & docker @script:composeArguments logs --no-color --tail 10 api
        & docker @script:composeArguments exec --no-TTY postgres psql -U kavad_execution_owner -d $env:KAVAD_EXECUTION_VERIFY_DATABASE --command 'SELECT id,job_type,status,worker,error_class FROM job; SELECT state,wait_event_type,wait_event,left(query,160) FROM pg_stat_activity WHERE datname=current_database();'
    }
} finally {
    if ($pausedPostgres) { & docker unpause $pausedPostgres }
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
