# PowerShell 7 공통 처리. 자격 증명과 DB·파일 내용은 화면에 출력하지 않는다.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$KavadRepoRoot = Split-Path $PSScriptRoot -Parent
$KavadBundleTool = Join-Path $KavadRepoRoot 'antigravity/backend/scripts/backup_bundle.py'

function Invoke-KavadDocker([string[]]$DockerArgs, [string]$Context = 'Docker 처리') {
    $result = & docker @DockerArgs 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) { throw "$Context 실패. Docker와 대상 서비스 상태를 확인하세요." }
    return $result.Trim()
}

function Get-KavadContainer([string]$Id) {
    $format = '{"id":{{json .Id}},"image":{{json .Image}},"state":{{json .State}},"mounts":{{json .Mounts}},"service":{{json (index .Config.Labels "com.docker.compose.service")}}}'
    return (Invoke-KavadDocker @('inspect', '--format', $format, $Id) '컨테이너 확인' | ConvertFrom-Json)
}

function Get-KavadStack([string]$Project) {
    $ids = Invoke-KavadDocker @('ps', '-aq', '--filter', "label=com.docker.compose.project=$Project")
    $result = @{}
    foreach ($id in ($ids -split '\s+' | Where-Object { $_ })) {
        $entry = Get-KavadContainer $id
        if ($result.ContainsKey($entry.service)) { throw '서비스 복제본이 여러 개 있는 구성은 지원하지 않습니다.' }
        $result[$entry.service] = $entry
    }
    return $result
}

function Get-KavadStorage($Container) {
    $mount = @($Container.mounts | Where-Object { $_.Destination -eq '/app/storage' -and $_.Type -eq 'volume' })
    if ($mount.Count -ne 1) { throw 'Compose 산출물 볼륨을 찾을 수 없습니다.' }
    return $mount[0].Name
}

function Invoke-KavadSql([string]$Container, [string]$Sql) {
    $reply = $Sql | & docker exec -i --env PGCLIENTENCODING=UTF8 $Container sh -c 'exec psql --username="$POSTGRES_USER" --dbname="$POSTGRES_DB" -XqAt -v ON_ERROR_STOP=1' 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) { throw 'DB 상태 확인 실패. 백업·복구 조건을 확인하세요.' }
    return $reply.Trim()
}

function Invoke-KavadBundle([string]$Action, [string]$Directory, [string]$Image, [string]$Volume = '') {
    if ($Directory.Contains(',') -or $KavadBundleTool.Contains(',')) { throw '쉼표가 있는 백업 경로는 지원하지 않습니다.' }
    $access = if ($Action -eq 'pack') { '' } else { ',readonly' }
    $arguments = @('run', '--rm', '--network', 'none', '--entrypoint', 'python',
        '--mount', "type=bind,source=$Directory,target=/backup$access",
        '--mount', "type=bind,source=$KavadBundleTool,target=/tool.py,readonly")
    if ($Volume) {
        $readOnly = if ($Action -eq 'pack') { ',readonly' } else { '' }
        $arguments += @('--mount', "type=volume,source=$Volume,target=/storage$readOnly")
    }
    $arguments += @($Image, '/tool.py', $Action, '/backup')
    if ($Volume) { $arguments += @('--storage', '/storage') }
    return Invoke-KavadDocker $arguments '백업 체크섬·파일 경로 검증'
}

function Assert-KavadNewProject([string]$Project) {
    if ($Project -notmatch '^kavad-restore-[a-z0-9][a-z0-9-]{0,48}$') { throw '복구 프로젝트 이름은 kavad-restore-로 시작하는 소문자·숫자·하이픈이어야 합니다.' }
    Assert-KavadUnusedProject $Project
}

function Assert-KavadUnusedProject([string]$Project) {
    foreach ($kind in @('container', 'volume', 'network')) {
        $listing = @($kind, 'ls', '-q')
        if ($kind -eq 'container') { $listing += '-a' }
        $items = Invoke-KavadDocker ($listing + @('--filter', "label=com.docker.compose.project=$Project"))
        if ($items) { throw '기존 Compose 프로젝트에는 복구할 수 없습니다. 새 이름을 사용하세요.' }
    }
    foreach ($name in @('kavad-postgres', 'kavad-redis', 'kavad-storage')) {
        if (Invoke-KavadDocker @('volume', 'ls', '-q', '--filter', "name=^${Project}_${name}$")) { throw '복구 이름과 겹치는 기존 볼륨이 있습니다.' }
    }
    if (Invoke-KavadDocker @('network', 'ls', '-q', '--filter', "name=^${Project}_default$")) { throw '복구 이름과 겹치는 기존 네트워크가 있습니다.' }
}

function Assert-KavadCounts($Expected, $Actual) {
    $expectedKeys = @($Expected.PSObject.Properties.Name | Sort-Object)
    $actualKeys = @($Actual.PSObject.Properties.Name | Sort-Object)
    if (($expectedKeys -join '|') -ne ($actualKeys -join '|')) { throw '복구 DB의 테이블 목록이 백업과 다릅니다.' }
    foreach ($key in $expectedKeys) {
        if ($Expected.$key -ne $Actual.$key) { throw '복구 DB의 행 수가 백업과 다릅니다.' }
    }
}
