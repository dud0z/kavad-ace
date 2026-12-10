# Docker CPU/GPU 자동 실행

PowerShell 7과 Docker Compose 2.30 이상을 사용한다. 저장소를 다른 PC로 옮긴 뒤에도 같은 명령으로 Docker가 사용할 수 있는 계산 장치를 다시 확인한다. `.env`의 DB 계정 등 초기 설정은 기존 배포 안내대로 준비한다.

```powershell
# 자동 감지 → 선택한 이미지 빌드 → GPU일 때 CUDA 실행 검사 → 서비스 시작
pwsh -File scripts/start_stack.ps1

# 서비스에 영향을 주지 않고 감지·구성만 확인 (검사용 이미지가 없으면 다운로드)
pwsh -File scripts/start_stack.ps1 -CheckOnly

# GPU 확인을 건너뛰고 CPU 구성 사용
pwsh -File scripts/start_stack.ps1 -Device CPU

# GPU 사용이 불가능하면 실패. CPU로 대체하지 않음
pwsh -File scripts/start_stack.ps1 -Device GPU

# 별도 설치의 환경 파일·Compose 프로젝트 이름 지정
pwsh -File scripts/start_stack.ps1 -EnvFile /path/to/install.env -ProjectName my-install
```

## 선택 기준

| 검사 결과 | Auto 동작 |
|---|---|
| 검사 컨테이너의 `nvidia-smi`에서 물리 GPU UUID 확인 | GPU 오버레이 선택, MD 자동 플랫폼 CUDA |
| GPU 없음 또는 인식된 NVIDIA 드라이버·WSL 장치 전달 오류 | 사유를 출력하고 CPU 선택, MD 자동 플랫폼 CPU |
| Docker 연결·권한·이미지 다운로드 오류, 해석할 수 없는 검사 결과 | 오류로 종료, 서비스 시작 안 함 |
| GPU 이미지 빌드·OpenMM CUDA Context 실행·NVML 관측 실패 | 오류로 종료, CPU로 재시작하지 않음 |

검사는 현재 Docker context/DOCKER_HOST의 엔진에서 수행한다. 원격 Docker를 사용하는 경우 로컬 PC의 GPU나 `nvidia-smi`로 원격 장치 유무를 추정하지 않는다. GPU 검사 이미지는 `Dockerfile.gpu`의 `CUDA_BASE_IMAGE` 기본값과 동일하며, 없으면 다운로드한다. 검사 컨테이너는 네트워크·데이터 볼륨 없이 실행하고 고유 이름으로 정리한다. GPU UUID는 확인 가능한 물리 장치 기준이며 MIG 단위 배정은 기존 정책과 같이 지원 범위 밖이다.

GPU가 장착되어 있어도 Docker에서 전달받지 못하면 Auto는 사유와 함께 CPU를 선택한다. 이를 하드웨어 부재 판정으로 해석하지 않는다. GPU가 반드시 필요한 설치에서는 `-Device GPU`로 실행하여 설정 오류가 드러나도록 한다. Windows는 WSL 2 기반 Docker Desktop과 NVIDIA Windows 드라이버가 필요하고, Linux Docker Engine은 NVIDIA 드라이버와 Container Toolkit 구성이 필요하다. 스크립트는 호스트 드라이버·WSL·Docker daemon을 변경하지 않는다.

## 적용 범위

- CPU는 기본 `compose.yaml`, GPU는 `compose.gpu.yaml`을 추가한다. 일반 `docker compose up`은 하드웨어를 검사하지 않으므로 이후 시작·갱신에도 스크립트를 사용한다.
- `RESOURCE_MD_AUTO_PLATFORM`은 실행한 PowerShell 프로세스에서 선택한 CPU/CUDA 값으로 적용하여 API의 작업 예약과 워커 실행을 일치시킨다. 호출 전 환경변수는 종료 시 복원하며 `.env` 파일을 수정하지 않는다. 이미 접수된 작업의 요청 장치를 변경하지 않는다.
- `ADAPTER_MODE=mock`은 그대로 mock이다. GPU 설치를 확인했다고 자동으로 실제 분석을 시작하지 않는다.
- 새 GPU는 기존 정책대로 관리자 페이지의 **운영 → 시스템 상태 → GPU 장치 제어 → 새 배정 허용** 후 작업에 사용된다. 이미 설정한 승인·제외 정책은 보존한다.
- RAM 예산·등급과 DB·산출물 볼륨을 초기화하지 않는다. 워커의 설정 RAM 한도가 Docker 전체 RAM보다 크면 경고한다. Docker/WSL 메모리, 워커 한도, 관리자 배정 예산을 설치 용량에 맞춰 별도로 조정한다.
- 이미지 빌드 후 `up`은 변경된 서비스를 재생성할 수 있다. 운영 중 갱신은 기존 배포 안내대로 새 배정 중지와 실행 작업 종료 확인 후 수행한다. `-CheckOnly`는 실행 중인 서비스를 재생성하지 않는다.

## 검증

```powershell
pwsh -File scripts/tests/test_start_stack.ps1
pwsh -File scripts/start_stack.ps1 -CheckOnly
```

첫 명령은 Docker 명령 경계를 대체한 회귀 검사다. GPU/CPU 선택, 강제 선택, 감지 전용, 드라이버 오류와 데몬·권한·다운로드 오류의 구분, CUDA 검사 실패 시 시작 차단, 호출자 환경변수 복원을 검사한다. 두 번째는 현재 Docker의 실제 장치 전달과 Compose 구성 검사다. `-CheckOnly`는 OpenMM CUDA 계산을 실행하지 않는다. NVIDIA 장치가 있는 PC에서 전체 시작 명령의 CUDA 검사를 통과하기 전에는 해당 PC의 실제 GPU 계산 검증 완료로 간주하지 않는다.

이식 시 `scripts/`는 기존 코드 동기화 대상이지만 루트 Compose 파일과 문서는 별도 반영 대상이다. 자동 실행 스크립트만 복사하고 `compose.gpu.yaml`을 빠뜨리지 않도록 한다.

공식 근거: [Compose GPU 할당](https://docs.docker.com/compose/how-tos/gpu-support/), [Docker Desktop WSL GPU 지원](https://docs.docker.com/desktop/features/gpu/), [NVIDIA Container Toolkit 설치](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).
