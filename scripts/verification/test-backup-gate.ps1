# Windows 개발 호스트의 모의 검증이다. 운영 Ubuntu/Docker 인수 결과를 대신하지 않는다.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$repoRoot = [IO.Path]::GetFullPath((Split-Path (Split-Path $PSScriptRoot -Parent) -Parent))
$cacheRoot = [IO.Path]::GetFullPath((Join-Path $repoRoot '.pytest_cache'))
$token = [Guid]::NewGuid().ToString('N')
$ownedRoot = [IO.Path]::GetFullPath((Join-Path $cacheRoot "backup_gate_$token"))
$source = Join-Path $repoRoot 'scripts/backup_stack.ps1'
$previousState = Get-Variable -Name KavadBackupGateHarness -Scope Global -ErrorAction SilentlyContinue
$createdRoot = $false

function Assert-Gate([bool]$Condition, [string]$Message) {
    if (!$Condition) { throw $Message }
}

try {
    $production = Get-Content -LiteralPath $source -Raw
    # 워커 중지 모의 함수가 실제 Process.Start 전에 반드시 호출되도록 방어한다.
    $workerStop = $production.IndexOf("Invoke-KavadDocker @('stop', '--time', '120', `$stack.worker.id)", [StringComparison]::Ordinal)
    $processStart = $production.IndexOf('[Diagnostics.Process]::Start', [StringComparison]::Ordinal)
    Assert-Gate ($workerStop -ge 0 -and $processStart -gt $workerStop) '실제 프로세스 생성 전에 차단할 워커 중지 경계를 찾지 못했습니다.'
    if (Test-Path -LiteralPath $cacheRoot) {
        Assert-Gate (!((Get-Item -LiteralPath $cacheRoot).Attributes -band [IO.FileAttributes]::ReparsePoint)) '재분석 지점인 임시 폴더에는 검증 파일을 만들지 않습니다.'
    }
    Assert-Gate (!(Test-Path -LiteralPath $ownedRoot)) '같은 이름의 임시 검증 폴더가 이미 있습니다.'
    $sandboxScripts = Join-Path $ownedRoot 'scripts'
    New-Item -ItemType Directory -Path $sandboxScripts | Out-Null
    $createdRoot = $true
    Copy-Item -LiteralPath $source -Destination (Join-Path $sandboxScripts 'backup_stack.ps1')
    @'
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$KavadRepoRoot = Split-Path $PSScriptRoot -Parent
function Get-KavadStack([string]$Project) {
    return @{
        postgres = @{ id = 'postgres-mock'; state = @{ Running = $true } }
        api = @{ id = 'api-mock'; image = 'mock-image'; state = @{ Running = $true } }
        worker = @{ id = 'worker-mock'; state = @{ Running = $true } }
    }
}
function Get-KavadStorage($Container) { return 'mock-storage' }
function Get-KavadContainer([string]$Id) { throw '예상하지 않은 컨테이너 조회입니다.' }
function Invoke-KavadBundle { throw '백업 파일 작성 경계까지 진행하면 안 됩니다.' }
function Invoke-KavadSql([string]$Container, [string]$Sql) {
    $state = $global:KavadBackupGateHarness
    $state.Sql.Add($Sql)
    if ($Sql -notmatch 'job_execution' -or $Sql -notmatch "state\s*<>\s*'EXITED'") {
        throw '사전 확인 SQL에서 종료 미확인 실행이 누락됐습니다.'
    }
    $index = $state.Sql.Count - 1
    if ($index -ge $state.Replies.Count) { throw '예상보다 많은 사전 DB 확인입니다.' }
    return $state.Replies[$index]
}
function Invoke-KavadDocker([string[]]$DockerArgs, [string]$Context = 'Docker 모의 처리') {
    $state = $global:KavadBackupGateHarness
    $state.Docker.Add(@{ arguments = @($DockerArgs); context = $Context })
    if ($DockerArgs[0] -eq 'stop' -and $DockerArgs[-1] -eq 'worker-mock') {
        $state.WorkerStops++
        throw '안전 차단: 실제 Docker 프로세스를 만들기 전에 검증을 중단합니다.'
    }
    if ($DockerArgs[0] -eq 'stop' -and $DockerArgs[-1] -eq 'api-mock') {
        $state.ApiStops++
        return 'api-mock'
    }
    if ($DockerArgs[0] -eq 'inspect') { return 'mock' }
    if ($DockerArgs[0] -eq 'ps') { return "api-mock`nworker-mock" }
    if ($DockerArgs[0] -eq 'start') {
        if ($DockerArgs -contains 'api-mock') { $state.ApiStarts++ }
        if ($DockerArgs -contains 'worker-mock') { $state.WorkerStarts++ }
        return ''
    }
    if ($DockerArgs[0] -eq 'exec' -and $DockerArgs[1] -eq 'postgres-mock' -and $DockerArgs[2] -eq 'rm') { return '' }
    throw "예상하지 않은 Docker 모의 호출입니다: $Context"
}
'@ | Set-Content -LiteralPath (Join-Path $sandboxScripts 'backup_common.ps1') -Encoding utf8NoBOM

    foreach ($scenario in @(
        @{ Name = 'first-check'; Replies = @('1'); ExpectedSql = 1; ApiStops = 0; ApiStarts = 0 },
        @{ Name = 'second-check'; Replies = @('0', '1'); ExpectedSql = 2; ApiStops = 1; ApiStarts = 1 }
    )) {
        $global:KavadBackupGateHarness = @{
            Replies = $scenario.Replies
            Sql = [Collections.Generic.List[string]]::new()
            Docker = [Collections.Generic.List[object]]::new()
            ApiStops = 0; WorkerStops = 0; ApiStarts = 0; WorkerStarts = 0
        }
        $output = Join-Path $ownedRoot $scenario.Name
        $failure = $null
        try {
            & (Join-Path $sandboxScripts 'backup_stack.ps1') -ProjectName 'mock-backup-gate' -OutputDirectory $output | Out-Null
        } catch { $failure = $_ }
        $state = $global:KavadBackupGateHarness
        Assert-Gate ($null -ne $failure) "$($scenario.Name): 거부돼야 하는 백업이 통과했습니다."
        Assert-Gate ($state.Sql.Count -eq $scenario.ExpectedSql) "$($scenario.Name): 사전 DB 확인 횟수가 다릅니다."
        Assert-Gate ($state.ApiStops -eq $scenario.ApiStops) "$($scenario.Name): API 중지 횟수가 다릅니다."
        Assert-Gate ($state.WorkerStops -eq 0) "$($scenario.Name): 워커 중지까지 진행했습니다."
        Assert-Gate ($state.ApiStarts -eq $scenario.ApiStarts) "$($scenario.Name): finally의 API 실행 상태 복원이 누락됐습니다."
        if ($scenario.Name -eq 'first-check') {
            Assert-Gate ($state.Docker.Count -eq 0) '첫 사전 확인 거부 전에 Docker 처리까지 진행했습니다.'
            Assert-Gate (!(Test-Path -LiteralPath $output)) '첫 사전 확인 거부 전에 백업 폴더를 만들었습니다.'
        } else {
            Assert-Gate ($state.Sql[0] -ceq $state.Sql[1]) '두 사전 확인이 서로 다른 SQL을 사용했습니다.'
            Assert-Gate ($state.WorkerStarts -eq 1) '기존에 실행 중인 워커의 복원 호출이 누락됐습니다.'
        }
        Write-Output "모의 검증 통과: $($scenario.Name), API 중지 $($state.ApiStops)회, 워커 중지 0회, API 복원 $($state.ApiStarts)회"
    }
    Write-Output 'Windows 개발 호스트 모의 검증 완료: 실제 Docker 호출 0회. 운영 Ubuntu 인수 검증은 별도로 수행해야 합니다.'
} finally {
    if ($previousState) {
        Set-Variable -Name KavadBackupGateHarness -Scope Global -Value $previousState.Value
    } else {
        Remove-Variable -Name KavadBackupGateHarness -Scope Global -ErrorAction SilentlyContinue
    }
    if ($createdRoot -and (Test-Path -LiteralPath $ownedRoot)) {
        $resolved = (Resolve-Path -LiteralPath $ownedRoot).ProviderPath
        $prefix = $cacheRoot.TrimEnd([IO.Path]::DirectorySeparatorChar, [IO.Path]::AltDirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar + 'backup_gate_'
        Assert-Gate ($resolved.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) -and
            [IO.Path]::GetFileName($resolved) -ceq "backup_gate_$token" -and
            !((Get-Item -LiteralPath $resolved).Attributes -band [IO.FileAttributes]::ReparsePoint)) '안전한 작업 소유 임시 경로를 확인하지 못해 재귀 정리를 거부합니다.'
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
}
