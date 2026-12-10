# KAVAD-ACE 구현 상세 (`antigravity/`)

**Antigen Candidate Evaluation Platform · 항원 후보 평가 플랫폼**의 백엔드(FastAPI · PostgreSQL · Celery/Redis)와 프론트엔드(React 19 · TypeScript · Mol\*) 구현체입니다.

- **구현 범위:** Step 1 (서열 수집·정규화·정렬) → Step 2 (구조 검색·선택·3D) → Step 3 (OpenMM MD 안정성 시뮬레이션 및 ColabFold 외부 구조 입출력) → Step 4 (DiscoTope-3.0 B-cell · MHCFlurry T-cell 예측 및 예비 CSV 가져오기) + 관리자 운영·리소스/GPU 제어
- **기본 시드 프로파일 (`backend/seed/default_profiles.json` v1.5.0):**
  - `H5N1` — Avian Influenza A (H5N1) Hemagglutinin (기준 서열 `YGK08695.1`)
  - `SARS2` — SARS-CoV-2 Spike Glycoprotein (기준 서열 `YP_009724390.1`)
  - `MERS` — MERS-CoV Spike Protein (기준 서열 `AFS88936.1`)
  - `CUSTOM` — 프로파일 없음 (Run별 자유 설정) 및 관리자 화면/API를 통한 프로파일 생성·수정·삭제 지원
- **학술·비실험 고지:** 공개 데이터베이스의 자료를 수집·정리·비교·시각화하여 연구자가 검토할 목록을 제공하는 계산 소프트웨어이며, 생물학적 적합성 판단은 연구자의 몫입니다.

---

## 아키텍처 규칙 준수 현황

| 규칙 | 구현 |
|---|---|
| **Rule 1 · 표적 하드코딩 금지** | NCBI 검색식(`collection_rules_json`), RCSB 검색(`structure_rules_json`), 숙주 규칙(`host_categories_json`)을 프로파일 또는 Run 자유 설정에서 동적 생성. 관리자 프로파일 CRUD(`/api/admin/profiles`) 제공 |
| **Rule 2 · 재현성** | Run 생성 시 프로파일 스냅샷을 DB 트리거로 불변 고정, 산출물은 Job 디렉터리에 저장 + SHA-256 무결성 검증, 검색식·엔진 버전·선택 서열 ID 기록, 결과 재등록 시 `result_batch`로 이력 보존 |
| **Rule 3 · 비동기 격리** | 서열 수집·대용량 업로드 검증·정렬·RCSB 검색·체인 추출·MD 시뮬레이션·에피토프 예측을 모두 Celery 별도 워커 Job으로 실행. RAM 등급(`small`/`standard`/`large`) 예약, 생존 신호 감시, 취소·재시도 지원 |
| **Rule 4 · Restricted 격리** | GISAID 업로드 서열 및 파생 산출물에 `restricted` 전파, 다운로드(403)·외부 내보내기 차단, 정적 산출물 공개 마운트 금지 |
| **DB 보안·무결성** | 버전 고정 마이그레이션(`scripts.migrate_schema`, 리비전 `20261019_01`~`20261109_02`), 최소권한 런타임 계정(`kavad_runtime`), `audit_event`·`job_log` 추가 전용 보호 |

외부 API 오류나 0건 결과를 목업 데이터로 대체하지 않으며, 분류된 `JobError` 코드로 `FAILED` 처리합니다.

---

## 실행 방법

권장 실행은 저장소 루트의 `compose.yaml`입니다. 상세 절차는 [핵심 기술 스택 실행·이관](../docs/architecture/핵심_기술스택_교체.md)과 [Docker CPU/GPU 자동 실행](../docs/guides/docker-auto-device.md)을 참고하세요.

### 1. 백엔드 (로컬 개발 — PostgreSQL · Redis 필요)

```powershell
cd antigravity/backend
python -m pip install -r requirements-dev.txt
copy .env.example .env          # PostgreSQL · Redis 및 필요 시 NCBI_EMAIL / NCBI_API_KEY / MAFFT_PATH 설정
python -m scripts.migrate_schema
python -m uvicorn main:app --port 8000 --reload --no-access-log --no-proxy-headers

# 별도 터미널에서 Celery 워커 실행
python -m celery -A celery_app:celery_app worker --loglevel=INFO --pool=threads --concurrency=3
```

- Swagger(인증 필요): http://localhost:8000/docs
- 헬스체크: http://localhost:8000/api/health
- 최초 관리자 생성: `python -m scripts.manage_users create-admin admin` ([인증·권한·감사 안내](../docs/guides/인증_권한_감사.md))

### 2. 프론트엔드

```powershell
cd antigravity/frontend
npm ci
npm run dev                     # http://localhost:5173 (/api → 8000 프록시)
```

### 3. 검증 (격리 임시 DB · 저장소 사용)

```powershell
# 백엔드 (63개 테스트 파일)
cd antigravity/backend
python -m ruff check .
python -m mypy
python -m pytest -q

# 프론트엔드 (61개 테스트 파일)
cd antigravity/frontend
npx tsc -p tsconfig.app.json --noEmit
npx oxlint src
npm test
npm run build
```

---

## 실행 모드와 외부 도구

| 설정 (`backend/.env` 또는 루트 `.env`) | 설명 |
|---|---|
| `ADAPTER_MODE=real` (기본) | NCBI/RCSB 실제 호출. 실패 시 Job `FAILED` + 오류 코드(`NCBI_NO_RESULTS`, `RCSB_UNAVAILABLE` 등) |
| `ADAPTER_MODE=mock` | `backend/fixtures/`의 실제 응답 녹화본·고정 결과로 오프라인 화면 검증 ([목업 사용법](../docs/guides/목업_사용법.md)) |
| `ALIGNMENT_ENGINE=auto` (기본) | MAFFT 감지 시 MAFFT, 미설치 시 내장 star alignment(Biopython PairwiseAligner, BLOSUM62) |
| `ALIGNMENT_ENGINE=mafft` / `builtin` | MAFFT 필수 또는 내장 정렬기 강제 지정 |
| `INSTALL_MHC_ENGINE=1` / `INSTALL_DISCOTOPE_ENGINE=1` | Docker 이미지 빌드 시 내장 MHCFlurry·DiscoTope-3.0 엔진 포함 여부 (`0`으로 경량 빌드 가능) |

---

## 주요 기능 상세

- **Step 1 · 서열:** NCBI 검색식·예상 건수 미리보기·기간 필터 수집, 이어받기 청크 업로드(`upload_sessions`) 기반 대용량 GISAID 파싱·검증, 17개 표준 숙주 카테고리(`Camelid` 포함) 단어 경계 정규화·미매핑 수동 보정, MSA 변이 하이라이트·변이 개요 차트([차트 탐색 기능](../docs/architecture/chart-navigation.md)), FASTA/CSV 내보내기(Restricted 제외)
- **Step 2 · 구조:** RCSB 해상도·실험법 검색, GraphQL 메타데이터·PDB/mmCIF 수집, 체인별 CVV 동일성/커버리지 및 추천 체인 계산, 대표구조 승인 및 체인 추출, Mol\* 3D 뷰어(Ribbon/Sticks/Sphere, 체인 강조, 잔기 hover)
- **Step 3 · 구조 예측 및 MD 안정성:** OpenMM MD 시뮬레이션(최소화 → NVT → NPT → 본 계산, CPU/Reference/CUDA 선택, [고급 MD 프로토콜](../docs/architecture/md-advanced-protocol.md), RMSD·RMSF 확대/이동 차트·잔기 탐색), ColabFold 입력 서열 ZIP 내보내기 및 결과 PDB/JSON 검증 가져오기([Colab 파일 교환](../docs/guides/Colab_공개벤치마크_파일교환.md))
- **Step 4 · 에피토프:** 내장 DiscoTope-3.0(B-cell) 및 MHCFlurry(T-cell) 직접 실행 + 예비 CSV 검증·미리보기·확정 가져오기 공존, 통합 잔기 표 ↔ Mol\* 3D 뷰어 양방향 잔기 선택·포커스 연동
- **공통 · 관리자 운영:** 결과 중심 홈 대시보드, 모듈형 워크벤치, 고정/모달 Job 패널, 산출물·스냅샷·승인 이력, 관리자 운영 콘솔([관리자 운영 화면](../docs/architecture/admin-operations.md) — 전체 작업·시스템 상태·RAM 등급/물리 GPU 승인·저장공간·계정/가입 승인·접속 보안·공지·프로파일 CRUD·감사 이력)

---

## 디렉터리 구조

```text
antigravity/
├── backend/
│   ├── adapters/                # 13개 어댑터: ncbi, rcsb, gisaid_parser, host_normalizer,
│   │                            #   alignment_engine, structure_tools, structure_predictor,
│   │                            #   md_protocol, md_simulator, discotope_parser,
│   │                            #   discotope_predictor, mhc_predictor, mock_fixtures
│   ├── routers/                 # 16개 API 라우터: auth, profiles, projects, dashboard, jobs,
│   │                            #   sequence_pipeline, upload_sessions, structure_pipeline,
│   │                            #   external_structure_io, md_pipeline, prediction_pipeline,
│   │                            #   notices, platform_info, admin, admin_resources, security_admin
│   ├── services/                # 28개 도메인·인프라 서비스 (runs, sequences, job_execution,
│   │                            #   resources, resource_policy/runtime, md_*, upload_*,
│   │                            #   result_batches/projection, access_security, admin_*, 등)
│   ├── migrations/              # 버전 고정 PostgreSQL 스키마 명세 (20261019_01 ~ 20261109_02)
│   ├── seed/                    # 기본 표적 항원 프로파일 (default_profiles.json v1.5.0)
│   ├── fixtures/                # mock 모드용 실제 응답 녹화본 및 벤치마크 파일
│   ├── scripts/                 # migrate_schema, manage_users, backup_bundle, check_gpu_runtime 등
│   ├── tests/                   # pytest 단위·통합 회귀 테스트 (63개 파일)
│   ├── Dockerfile · Dockerfile.gpu · requirements*.txt · pyproject.toml
│   └── config.py · database.py · models.py · schemas.py · auth.py · job_engine.py ·
│       job_runner.py · celery_app.py · tasks.py · storage.py · observability.py · main.py
└── frontend/
    ├── public/brand/            # 중립 프로젝트 심볼 마크 (kavad-ace-mark.svg)
    ├── nginx.conf · Dockerfile · package.json · tsconfig*.json · vite.config.ts
    └── src/
        ├── components/          # PortalHeader, HomePage, ResultsDashboard, AnalysisWorkbench,
        │   │                    #   WorkspaceSidebar, JobPanel, ArtifactsView, Admin* 패널 8종,
        │   │                    #   InteractiveChart, BrandLogo, CreditsDialog, KRDS 공통 ui 등
        │   ├── step1/           # Step1SequenceView, NcbiCollectCard, GisaidUploadCard,
        │   │                    #   HostPanel, HostDistributionChart, AlignmentPanel, MsaViewer, ...
        │   ├── step2/           # Step2StructureView, ProteinViewer3D (Mol*)
        │   ├── step3/           # Step3PredictView, ExternalStructureIO, MdSimulationPanel,
        │   │                    #   MdProtocolSettings, MdRuntimeControls, MdCharts, MdResidueExplorer
        │   └── step4/           # Step4EpitopeView
        ├── context/             # RunWorkspace, Toast, authContext
        ├── hooks/ · lib/        # usePolling, useLoader, useResidueTable, molstar-viewer,
        │                        #   md-protocol, uploadTransfer, chartViewport, moduleRegistry 등
        └── *Api.ts · types.ts · *.test.ts(x) (61개 테스트 파일)
```
