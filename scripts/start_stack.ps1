#Requires -Version 7.0
<#
.SYNOPSIS
Docker의 NVIDIA 사용 가능 여부에 따라 CPU 또는 GPU Compose 구성을 실행한다.
.EXAMPLE
pwsh -File scripts/start_stack.ps1
.EXAMPLE
pwsh -File scripts/start_stack.ps1 -Device CPU -CheckOnly
#>
[CmdletBinding()]
param(
    [ValidateSet('Auto', 'CPU', 'GPU')][string]$Device = 'Auto',
    [switch]$CheckOnly,
    [string]$EnvFile = '',
    [ValidatePattern('^[a-z0-9][a-z0-9_-]*$')][string]$ProjectName = ''
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
Set-StrictMode -Version Latest
$repoRoot = Split-Path $PSScriptRoot -Parent

function Invoke-DeviceDocker([string[]]$DockerArgs) {
    # Compose 진행 메시지(stderr)가 JSON(stdout)에 섞이지 않도록 분리한다.
    $errorFile = [IO.Path]::GetTempFileName()
    try {
        $output = (& docker @DockerArgs 2> $errorFile | Out-String).Trim()
        $code = $LASTEXITCODE
        $errorOutput = (Get-Content -LiteralPath $errorFile -Raw) ?? ''
        return @{ Code = $code; Output = $output; Error = $errorOutput.Trim() }
    } finally {
        Remove-Item -LiteralPath $errorFile -Force
    }
}

function Get-DeviceDocker([string[]]$DockerArgs, [string]$Context) {
    $reply = Invoke-DeviceDocker $DockerArgs
    if ($reply.Code -ne 0) { throw "$Context 실패: $($reply.Output)`n$($reply.Error)" }
    return $reply.Output
}

function Invoke-DeviceCompose([string[]]$DockerArgs, [string]$Context) {
    # 이미지 빌드·다운로드 진행을 실시간으로 표시한다.
    & docker @DockerArgs | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "$Context 실패. 위 Docker 오류를 확인하세요. CPU 구성으로 자동 재시도하지 않습니다." }
}

function Find-DockerGpu {
    # 현재 Docker context가 가리키는 호스트를 검사한다. 로컬 nvidia-smi 결과로 원격 호스트를 추정하지 않는다.
    $dockerfile = Get-Content -LiteralPath (Join-Path $repoRoot 'antigravity/backend/Dockerfile.gpu') -Raw
    $match = [regex]::Match($dockerfile, '(?m)^ARG CUDA_BASE_IMAGE=([^\r\n]+)')
    if (!$match.Success) { throw 'GPU Dockerfile에서 CUDA 검사 이미지 기본값을 찾지 못했습니다.' }
    $probeImage = $match.Groups[1].Value.Trim()
    $localImage = Invoke-DeviceDocker @('image', 'inspect', '--format', '{{.Id}}', $probeImage)
    if ($localImage.Code -ne 0) {
        Write-Host "NVIDIA 확인용 이미지가 없어 다운로드합니다: $probeImage"
        Invoke-DeviceCompose @('pull', $probeImage) 'GPU 확인 이미지 다운로드'
    }
    $probeName = 'kavad-gpu-probe-' + [Guid]::NewGuid().ToString('N')
    try {
        $probe = Invoke-DeviceDocker @('run', '--rm', '--name', $probeName, '--pull', 'never',
            '--network', 'none', '--gpus', 'all', '--env', 'NVIDIA_DRIVER_CAPABILITIES=compute,utility',
            '--entrypoint', 'nvidia-smi', $probeImage, '--query-gpu=uuid,name', '--format=csv,noheader')
    } finally {
        # 생성 단계에서 실패한 검사 컨테이너도 이번 호출의 고유 이름으로만 정리한다.
        $null = Invoke-DeviceDocker @('rm', '-f', $probeName)
    }
    $gpuLines = @($probe.Output -split '\r?\n' | Where-Object {
        $_ -match '^GPU-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12},'
    })
    if ($probe.Code -eq 0 -and $gpuLines.Count -gt 0) {
        return @{ Available = $true; Detail = $gpuLines -join [Environment]::NewLine }
    }
    # GPU 부재·전달·드라이버 오류만 CPU 선택 사유로 인정한다. 데몬·권한·네트워크 오류는 실패로 남긴다.
    $unavailable = '(?is)could not select device driver.*capabilities.*gpu|no devices were found|' +
        'no adapters were found|failed to initialize nvml|nvidia-container-cli:.*(?:initialization error|requirement error|driver error)|' +
        'nvidia-smi.*(?:not found|executable file not found)|nvidia-smi has failed'
    $detail = "$($probe.Output)`n$($probe.Error)".Trim()
    if ($detail -match $unavailable) {
        return @{ Available = $false; Detail = $detail }
    }
    throw "NVIDIA 사용 가능 여부를 판정하지 못했습니다. CPU로 자동 전환하지 않습니다.`n$detail"
}

if (!(Get-Command docker -ErrorAction SilentlyContinue)) { throw 'Docker CLI를 찾지 못했습니다. Docker Desktop 또는 Docker Engine을 설치하세요.' }
if (!$EnvFile) { $EnvFile = Join-Path $repoRoot '.env' }
if (!(Test-Path -LiteralPath $EnvFile -PathType Leaf)) { throw '환경 파일이 없습니다. .env.example과 배포 안내에 따라 .env를 먼저 준비하세요.' }
$EnvFile = (Resolve-Path -LiteralPath $EnvFile).Path
$composeArgs = @('compose', '--project-directory', $repoRoot, '--env-file', $EnvFile, '-f', (Join-Path $repoRoot 'compose.yaml'))
if ($ProjectName) { $composeArgs += @('--project-name', $ProjectName) }

$engine = Get-DeviceDocker @('info', '--format', '{{json .OSType}}') 'Docker 연결 확인' | ConvertFrom-Json
if ($engine -ne 'linux') { throw 'Linux 컨테이너가 필요합니다. Windows에서는 Docker Desktop의 WSL 2 엔진을 사용하세요.' }
$composeVersion = Get-DeviceDocker @('compose', 'version', '--short') 'Docker Compose 확인'
if ($composeVersion -notmatch '^v?(\d+)\.(\d+)' -or [version]"$($Matches[1]).$($Matches[2])" -lt [version]'2.30') {
    throw 'GPU 자동 실행에는 Docker Compose 2.30 이상이 필요합니다.'
}
# 필수 환경변수 누락을 이미지 다운로드보다 먼저 확인한다. config에는 비밀값이 있으므로 출력하지 않는다.
$null = Get-DeviceDocker ($composeArgs + @('config', '--quiet')) 'Compose 환경 확인'
$selected = 'CPU'
if ($Device -ne 'CPU') {
    Write-Host '현재 Docker 환경에서 NVIDIA 장치를 확인합니다.'
    $gpu = Find-DockerGpu
    if ($gpu.Available) {
        $selected = 'GPU'
        Write-Host "Docker에서 확인한 NVIDIA 장치:`n$($gpu.Detail)"
    } elseif ($Device -eq 'GPU') {
        throw "GPU를 요청했지만 Docker에서 NVIDIA를 사용할 수 없습니다. WSL 2·NVIDIA 드라이버·Container Toolkit을 확인하세요.`n$($gpu.Detail)"
    } else {
        Write-Warning "Docker에서 NVIDIA를 사용할 수 없어 CPU 구성을 선택합니다. 물리 GPU가 없는지, 드라이버·WSL 전달 문제인지는 별도 확인이 필요합니다.`n$($gpu.Detail)"
    }
}
if ($selected -eq 'GPU') { $composeArgs += @('-f', (Join-Path $repoRoot 'compose.gpu.yaml')) }
$platform = if ($selected -eq 'GPU') { 'CUDA' } else { 'CPU' }
$previousPlatform = [Environment]::GetEnvironmentVariable('RESOURCE_MD_AUTO_PLATFORM', 'Process')
try {
    # API의 작업 예약과 워커 실행이 같은 장치를 선택하도록 둘에 함께 적용한다. .env와 DB 정책은 보존한다.
    $env:RESOURCE_MD_AUTO_PLATFORM = $platform
    $config = Get-DeviceDocker ($composeArgs + @('config', '--format', 'json')) '선택한 Compose 구성 확인' | ConvertFrom-Json -AsHashtable
    Write-Host "선택: $selected / MD 자동 선택: $platform / 실행 모드: $($config.services.api.environment.ADAPTER_MODE)"
    Write-Host ('Compose 파일: compose.yaml' + $(if ($selected -eq 'GPU') { ' + compose.gpu.yaml' } else { '' }))
    $engineMemory = [long](Get-DeviceDocker @('info', '--format', '{{.MemTotal}}') 'Docker 메모리 확인')
    if ([long]$config.services.worker.mem_limit -gt $engineMemory) {
        Write-Warning ('설정된 워커 RAM 한도({0:N2} GiB)가 Docker 전체 RAM({1:N2} GiB)보다 큽니다. KAVAD_WORKER_MEM_LIMIT·RAM 배정 정책 또는 Docker/WSL 메모리를 조정하세요.' -f
            ([long]$config.services.worker.mem_limit / 1GB), ($engineMemory / 1GB))
    }
    if ($CheckOnly) {
        Write-Host '장치 감지와 구성 확인을 마쳤습니다. 서비스 빌드·재생성 및 OpenMM CUDA 실행 검사는 수행하지 않았습니다.'
        return
    }
    Invoke-DeviceCompose ($composeArgs + @('build')) '서비스 이미지 빌드'
    if ($selected -eq 'GPU') {
        Write-Host 'GPU 워커에서 OpenMM CUDA 실행을 검사합니다.'
        $smoke = Get-DeviceDocker ($composeArgs + @('run', '--rm', '--no-deps', '-T', '--entrypoint', 'python',
            'worker', '-m', 'scripts.check_gpu_runtime', '--require-cuda')) 'OpenMM CUDA 실행 검사'
        # 플러그인 등록이나 nvidia-smi 성공만으로 실제 GPU 계산을 보장하지 않는다.
        $report = $smoke | ConvertFrom-Json -AsHashtable
        if ($report.status -ne 'PASS' -or $report.cuda.context_verified -ne $true -or
            $report.nvml.status -ne 'KNOWN' -or @($report.nvml.devices).Count -eq 0) {
            throw 'OpenMM CUDA 계산 또는 GPU 장치 관측에 실패했습니다. 기존 서비스 구성을 유지합니다.'
        }
    }
    Invoke-DeviceCompose ($composeArgs + @('up', '-d', '--no-build', '--wait')) '서비스 시작'
    Write-Host "$selected 구성으로 실행했습니다. 다음 시작·갱신에도 이 스크립트를 사용하면 장치를 다시 확인합니다."
    if ($selected -eq 'GPU') { Write-Host '신규 GPU는 관리자 페이지 → 운영 → 시스템 상태 → GPU 장치 제어에서 새 배정 허용 후 작업에 사용할 수 있습니다.' }
} finally {
    [Environment]::SetEnvironmentVariable('RESOURCE_MD_AUTO_PLATFORM', $previousPlatform, 'Process')
}
