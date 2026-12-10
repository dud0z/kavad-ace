param(
    [ValidatePattern('^[a-z0-9][a-z0-9_-]*$')][string]$ProjectName = 'kavad',
    [string]$OutputDirectory = ''
)
# API·워커의 기존 실행 상태를 보존하며 DB와 파일을 같은 시점에 백업한다.
. (Join-Path $PSScriptRoot 'backup_common.ps1')
$stack = Get-KavadStack $ProjectName
foreach ($service in @('postgres', 'api', 'worker')) {
    if (!$stack.ContainsKey($service)) { throw '백업할 PostgreSQL·API·워커 컨테이너가 모두 필요합니다.' }
}
if (!$stack.postgres.state.Running) { throw 'PostgreSQL이 실행 중이어야 합니다.' }
$pg = $stack.postgres.id
$activeSql = "SELECT (SELECT count(*) FROM job WHERE status IN ('QUEUED','RUNNING','CANCEL_REQUESTED')) + (SELECT count(*) FROM job_execution WHERE state <> 'EXITED') + (SELECT count(*) FROM upload_file WHERE validation_status IS DISTINCT FROM 'DISCARDED' AND (coalesce(sha256,'')='' OR validation_report_json->'transfer'->>'state' IN ('RECEIVING','SEALED')));"
if ((Invoke-KavadSql $pg $activeSql) -ne '0') { throw '진행·종료 확인 대기 작업 또는 미완료 업로드가 있습니다. 실제 종료를 확인하고 업로드는 완료·폐기한 뒤 백업하세요.' }
$volume = Get-KavadStorage $stack.api
if ((Get-KavadStorage $stack.worker) -ne $volume) { throw 'API와 워커의 파일 저장소가 다릅니다.' }
$writers = @($stack.api, $stack.worker)
$runningIds = @($writers | Where-Object { $_.state.Running } | ForEach-Object { $_.id })
$modeFormat = '{{range .Config.Env}}{{if eq . "ADAPTER_MODE=real"}}real{{end}}{{if eq . "ADAPTER_MODE=mock"}}mock{{end}}{{end}}'
$mode = Invoke-KavadDocker @('inspect', '--format', $modeFormat, $stack.api.id) '실행 모드 확인'
if ($mode -notin @('real', 'mock')) { throw '지원하는 API 실행 모드를 확인할 수 없습니다.' }
$allIds = Invoke-KavadDocker @('ps', '-q', '--no-trunc')
foreach ($id in ($allIds -split '\s+' | Where-Object { $_ -and $_ -notin $runningIds })) {
    $other = Get-KavadContainer $id
    if ($other.mounts | Where-Object { $_.Type -eq 'volume' -and $_.Name -eq $volume -and $_.RW }) {
        throw '같은 저장소에 쓰는 다른 컨테이너가 실행 중입니다.'
    }
}
$token = [Guid]::NewGuid().ToString('N')
if (!$OutputDirectory) { $OutputDirectory = Join-Path $KavadRepoRoot "backup/$ProjectName-$([DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss'))-$($token.Substring(0,8))" }
$OutputDirectory = [IO.Path]::GetFullPath($OutputDirectory)
if (Test-Path -LiteralPath $OutputDirectory) { throw '백업 폴더가 이미 있습니다. 덮어쓰지 않도록 새 경로를 사용하세요.' }
New-Item -ItemType Directory -Path $OutputDirectory | Out-Null
$gate = $null
$gateErrors = $null
$dumpPath = "/tmp/kavad-backup-$token.dump"
try {
    if ($stack.api.state.Running) { Invoke-KavadDocker @('stop', '--time', '30', $stack.api.id) 'API 일시 정지' | Out-Null }
    # 진행 중인 제출 요청이 종료된 뒤 다시 확인하고, 작업이 있으면 워커는 멈추지 않는다.
    if ((Invoke-KavadSql $pg $activeSql) -ne '0') { throw '백업 준비 중 새 작업 또는 종료 확인 대기 실행이 발견됐습니다. 실제 종료 확인 후 다시 백업하세요.' }
    if ($stack.worker.state.Running) { Invoke-KavadDocker @('stop', '--time', '120', $stack.worker.id) '워커 일시 정지' | Out-Null }
    $start = [Diagnostics.ProcessStartInfo]::new('docker')
    $start.UseShellExecute = $false
    $start.RedirectStandardInput = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.StandardInputEncoding = [Text.UTF8Encoding]::new($false)
    $start.StandardOutputEncoding = [Text.UTF8Encoding]::new($false)
    foreach ($argument in @('exec', '-i', '--env', 'PGCLIENTENCODING=UTF8', $pg, 'sh', '-c', 'exec psql --username="$POSTGRES_USER" --dbname="$POSTGRES_DB" -XqAt -v ON_ERROR_STOP=1')) { $start.ArgumentList.Add($argument) }
    $gate = [Diagnostics.Process]::Start($start)
    $gateErrors = $gate.StandardError.ReadToEndAsync()
    $gate.StandardInput.WriteLine((Get-Content -LiteralPath (Join-Path $PSScriptRoot 'backup_snapshot.sql') -Raw))
    $gate.StandardInput.Flush()
    $snapshot = $null
    $metadata = $null
    for ($index = 0; $index -lt 10 -and !$metadata; $index++) {
        $lineTask = $gate.StandardOutput.ReadLineAsync()
        if (!$lineTask.Wait(30000)) { throw 'DB 백업 잠금·스냅샷 확인 시간이 초과됐습니다.' }
        $line = $lineTask.Result
        if ($null -eq $line) {
            [IO.File]::WriteAllText((Join-Path $OutputDirectory 'db-error.log'), $gateErrors.GetAwaiter().GetResult())
            throw 'DB 백업 잠금 실패. 백업 폴더의 db-error.log와 실행 중인 작업 상태를 확인하세요.'
        }
        if ($line.StartsWith('SNAPSHOT:')) { $snapshot = $line.Substring(9) }
        if ($line.StartsWith('METADATA:')) { $metadata = $line.Substring(9) | ConvertFrom-Json -AsHashtable }
    }
    if (!$metadata -or $snapshot -notmatch '^[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+$') { throw 'DB 백업 스냅샷 응답이 잘못됐습니다.' }
    $metadata['format'] = 'kavad-stack-backup/v1'
    $metadata['storage_root'] = '/app/storage'
    $metadata['source_project'] = $ProjectName
    $metadata['created_at_utc'] = [DateTime]::UtcNow.ToString('o')
    $metadata['adapter_mode'] = $mode
    $metadata['backend_image_id'] = $stack.api.image
    $metadata | ConvertTo-Json -Depth 16 | Set-Content -LiteralPath (Join-Path $OutputDirectory 'metadata.json') -Encoding utf8NoBOM
    Invoke-KavadDocker @('exec', $pg, 'sh', '-c', 'pg_dump --username="$POSTGRES_USER" --format=custom --no-owner --no-privileges --snapshot="$1" --file="$2" "$POSTGRES_DB"', 'sh', $snapshot, $dumpPath) 'DB 덤프' | Out-Null
    Invoke-KavadDocker @('cp', "${pg}:$dumpPath", (Join-Path $OutputDirectory 'database.dump')) 'DB 백업 복사' | Out-Null
    Invoke-KavadBundle 'pack' $OutputDirectory $stack.api.image $volume | Out-Null
} finally {
    try {
        if ($gate) {
            if (!$gate.HasExited) { $gate.StandardInput.Close(); if (!$gate.WaitForExit(5000)) { $gate.Kill($true); $gate.WaitForExit() } }
            $gate.Dispose()
        }
        Invoke-KavadDocker @('exec', $pg, 'rm', '-f', '--', $dumpPath) '임시 DB 덤프 정리' | Out-Null
    } finally {
        if ($runningIds.Count) { Invoke-KavadDocker (@('start') + $runningIds) 'API·워커 실행 상태 복원' | Out-Null }
    }
}
Write-Output "백업 완료: $OutputDirectory"
