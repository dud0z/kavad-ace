# KAVAD-ACE 산출물 및 기술 문서 색인

본 디렉터리는 **KAVAD-ACE(항원 후보 평가 플랫폼)**의 설치·운영 가이드, 아키텍처·설계 명세, 개발 과정의 기술 조사 및 검증 기록을 목적별로 분류하여 정리한 산출물 모음입니다.

> **읽는 순서 안내**  
> 1. 프로젝트 개요·빠른 실행: 루트 [README.md](../README.md) 및 [antigravity/README.md](../antigravity/README.md)  
> 2. 설치·운영·검증 절차: 아래 **1. 실행·운영·검증 가이드(`guides/`)**  
> 3. 핵심 설계·프로토콜·관리자/UI 명세: **2. 아키텍처 및 상세 설계(`architecture/`)**  
> 4. 개발 단계별 의사결정·중간 점검 기록: **3. 개발 과정 기록(`archive/`)**

---

## 요약 이미지

- [파이프라인 4단계와 검증 단계 요약도](파이프라인_4단계_요약도.png) — 서열 수집(Step 1) → 구조 검색(Step 2) → 구조 예측·MD 안정성(Step 3) → 에피토프 분석(Step 4) 흐름과 검증·재현성 장치(스냅샷 고정·SHA-256 무결성·추가 전용 감사·restricted 반출 차단) 요약. 편집 가능한 원본은 [파이프라인_4단계_요약도.svg](파이프라인_4단계_요약도.svg)

---

## 1. 실행 · 운영 · 검증 가이드 (`docs/guides/`)

현재 실행·운영·검증의 **단일 기준 문서**입니다.

| 문서 | 핵심 내용 |
|---|---|
| [Docker CPU/GPU 자동 실행](guides/docker-auto-device.md) | `scripts/start_stack.ps1` 기반 NVIDIA GPU 자동 감지, CPU/CUDA 오버레이 선택 및 CUDA 실행 스모크 테스트 |
| [로컬 계정 · 권한 · 감사 이력](guides/인증_권한_감사.md) | 최초 관리자 생성(`manage_users`), 연구자/관리자 RBAC, 가입·계정 수정 승인, 세션·CSRF·감사 계약 |
| [로컬 운영 · 내부 백업과 복구](guides/운영_백업_복구.md) | 스택 상태 점검, 요청 ID 기반 장애 로그 추적, PostgreSQL+파일 일관 백업(`backup_stack.ps1`) 및 새 환경 격리 복구(`restore_stack.ps1`) |
| [목업 화면 테스트 사용법](guides/목업_사용법.md) | `ADAPTER_MODE=mock` 격리 스택(`kavad-mockup-test`, 포트 5180) 실행 및 오프라인 화면 검증 범위 |
| [코드 검사와 파일 I/O 회귀 검증](guides/코드_검증.md) | 백엔드 Ruff·mypy·pytest, DB 스키마 보존 검사, SHA-256 파일 I/O 재현성 및 CI 파이프라인 안내 |
| [Colab 외부 구조 예측 파일 교환](guides/Colab_공개벤치마크_파일교환.md) | Step 3 입력 서열 ZIP 내보내기(CVV/대표 체인/MSA 합의/직접 입력)와 ColabFold 결과 PDB·점수 JSON 해시 매칭 가져오기 |

---

## 2. 아키텍처 및 상세 설계 (`docs/architecture/`)

플랫폼 핵심 모듈의 설계 근거와 세부 계약을 정리한 문서입니다.

| 문서 | 핵심 내용 |
|---|---|
| [핵심 기술 스택 교체 및 실행·이관](architecture/핵심_기술스택_교체.md) | Mol\* · PostgreSQL 17 · Celery/Redis · Docker Compose 전환 구조, 작업 상태/장애 모델, 구 SQLite 읽기 전용 이관 |
| [DB 스키마 개선 및 무결성 계약](architecture/DB_스키마_개선.md) | 버전 고정 마이그레이션(`scripts.migrate_schema`), 최소권한 `kavad_runtime`, 스냅샷 불변 트리거, `result_batch`, 추가 전용 `audit_event`·`job_log` |
| [고급 MD 프로토콜](architecture/md-advanced-protocol.md) | OpenMM 기반 에너지 최소화 → NVT → NPT → 본 계산 파라미터(`pH`, 패딩, 이온 농도, cutoff, 타임스텝, 압력) 및 프레임 한도 계약 |
| [차트 탐색 기능](architecture/chart-navigation.md) | RMSD·RMSF·숙주 분포·정렬 변이 개요의 공통 크게 보기 모달, 축별 확대·이동, 키보드/터치 탐색 |
| [관리자 운영 화면 및 리소스 제어](architecture/admin-operations.md) | 개요·전체 작업·시스템 상태·RAM 등급(`4/8/16GB`)·신규 물리 GPU 승인/표시 이름·저장공간·계정·프로파일·감사 콘솔 명세 |
| [이용자 · 접속 기록 수집 개선](architecture/접속_보안_수집_개선.md) | 인증 실패·정상 접속·세션 추적(`access_event`), 30일 보관·정리(`prune_access_events`), 프록시 신뢰 CIDR 경계 |
| [KRDS UI 적용 기록](architecture/KRDS_UI_적용.md) | 대한민국 디지털 정부서비스 디자인 시스템(KRDS) 토큰, Pretendard GOV, 컴포넌트 매핑 및 WCAG 2.2 AA 접근성 기준 |
| [KRDS UI 점검 및 수정 기록](architecture/design-qa.md) | 본문 바로가기, 공유 헤더, 폼 오류 연결, 명시적 파일 전송, 표 caption, 반응형 레이아웃 QA 결과 |
| [UI 사용성 점검과 수정](architecture/UI_사용성_점검.md) | Step 1~4 및 산출물 화면의 빈 상태 이동, 조회 실패 복구, 모바일(320px/390px) 배치 개선 기록 |

---

## 3. 개발 과정 기록 (`docs/archive/`)

> 아래 문서는 초기 기술 선정 및 중간 마일스톤(2026년 10월) 시점의 의사결정·검증 이력입니다. 최신 구현 상태(OpenMM MD, 내장 DiscoTope-3.0·MHCFlurry, RAM/GPU 제어 등)는 루트 [README.md](../README.md)와 위 `guides/`·`architecture/` 문서를 우선 참고하세요.

| 문서 | 핵심 내용 |
|---|---|
| [S0 착수 전 기술 조사 결과](archive/S0_조사결과.md) | 3D 뷰어(3Dmol·NGL·Mol\*) 비교, ColabFold 실행 계약, GISAID 약관 검토, DiscoTope-3.0 실제 CSV/PDB 잔기 번호 구조 분석 |
| [명세 충실도 및 미팅 정리](archive/명세_충실도_및_미팅_정리.md) | 중간 발표(2026-10-15) 기준 요구사항별 수락 판정, 화면 구성 및 검증 기록 |
| [추가 구현 진행 기록](archive/추가_구현_진행.md) | 복원력(ErrorBoundary·폴링 중복 방지·요청 ID), Nginx 동적 DNS 프록시, 백업·복구, 정적 검사 도입 이력 |

---

## 관련 보조 문서

- [mockup-test/README.md](../mockup-test/README.md) — 목업 테스트용 공개 벤치마크 데이터셋(RCSB 1UBQ, DiscoTope-3.0 7LKH) 적재 및 무결성 검증 안내
- [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md) — 외부 데이터셋·분석 엔진·폰트 원 라이선스 고지
