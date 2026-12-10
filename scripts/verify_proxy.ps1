param([string]$Image = 'nginx:stable-alpine')

$ErrorActionPreference = 'Stop'
$workspaceRoot = Split-Path $PSScriptRoot -Parent
$projectName = 'kavad-proxy-test-' + [Guid]::NewGuid().ToString('N').Substring(0, 8)
$testDirectory = Join-Path $workspaceRoot "antigravity/frontend/.pytest_cache/$projectName"
New-Item -ItemType Directory -Force -Path $testDirectory | Out-Null
$frontendConfig = (Join-Path $workspaceRoot 'antigravity/frontend/nginx.conf').Replace('\', '/')
$beforeConfig = (Join-Path $testDirectory 'before.conf').Replace('\', '/')
$afterConfig = (Join-Path $testDirectory 'after.conf').Replace('\', '/')
$baseFile = Join-Path $testDirectory 'compose.yaml'
$changeFile = Join-Path $testDirectory 'change.yaml'

# 별도 네트워크에서 일반 JSON 응답만 검증한다. 프로젝트 DB·파일·워커를 사용하지 않는다.
$networkIds = @(docker network ls -q)
if ($LASTEXITCODE -ne 0) { throw 'Docker 네트워크 조회 실패' }
$networks = docker network inspect @networkIds | ConvertFrom-Json
$subnets = @($networks | ForEach-Object { $_.IPAM.Config | ForEach-Object { $_.Subnet } })
$prefix = @(31, 30, 29, 28 | Where-Object { $candidate = "172.$_."; -not ($subnets | Where-Object { $_ -like "$candidate*" }) } | Select-Object -First 1)
if (!$prefix.Count) { throw '검증용 사설 네트워크 범위를 찾을 수 없습니다.' }
$address = "172.$($prefix[0]).245"

foreach ($phase in @(1, 2)) {
    $configuration = 'server { listen 8000; location /api/ { default_type application/json; return 200 ''{"phase":' + $phase + ',"uri":"$request_uri"}''; } }'
    $target = if ($phase -eq 1) { $beforeConfig } else { $afterConfig }
    Set-Content -LiteralPath $target -Value $configuration -Encoding utf8NoBOM
}
@"
services:
  api:
    image: $Image
    volumes: ["${beforeConfig}:/etc/nginx/conf.d/default.conf:ro"]
    networks:
      default:
        ipv4_address: $address.10
  frontend:
    image: $Image
    ports: ["127.0.0.1::80"]
    volumes: ["${frontendConfig}:/etc/nginx/conf.d/default.conf:ro"]
networks:
  default:
    ipam:
      config:
        - subnet: $address.0/24
"@ | Set-Content -LiteralPath $baseFile -Encoding utf8NoBOM
@"
services:
  api:
    volumes: ["${afterConfig}:/etc/nginx/conf.d/default.conf:ro"]
    networks:
      default:
        ipv4_address: $address.11
"@ | Set-Content -LiteralPath $changeFile -Encoding utf8NoBOM

function Wait-Reply([string]$Url, [int]$Phase) {
    $deadline = [DateTime]::UtcNow.AddSeconds(25)
    do {
        try {
            $reply = Invoke-RestMethod -Uri $Url -TimeoutSec 6
            if ($reply.phase -eq $Phase) { return $reply }
        } catch { }
        Start-Sleep -Milliseconds 300
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "프록시 응답 확인 실패: 단계 $Phase"
}

try {
    docker compose -p $projectName -f $baseFile up -d
    if ($LASTEXITCODE -ne 0) { throw '프록시 검증 컨테이너 실행 실패' }
    $frontendId = docker compose -p $projectName -f $baseFile ps -q frontend
    $frontendBefore = (docker inspect $frontendId | ConvertFrom-Json)[0]
    $port = $frontendBefore.NetworkSettings.Ports.'80/tcp'[0].HostPort
    $uri = '/api/check?offset=7&note=demo%20text'
    $url = "http://127.0.0.1:$port$uri"
    $before = Wait-Reply $url 1

    docker compose -p $projectName -f $baseFile -f $changeFile up --force-recreate --no-deps -d api
    if ($LASTEXITCODE -ne 0) { throw '검증 API 주소 변경 실패' }
    $after = Wait-Reply $url 2
    $frontendAfterId = docker compose -p $projectName -f $baseFile -f $changeFile ps -q frontend
    if ($frontendId -ne $frontendAfterId -or $before.uri -ne $uri -or $after.uri -ne $uri) {
        throw '프론트 유지 또는 URL·쿼리 문자열 보존 검증 실패'
    }
    $evidence = [ordered]@{
        api_before = "$address.10"
        api_after = "$address.11"
        frontend_unchanged = $true
        before_phase = $before.phase
        after_phase = $after.phase
        request_uri = $after.uri
    }
    $evidence | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $testDirectory 'result.json') -Encoding utf8NoBOM
    $evidence | ConvertTo-Json
} finally {
    # 이 실행에서 만든 컨테이너·네트워크만 정리한다. 데이터 볼륨은 생성하지 않는다.
    docker compose -p $projectName -f $baseFile -f $changeFile down
    if ($LASTEXITCODE -ne 0) { Write-Warning '검증 컨테이너 정리 상태를 확인해주세요.' }
}
