# KAVAD-ACE

**Antigen Candidate Evaluation Platform · 항원 후보 평가 플랫폼**  
2026 대구가톨릭대학교 블렌디드메시업프로젝트 캡스톤 디자인 (국가첨단백신개발센터 멘토링)

기존에 리눅스 CLI에서 개별 스크립트와 수작업으로 수행하던 **서열 수집 → 구조 검색 → 구조 예측·MD 안정성 → 에피토프 분석** 파이프라인을 웹 기반 통합 워크벤치로 구현한 **계산 생명정보학(in silico) 항원 후보 평가 플랫폼**입니다.

> **학술·비실험(In-Silico) 범위 및 비공식 서비스 고지**
> - 본 소프트웨어는 공개 데이터베이스(NCBI · RCSB PDB 등)의 기존 서열·구조 레코드와 표준 분석 출력물을 조회·정리·비교·시각화하여 **연구자가 검토할 후보 목록과 재현 가능한 근거를 제시**하는 순수 계산 도구입니다.
> - 신규 서열 생성·설계·변형이나 습식 실험 프로토콜을 포함하지 않으며, 후보의 생물학적 적합성 판단은 연구자의 영역입니다.
> - 본 저장소는 대구가톨릭대학교 캡스톤 디자인 산출물을 공개·제출용으로 정리한 스냅샷이며, 특정 기관의 공식 운영 서비스가 아닙니다.

---

## 시스템 아키텍처

```mermaid
flowchart TB
    Browser["웹 브라우저<br/>React 19 · TypeScript · Mol* 3D · KRDS UI"]
    Nginx["Nginx 리버스 프록시<br/>(frontend 컨테이너, 동적 DNS)"]
    API["FastAPI 백엔드 API<br/>인증·CSRF·감사 · REST(폴링) · 청크 업로드"]
    Migrate["스키마 이관 서비스<br/>(migrate, 버전 고정 DDL)"]
    PG[("PostgreSQL 17<br/>최소권한 런타임 계정(kavad_runtime)<br/>스냅샷 보호 · 추가 전용 감사 로그")]
    Redis[("Redis 7<br/>Celery 브로커")]
    Worker["Celery 비동기 워커 (CPU / CUDA 12.8+ GPU)<br/>MAFFT · OpenMM MD · DiscoTope-3.0 · MHCFlurry<br/>RAM 등급 예약 · 물리 GPU 승인 제어"]
    Storage[("공유 산출물 저장소<br/>Job 단위 저장 · SHA-256 무결성 · Restricted 격리")]
    External["외부 공개 데이터베이스<br/>NCBI E-utilities · RCSB PDB REST/GraphQL"]

    Browser -->|HTTP/REST| Nginx
    Nginx -->|/api| API
    Migrate -.->|버전 고정 마이그레이션| PG
    API --> PG
    API --> Redis
    API --> Storage
    Redis --> Worker
    Worker --> PG
    Worker --> Storage
    Worker <-->|ADAPTER_MODE=real| External
```

---

## 주요 기능 및 구현 현황

![파이프라인 4단계와 검증 단계 요약도](docs/파이프라인_4단계_요약도.png)

| 영역 | 주요 구현 기능 | 상태 |
|---|---|---|
| **Step 1 · 서열 수집·정렬** | NCBI E-utilities 검색식 조립·예상 건수 미리보기·자동 수집, GISAID 대용량 이어받기 청크 업로드·행 단위 검증, 17개 표준 숙주 카테고리 정규화·Run 단위 수동 보정, MAFFT(또는 내장 Biopython) MSA 정렬·CVV 비교, 확대·이동 인터랙티브 차트 | 구현 완료 |
| **Step 2 · 구조 검색·3D** | RCSB PDB REST/GraphQL 후보 검색(해상도·실험법 필터), PDB/mmCIF 다운로드, 단백질 체인별 CVV 동일성/커버리지 계산, 대표구조 승인 및 체인 추출, **Mol\* 5.13.1** 3D 구조 시각화 | 구현 완료 |
| **Step 3 · 구조 예측·MD 안정성** | **OpenMM** 분자 동역학(MD) 시뮬레이션(에너지 최소화 → NVT → NPT → 본 계산, CPU/Reference/CUDA, 고급 프로토콜 설정, RMSD·RMSF 인터랙티브 차트), 외부 예측 도구(ColabFold 등) 입력 서열 내보내기 및 결과 PDB/점수 검증 가져오기·pLDDT 시각화 | 구현 완료 *(원격 외부 GPU 자동 실행 제외)* |
| **Step 4 · 에피토프 예측** | 내장 **DiscoTope-3.0**(B-cell) 및 **MHCFlurry**(T-cell 결합 친화도) 예측 실행, 예비용 외부 CSV 검증·미리보기·확정 가져오기 공존, 통합 잔기 표 ↔ Mol\* 3D 뷰어 양방향 잔기 선택·강조 연동 | 구현 완료 |
| **워크벤치 · 홈 대시보드** | 결과 중심 홈 대시보드, 모듈형 분석 워크벤치(사이드바·빠른 모듈 검색), 반응형 고정/모달 Job 패널(진행률·실시간 로그·재시도·취소), 산출물/스냅샷/승인 이력 조회 | 구현 완료 |
| **보안 · 관리자 운영 관제** | 로컬 계정·가입/계정 수정 승인·RBAC(관리자/연구자)·HttpOnly 세션·CSRF, 추가 전용 감사/접속 기록, 표적 프로파일(`H5N1`/`SARS2`/`MERS`/`CUSTOM`) CRUD, RAM 등급(`small 4GB`/`standard 8GB`/`large 16GB`)·신규 물리 GPU 배정 승인·저장공간 제어, 백업·격리 복구 스크립트 | 구현 완료 |

---

## 기술 스택

| 계층 | 기술 및 주요 버전 |
|---|---|
| **Frontend** | React 19 · TypeScript 6 · Vite 8 · Tailwind CSS v4 · Mol\* 5.13.1 · Pretendard GOV (KRDS 접근성 적용) |
| **Backend** | Python 3.12+ · FastAPI · SQLAlchemy 2 · Pydantic 2 · Celery 5.6 + Redis 7 · PostgreSQL 17 (`psycopg 3.3`) |
| **Bioinformatics & Compute** | Biopython · MAFFT · OpenMM 8.6 + PDBFixer + MDTraj · DiscoTope-3.0 · MHCFlurry · `nvidia-ml-py` (CUDA 12.8+ / Blackwell `sm_120` 지원) |
| **Infra & Quality** | Docker Compose (CPU / GPU 오버레이) · Nginx · pytest (63개 파일) · Vitest (61개 파일) · Ruff · mypy · Oxlint · GitHub Actions CI |

---

## 빠른 시작 (로컬 실행 가이드)

권장 실행 방법은 저장소 루트의 `compose.yaml`입니다. 사전 요구사항은 **Docker Desktop(또는 Docker Engine) + Docker Compose 2.30+**이며, `scripts/start_stack.ps1` 자동 실행 경로에는 **PowerShell 7 이상(`pwsh`)**이 필요합니다.

### 1. 환경 파일 준비 및 실행 (Docker Compose)

```powershell
# 1) 환경 파일 복사 후 POSTGRES_PASSWORD, KAVAD_RUNTIME_PASSWORD 설정
#    KAVAD_RUNTIME_PASSWORD는 24자 이상이어야 한다. 짧으면 migrate 단계가 중단되어 스택 전체가 기동하지 않는다.
#    예) python -c "import secrets; print(secrets.token_urlsafe(36))"
copy .env.example .env

# 2) CPU / NVIDIA GPU 자동 감지 실행 (PowerShell 7 필요)
pwsh -File scripts/start_stack.ps1

# 또는 직접 Docker Compose 실행
# - 일반(CPU) 실행:
docker compose up --build -d
# - 물리 NVIDIA GPU 서버(CUDA 12.8+) 실행:
docker compose -f compose.yaml -f compose.gpu.yaml up --build -d
```

> **참고:** 빠른 UI·기능 확인이 목적이고 내장 ML 모델(MHCFlurry·DiscoTope-3.0) 이미지 다운로드 시간을 줄이려면 `.env`에서 `INSTALL_MHC_ENGINE=0`, `INSTALL_DISCOTOPE_ENGINE=0`으로 설정한 뒤 빌드할 수 있습니다. 상세 실행·이관 안내: [핵심 기술 스택 실행·이관](docs/architecture/핵심_기술스택_교체.md), [Docker CPU/GPU 자동 실행](docs/guides/docker-auto-device.md).

- **웹 앱:** http://localhost:5173
- **API 문서(인증 필요):** http://localhost:8000/docs
- **헬스체크:** http://localhost:5173/api/health

### 2. 최초 관리자 계정 생성

보안을 위해 기본 계정은 자동 생성되지 않습니다. 컨테이너 기동 후 아래 명령으로 최초 관리자를 생성합니다.

```powershell
docker compose exec api python -m scripts.manage_users create-admin admin
```

- 관리자 로그인 후 **관리자 페이지(`/admin`) → 운영 → 시스템 상태 → 자원 배정 용량과 정책**에서 RAM 등급(`small 4GB / standard 8GB / large 16GB`)과 신규 감지 물리 GPU의 **`새 배정 허용`** 및 표시 이름을 설정할 수 있습니다.
- 상세 인증·권한·가입 승인 흐름: [로컬 계정·권한·감사 안내](docs/guides/인증_권한_감사.md).

### 3. 외부 API 키 없이 전체 화면 즉시 테스트 (`mockup-test` 공개 데이터셋)

실제 NCBI/GPU 작업 없이도 공개 벤치마크 구조(**RCSB PDB 1UBQ** 및 **DiscoTope-3.0 공식 7LKH**)를 격리된 목업 스택( `kavad-mockup-test`, http://localhost:5180 )에 적재하여 Step 1~4, 3D Mol\* 뷰어, B-cell 에피토프 양방향 선택을 바로 확인할 수 있습니다.

- 실행 방법: [목업 화면 테스트 사용법](docs/guides/목업_사용법.md) → [mockup-test 공개 데이터셋 안내](mockup-test/README.md)

### 4. 로컬 개발 실행 (PostgreSQL · Redis 준비 환경)

```powershell
# 백엔드 API (저장소 루트에서 시작)
cd antigravity/backend
python -m pip install -r requirements-dev.txt
copy .env.example .env
# .env의 PGHOST·PGPORT·PGDATABASE와 이관용 관리 계정(PGUSER·PGPASSWORD)을 먼저 채운다.
# 버전 고정 스키마와 최소권한 kavad_runtime 계정을 적용한다.
# 이 단계를 건너뛰면 API가 스키마 리비전 검사에서 기동을 거부한다.
python -m scripts.migrate_schema
python -m uvicorn main:app --port 8000 --reload

# 별도 터미널에서 Celery 워커 실행 (저장소 루트에서 시작)
cd antigravity/backend
python -m celery -A celery_app:celery_app worker --loglevel=INFO --pool=threads --concurrency=3

# 또 다른 터미널에서 프런트엔드 실행 (저장소 루트에서 시작)
cd antigravity/frontend
npm ci
npm run dev
```

### 5. 자동 검증 및 테스트

테스트는 격리된 임시 DB·저장소·Celery 테스트 워커를 사용하므로 운영/개발 DB에 영향을 주지 않습니다.

```powershell
# 백엔드 정적 검사 및 단위/통합 테스트 (테스트 파일 63개, 저장소 루트에서 시작)
cd antigravity/backend
python -m pip install -r requirements-dev.txt
python -m ruff check .
python -m mypy
python -m pytest -q

# 프론트엔드 타입·린트·회귀 테스트(테스트 파일 61개)·프로덕션 빌드
cd ../frontend
npm ci
npx tsc -p tsconfig.app.json --noEmit
npx oxlint src
npm test
npm run build
```

---

## 저장소 구조

```text
.
├── .github/workflows/verify.yml   # GitHub Actions CI (프론트·백엔드·프록시·PostgreSQL 백업/복구)
├── compose.yaml                   # 기본 Docker Compose 스택 (postgres·redis·migrate·api·worker·frontend)
├── compose.gpu.yaml               # NVIDIA GPU(CUDA 12.8+) 워커 오버레이
├── .env.example                   # Docker Compose 환경변수 템플릿 (config.py 연계)
├── LICENSE                        # 프로젝트 소스코드 라이선스 (MIT)
├── THIRD_PARTY_NOTICES.md         # 외부 엔진·공개 데이터셋 원 라이선스 고지
├── antigravity/                   # 핵심 웹 플랫폼 구현체 (상세: antigravity/README.md)
│   ├── backend/                   # FastAPI · 16개 라우터 · 13개 어댑터 · 28개 서비스 · 63개 테스트
│   └── frontend/                  # React 19 · Vite · Mol* · Step 1~4 + MD + Admin · 61개 테스트
├── docs/                          # 산출물 및 기술 문서 (전체 색인: docs/INDEX.md)
│   ├── INDEX.md                   # 문서 분류 및 기준/이력 구분 목차
│   ├── guides/                    # 실행 · GPU 자동감지 · 인증 · 백업/복구 · 목업 · 검증 · Colab 교환
│   ├── architecture/              # 기술스택 · DB 스키마 · MD 프로토콜 · 차트 · 보안 · 관리자 · KRDS UI
│   └── archive/                   # 기술 조사(S0) 및 개발 마일스톤 기록
├── scripts/                       # 스택 자동 실행 · 백업/복구 · 프록시/스택 통합 검증 스크립트
└── mockup-test/                   # 격리 목업 테스트용 공개 벤치마크 데이터셋(1UBQ, 7LKH) 및 적재 도구
```

---

## 핵심 설계 원칙

1. **표적 프로파일 하드코딩 금지 (Rule 1):** 검색식·구조 규칙·숙주 매핑은 모두 프로파일(`H5N1`, `SARS2`, `MERS` v1.5.0 및 `CUSTOM` 자유 설정)과 관리자 CRUD에서 관리합니다.
2. **재현성 및 무결성 (Rule 2):** Run 생성 시 프로파일 스냅샷을 DB 트리거로 고정하고, 산출물은 Job 단위로 저장하며 SHA-256 체크섬으로 다운로드 시 무결성을 검증합니다.
3. **비동기 작업 격리 (Rule 3):** 장시간 분석·업로드 검증은 모두 Celery 워커의 Job(`QUEUED → RUNNING → SUCCEEDED/FAILED/CANCELLED`)으로 분리하고, RAM 등급 예약과 생존 신호 감시를 적용합니다.
4. **Restricted 데이터 격리 (Rule 4):** GISAID 유래 서열과 파생 산출물은 `restricted` 플래그를 전파해 다운로드(403)와 외부 내보내기에서 차단합니다.
5. **실패 투명 보고:** 외부 API·도구 오류를 목업 데이터로 몰래 대체하지 않고 분류된 오류 코드와 함께 `FAILED`로 기록합니다.
6. **버전 고정 스키마 이관과 최소권한:** 운영 스키마 변경은 `scripts.migrate_schema` 버전 고정 명세로만 적용하며, API·워커는 DDL 권한이 없는 `kavad_runtime` 계정으로 실행합니다.

---

## 주요 문서 바로가기

전체 문서 목록과 최신/이력 구분은 **[산출물 문서 색인 (docs/INDEX.md)](docs/INDEX.md)**에서 확인할 수 있습니다.

- **구현 상세:** [antigravity/README.md](antigravity/README.md)
- **설치·실행:** [핵심 기술 스택 실행·이관](docs/architecture/핵심_기술스택_교체.md) · [Docker CPU/GPU 자동 실행](docs/guides/docker-auto-device.md)
- **운영·보안:** [인증·권한·감사](docs/guides/인증_권한_감사.md) · [관리자 운영·리소스 제어](docs/architecture/admin-operations.md) · [백업·복구](docs/guides/운영_백업_복구.md)
- **분석 기능:** [고급 MD 프로토콜](docs/architecture/md-advanced-protocol.md) · [차트 탐색 기능](docs/architecture/chart-navigation.md) · [Colab 파일 교환](docs/guides/Colab_공개벤치마크_파일교환.md)
- **검증:** [코드 검사 및 회귀 검증](docs/guides/코드_검증.md) · [목업 화면 테스트](docs/guides/목업_사용법.md)

---

## 라이선스

- 본 프로젝트의 자체 소스코드·설정·문서에는 [MIT License](LICENSE)가 적용됩니다.
- 저장소에 포함된 공개 벤치마크 데이터셋(RCSB 1UBQ CC0, DiscoTope-3.0 7LKH 및 `fixtures/discotope/` **CC BY-NC 4.0 비상업적 용도 한정**)과 외부 분석 엔진·폰트·디자인 자원은 MIT 라이선스 범위에서 제외되며 각 원저작자의 라이선스를 따릅니다. 상세 내역은 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)에 명시되어 있습니다.

---

## 팀 구성

| 이름 | GitHub |
|---|---|
| 정우현 | [@dud0z](https://github.com/dud0z) |
| 김재병 | [@Lehwon](https://github.com/Lehwon) |
| 박용범 | [@BEOMBAAM](https://github.com/BEOMBAAM) |
| 김재민 | [@kjm4cod](https://github.com/kjm4cod) |
