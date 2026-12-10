# 기존 mockup-test의 전용 DB·볼륨을 검증하고 공개 데이터셋만 추가한다.
param([string]$OwnerUsername = 'uiadmin')
$ErrorActionPreference = 'Stop'
$workspacePath = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$projectName = 'kavad-mockup-test'
$apiName = "$projectName-api-1"
$names = @($apiName, "$projectName-postgres-1", "$projectName-worker-1")
$raw = & docker inspect @names
if ($LASTEXITCODE -ne 0) { throw 'mockup-test 컨테이너를 찾을 수 없습니다. 먼저 전용 Compose 프로젝트를 시작하세요.' }
$containers = $raw | ConvertFrom-Json
foreach ($container in $containers) {
    if ($container.Config.Labels.'com.docker.compose.project' -cne $projectName -or -not $container.State.Running) {
        throw '실행 중인 mockup-test 전용 컨테이너만 지원합니다.'
    }
    $networks = @($container.NetworkSettings.Networks.PSObject.Properties.Name)
    if ($networks.Count -ne 1 -or $networks[0] -cne "${projectName}_default") {
        throw '다른 프로젝트와 연결된 네트워크에서는 적재하지 않습니다.'
    }
    $mountPath = if ($container.Config.Labels.'com.docker.compose.service' -eq 'postgres') { '/var/lib/postgresql/data' } else { '/app/storage' }
    $expectedVolume = if ($mountPath -eq '/app/storage') { "${projectName}_kavad-storage" } else { "${projectName}_kavad-postgres" }
    $mount = @($container.Mounts | Where-Object Destination -eq $mountPath)
    if ($mount.Count -ne 1 -or $mount[0].Type -cne 'volume' -or $mount[0].Name -cne $expectedVolume) {
        throw 'mockup-test 전용 DB·저장소 볼륨이 아닙니다. 기존 환경은 변경하지 않았습니다.'
    }
}
$api = $containers | Where-Object Name -eq "/$apiName"
$apiEnvironment = @{}
foreach ($item in $api.Config.Env) {
    $parts = $item.Split('=', 2)
    $apiEnvironment[$parts[0]] = $parts[1]
}
if ($apiEnvironment.ADAPTER_MODE -cne 'mock' -or $apiEnvironment.PGHOST -cne 'postgres' -or $apiEnvironment.DATABASE_URL) {
    throw '외부 DB 주소가 없는 mock mockup-test 환경에서만 적재할 수 있습니다.'
}
$database = $containers | Where-Object { $_.Config.Labels.'com.docker.compose.service' -eq 'postgres' }
$databaseName = @($database.Config.Env | Where-Object { $_.StartsWith('POSTGRES_DB=') })[0].Substring(12)
if ($apiEnvironment.PGDATABASE -cne $databaseName) { throw 'API와 전용 PostgreSQL의 DB 이름이 다릅니다.' }
$bundlePath = Join-Path $workspacePath 'mockup-test/.'
& docker cp $bundlePath "${apiName}:/tmp/kavad-mockup-test"
if ($LASTEXITCODE -ne 0) { throw 'mockup-test 전용 데이터 복사에 실패했습니다.' }
& docker exec --env "KAVAD_MOCKUP_TEST_PROJECT=$projectName" --workdir /app/backend $apiName python /tmp/kavad-mockup-test/seed.py --owner $OwnerUsername
if ($LASTEXITCODE -ne 0) { throw '공개 데이터 적재에 실패했습니다. 위 오류를 확인하세요.' }
& docker exec --env "KAVAD_MOCKUP_TEST_PROJECT=$projectName" --workdir /app/backend $apiName python /tmp/kavad-mockup-test/verify.py
if ($LASTEXITCODE -ne 0) { throw '적재 데이터의 조회·파일 무결성 검증에 실패했습니다.' }
& docker exec --env "KAVAD_MOCKUP_TEST_PROJECT=$projectName" --workdir /app/backend $apiName python /tmp/kavad-mockup-test/seed_predictions.py --owner $OwnerUsername
if ($LASTEXITCODE -ne 0) { throw '공개 예측 결과 적재에 실패했습니다.' }
& docker exec --env "KAVAD_MOCKUP_TEST_PROJECT=$projectName" --workdir /app/backend $apiName python /tmp/kavad-mockup-test/verify_predictions.py
if ($LASTEXITCODE -ne 0) { throw '공개 예측 결과의 조회·좌표·파일 검증에 실패했습니다.' }
Write-Output '공개 데이터 준비 완료: http://localhost:5180/work 에서 [목업 테스트 전용] 프로젝트를 선택하세요. 7LKH 프로젝트는 Step 3·4 결과를 제공합니다.'
