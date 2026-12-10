#Requires -Version 7.0
# Docker 명령 경계를 대체하여 장치별 실행과 실패 시 서비스 미변경을 검증한다. 실제 GPU 검사가 아니다.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$startScript = Join-Path (Split-Path $PSScriptRoot -Parent) 'start_stack.ps1'
$testEnv = [IO.Path]::GetTempFileName()
$script:passed = 0
$global:kavadLauncherCalls = [Collections.Generic.List[object]]::new()
$global:kavadLauncherScenario = ''
$script:oldPlatform = [Environment]::GetEnvironmentVariable('RESOURCE_MD_AUTO_PLATFORM', 'Process')

function Assert-True([bool]$Condition, [string]$Message) {
    if (!$Condition) { throw "검증 실패: $Message" }
}

function docker {
    $a = @($args)
    $global:kavadLauncherCalls.Add(@{ Args = $a; Platform = $env:RESOURCE_MD_AUTO_PLATFORM })
    $global:LASTEXITCODE = 0
    if ($a[0] -eq 'info') {
        if ($global:kavadLauncherScenario -eq 'daemon-error') { $global:LASTEXITCODE = 1; return 'Docker 연결 실패' }
        if ($a[-1] -eq '{{.MemTotal}}') { return '34359738368' }
        return '"linux"'
    }
    if ($a[0] -eq 'image') {
        if ($global:kavadLauncherScenario -in @('pull-error', 'pull-success')) { $global:LASTEXITCODE = 1; return 'No such image' }
        return 'sha256:test'
    }
    if ($a[0] -eq 'pull') {
        if ($global:kavadLauncherScenario -eq 'pull-success') { return 'Download complete' }
        $global:LASTEXITCODE = 1; return '네트워크 오류'
    }
    if ($a[0] -eq 'rm') { return '' }
    if ($a[0] -eq 'run') {
        switch ($global:kavadLauncherScenario) {
            'no-gpu' { $global:LASTEXITCODE = 125; return 'could not select device driver "" with capabilities: [[gpu]]' }
            'driver-error' { $global:LASTEXITCODE = 125; return 'nvidia-container-cli: initialization error: WSL environment detected but no adapters were found' }
            'unknown-error' { $global:LASTEXITCODE = 125; return 'permission denied' }
            'invalid-output' { return '완료되었지만 장치 UUID 없음' }
            default { return 'GPU-12345678-1234-1234-1234-123456789abc, NVIDIA 검증 장치' }
        }
    }
    if ($a[0] -eq 'compose') {
        if ($a -contains 'version') { return '2.40.0' }
        if ($a -contains 'config') {
            if ($a -contains '--quiet') { return '' }
            return (@{ services = @{ api = @{ environment = @{ ADAPTER_MODE = 'mock' } }; worker = @{ mem_limit = 4294967296 } } } | ConvertTo-Json -Depth 8 -Compress)
        }
        if ($a -contains 'build') {
            if ($global:kavadLauncherScenario -eq 'build-error') { $global:LASTEXITCODE = 1 }
            return ''
        }
        if ($a -contains 'run') {
            if ($global:kavadLauncherScenario -eq 'cuda-error') { $global:LASTEXITCODE = 1; return 'CUDA Context 실패' }
            $known = if ($global:kavadLauncherScenario -eq 'nvml-error') { 'UNKNOWN' } else { 'KNOWN' }
            # 실제 Compose도 컨테이너 생성 안내를 stderr로 보낸다.
            Write-Error 'Container 검사 컨테이너 Created' -ErrorAction Continue
            return (@{ status = 'PASS'; cuda = @{ context_verified = $true }; nvml = @{ status = $known; devices = @(@{ uuid = 'GPU-test' }) } } | ConvertTo-Json -Depth 8 -Compress)
        }
        if ($a -contains 'up') { return '' }
    }
    throw ('예상하지 않은 Docker 명령: ' + ($a -join ' '))
}

function Run-Case([string]$Name, [string]$Device = 'Auto', [bool]$CheckOnly = $false, [bool]$Fails = $false) {
    $global:kavadLauncherScenario = $Name
    $global:kavadLauncherCalls.Clear()
    $env:RESOURCE_MD_AUTO_PLATFORM = '기존값'
    $failed = $false
    try {
        & $startScript -Device $Device -EnvFile $testEnv -CheckOnly:$CheckOnly -ProjectName 'kavad-launch-test' *> $null
    } catch { $failed = $true; $script:lastFailure = $_.Exception.Message }
    if ($failed -ne $Fails) { throw "검증 실패: $Name 실패 여부 (실제: $failed) $script:lastFailure" }
    Assert-True ($env:RESOURCE_MD_AUTO_PLATFORM -eq '기존값') "$Name 호출자 환경변수 복원"
    if ($Fails -or $CheckOnly) {
        Assert-True (@($global:kavadLauncherCalls | Where-Object { $_.Args -contains 'up' }).Count -eq 0) "$Name 기존 서비스 미변경"
    }
    $script:passed++
}

try {
    Run-Case 'no-gpu'
    $up = @($global:kavadLauncherCalls | Where-Object { $_.Args -contains 'up' })
    Assert-True ($up.Count -eq 1 -and $up[0].Platform -eq 'CPU') 'GPU 부재 시 CPU 실행'
    Assert-True (-not ($up[0].Args -match 'compose.gpu.yaml')) 'CPU 구성에 GPU 오버레이 없음'
    Assert-True (@($global:kavadLauncherCalls | Where-Object { $_.Args[0] -eq 'rm' }).Count -eq 1) '검사 컨테이너 정리'

    Run-Case 'gpu'
    $up = @($global:kavadLauncherCalls | Where-Object { $_.Args -contains 'up' })
    Assert-True ($up.Count -eq 1 -and $up[0].Platform -eq 'CUDA') 'GPU 환경에서 API·워커 자동 선택 CUDA'
    Assert-True ([bool]($up[0].Args -match 'compose.gpu.yaml')) 'GPU Compose 추가'
    $smoke = @($global:kavadLauncherCalls | Where-Object { $_.Args -contains '--require-cuda' })
    Assert-True ($smoke.Count -eq 1) '시작 전 실제 CUDA 검사 명령'
    Assert-True ($global:kavadLauncherCalls.IndexOf($smoke[0]) -lt $global:kavadLauncherCalls.IndexOf($up[0])) 'CUDA 검사 후 서비스 시작'

    Run-Case 'gpu' -Device CPU
    Assert-True (@($global:kavadLauncherCalls | Where-Object { $_.Args[0] -in @('run', 'image', 'pull') }).Count -eq 0) 'CPU 강제 선택 시 GPU 검사·다운로드 생략'
    Assert-True (@($global:kavadLauncherCalls | Where-Object { $_.Args -contains 'up' })[0].Platform -eq 'CPU') 'GPU PC에서도 CPU 강제 선택'

    Run-Case 'gpu' -CheckOnly $true
    Assert-True (@($global:kavadLauncherCalls | Where-Object { $_.Args -contains 'build' -or $_.Args -contains '--require-cuda' }).Count -eq 0) '감지 전용은 빌드·CUDA 계산 생략'
    Run-Case 'driver-error'
    Run-Case 'pull-success'
    Run-Case 'no-gpu' -Device GPU -Fails $true
    Run-Case 'unknown-error' -Fails $true
    Run-Case 'invalid-output' -Fails $true
    Run-Case 'pull-error' -Fails $true
    Run-Case 'daemon-error' -Fails $true
    Run-Case 'build-error' -Fails $true
    Run-Case 'cuda-error' -Fails $true
    Run-Case 'nvml-error' -Fails $true
    Assert-True (@($global:kavadLauncherCalls | Where-Object { $_.Args -contains 'build' }).Count -eq 1) 'CUDA 검사 실패 후 CPU 재빌드 없음'
    Write-Host "자동 장치 실행 회귀 $script:passed 개 시나리오 통과"
} finally {
    [Environment]::SetEnvironmentVariable('RESOURCE_MD_AUTO_PLATFORM', $script:oldPlatform, 'Process')
    Remove-Item -LiteralPath $testEnv -Force
}
