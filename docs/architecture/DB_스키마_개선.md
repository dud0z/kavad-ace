# DB 스키마 개선 · 2026-10-19

## 적용 계약

실행 DB는 PostgreSQL이다. 공개 기록의 파싱·표시·파일 관리만 변경하며 분석 계산, 외부 도구, 연구 대상 규칙은 변경하지 않는다. 연구자들이 프로젝트를 공유하는 기존 정책도 유지한다.

| 우선순위 | 적용 내용 |
|---|---|
| 1 · 이력 보호 | Run 스냅샷과 프로젝트 소속을 PostgreSQL 트리거로 보호. ORM에서도 스냅샷 교체 차단. 시드는 ID 슬롯이 아닌 코드로 식별하고 상위 버전만 반영. 새 설정은 새 Run으로 기록 |
| 2 · 운영 경계 | 버전 `20261019_01`의 고정 이관 명세, 트랜잭션·자문 잠금. API/워커는 스키마 버전과 실행 권한만 확인. Compose `migrate`만 관리자 접속 사용 |
| 3 · 무결성 | 상태·역할·진행률·건수·크기 CHECK, 필수 제한 플래그 NOT NULL/DB 기본값, Run별 서열 해시 UNIQUE, 대표구조 부분 UNIQUE, 누락 FK·같은 Run 복합 FK 및 산출물 소속 트리거 |
| 3 · 추적·조회 | 사용자 ID와 당시 이름을 함께 보존. 과거 사용자 ID는 감사 기록의 생성 대상이 확인될 때만 연결. Run/Job/업로드/구조/산출물 범위 인덱스 추가, 기본키와 중복되는 단일 인덱스 제거 |
| 4 · 결과·로그 | `result_batch`를 추가해 재등록 전 결과 보존. 현재 결과 API는 현재 배치만 읽고 이력 API는 과거 배치 조회. `job.logs`를 `job_log` 추가형 레코드로 이관, 기존 상세 응답과 문자열 로그 계약 유지 |

`sequence_occurrence`는 중복 접수 출처를 보존한다. 기존 DB에서 이미 충돌하는 서열 ID나 대표구조가 발견되면 임의 삭제·추정 병합 대신 이관을 중단한다.

## 권한·제한 데이터

- `kavad_runtime`은 비소유·비슈퍼유저·역할 생성 및 DB 생성 권한 없는 계정이다. 역할 상속·다른 역할 멤버십도 제거한다.
- `audit_event`는 실행 계정에 SELECT/INSERT만 허용하며 DB 트리거도 UPDATE/DELETE/TRUNCATE를 거부한다. `job_log`도 실행 계정에 수정·삭제를 허용하지 않는다.
- `schema_revision`과 `data_import`는 실행 계정 읽기 전용이다. 테이블·시퀀스의 PUBLIC 권한도 제거한다.
- 제한 플래그가 NULL인 기존 행은 제한으로 이관한다. 다운로드·정렬 파생 플래그도 명시적 False만 공개로 처리한다. 명시적 공개 NCBI 파일·일반 출력 업로드는 기존처럼 사용할 수 있다.
- 연결된 제한·무결성 미확인 산출물은 구조 파일 경로와 별칭 경로에서도 다운로드할 수 없다. 제한된 정렬의 내부 화면 조회는 기존 계약대로 유지한다.
- 비밀번호 평문 조회·복구는 제공하지 않는다. 계정 비밀번호와 세션 토큰의 기존 해시 저장 방식은 유지한다.

## 실행·이관

최초 실행 전 backend 의존성이 있는 환경에서 다음을 실행한다. `.env`의 관리자 비밀번호와 실행 비밀번호는 다르며 값은 출력하지 않는다.

```powershell
Push-Location antigravity/backend
python -m scripts.migrate_schema --prepare-env ../../.env
Pop-Location
docker compose up --build -d
```

Compose는 `migrate` 성공 후 API를 시작한다. API·워커에는 관리자 비밀번호를 전달하지 않는다. 로컬 수동 실행도 먼저 관리자 접속 환경에서 `python -m scripts.migrate_schema`를 실행하고, API·워커에는 `PGUSER=kavad_runtime`과 별도 비밀번호를 설정한다. 이미 초기화된 PostgreSQL의 관리자 비밀번호는 `.env` 값만 바꿔서 변경되지 않는다.

`migrations/20261019_01.json`은 이미 적용한 명세이므로 수정하지 않는다. 다음 스키마 변경은 새 버전과 순차 이관을 추가한다. `scripts.freeze_schema`는 신규 명세를 출력하는 개발 도구다. 운영 시작 시 `create_all()`로 변경을 몰래 추가하지 않는다.

SQLite 병합 전에는 쓰기 서비스를 정지하고 원본을 읽기 전용으로 마운트한다. `scripts.merge_sqlite --verify-only`는 임시 PostgreSQL·임시 파일에서 실제 원본의 병합을 검증한 뒤 검증 자원을 삭제한다. 실제 병합은 같은 인자에서 이 옵션을 제거한다. Docker에서의 예시:

```powershell
docker compose run --rm --no-deps `
  -v "${PWD}/antigravity:/legacy:ro" `
  migrate python -m scripts.merge_sqlite `
  --source /legacy/kavad_antigen.db --source-files /legacy/storage `
  --source-storage "${PWD}/antigravity/storage" --verify-only
```

이관은 행 수·ID 매핑·스냅샷·로그·파일 체크섬을 대조하며 `data_import`에 원본 DB 해시와 증빙을 보관한다. JSON 내부의 DB 식별자는 갱신하되 분석 수치와 원본 스냅샷은 변경하지 않는다. 갱신 전 파일은 이관 저장소의 `originals/`에 보존한다. 기존 원본 체크섬이 이미 다른 산출물은 `original_sha256` 및 `LEGACY_MISMATCH` 상태를 기록하고 제한으로 격리한다. 미확인 자료를 검증 완료로 승격하지 않는다.

DB와 파일은 하나의 원자적 트랜잭션이 아니다. 이관·파일 갱신 중 실패하면 원본을 삭제하지 않고 불일치를 확인해야 한다. 미확정 폴더를 자동 덮어쓰거나 자동 삭제하지 않는다. 원본 삭제는 최종 서비스 검증까지 끝난 뒤 별도 정리 단계에서만 수행한다.

`--check-existing`는 완료한 이관의 증빙·행·원본 및 이관 파일을 PostgreSQL 읽기 전용 트랜잭션으로 대조한다. 재병합이나 파일 갱신 없이 삭제 전 마지막 확인에 사용한다.

## API 호환성

- 기존 `/runs/{id}/epitopes`는 현재 배치만 반환한다.
- `/runs/{id}/result-batches`, `/runs/{id}/result-batches/{batch_id}/rows`로 과거 결과를 조회한다. 실제 이전 시스템이 이미 삭제한 결과는 복원하지 않는다.
- 기존 Job 상세의 `logs` 문자열은 유지한다. 로그 전용 API에 `after_id`를 주면 최대 1,000개 조각과 `next_cursor`를 반환한다. Job 목록은 로그 본문을 읽지 않는다.
- Artifact 응답에 `original_sha256`, `integrity_status`가 추가된다. 분석 결과 알고리즘과 기존 파일 경로 별칭은 유지한다.

## 이번 실제 데이터 갱신

운영 PostgreSQL의 기존 자료를 유지하고 구 SQLite의 프로젝트 2개·Run 3개·Job 18개·서열 68개·산출물 46개·구조 27개·결과 567행을 병합했다. 운영 DB는 프로젝트 4개, Run 5개, Job 22개, 서열 87개, 산출물 59개, 구조 35개다.

구 저장소 62개 파일을 복사했고 정렬 JSON 3개를 새 식별자로 갱신했다. 원본 JSON 3개를 더해 이관 파일 65개를 대조했다. 원본 체크섬 불일치 산출물 2건은 격리했다. UI 검토용 별도 PostgreSQL도 같은 스키마로 갱신했으며 운영 자료와 합치거나 삭제하지 않았다.

기존 운영 PostgreSQL의 일시 덤프를 별도 DB에 복구해 20개 테이블·141개 기존 행의 값을 대조했고 기존 운영 파일 21개의 체크섬도 확인했다. 검증 후 구 SQLite와 WAL/SHM, 중복 로컬 저장소, 이번 작업의 임시 복구본·검증 백업·임시 DB는 삭제했다. 원본 데이터와 JSON 변경 전 파일은 현재 PostgreSQL·산출물 볼륨에 남아 있다. 작업 이전의 별도 보관 자료는 일괄 삭제하지 않았다.

사용자 요청에 따라 모드 전환 Python/PowerShell 스크립트, 전용 시드 2개, 관련 가이드도 제거했다. 현재 사용하는 `default_profiles.json`은 유지한다. 이 5개 파일은 미추적 파일이었으므로 삭제가 Git 삭제 이력으로 기록되지는 않는다.

## 검증 명령

```powershell
# backend: 격리 테스트, 정적 검사
python -m ruff check .
python -m mypy
python -m pytest -q
# 실제 PostgreSQL: 관리자 접속 환경의 별도 임시 DB를 자동 생성·삭제
python -m scripts.verify_schema
# 실제 PostgreSQL·Redis·Celery: 임시 DB·큐에서 일반 텍스트 작업만 검사
python -m scripts.verify_infrastructure
# 저장소 루트: 새 격리 환경의 실제 백업·복구
pwsh -File scripts/verify_backup.ps1
```

`verify_schema`의 구 스키마 fixture는 테스트 전용이다. Docker 이미지는 테스트 파일을 제외하므로 이 검증을 컨테이너에서 수행할 때는 backend 소스를 읽기 전용으로 마운트한다. CI도 동일한 경로로 검사한다. 백업 복구 뒤에는 이관 서비스를 통해 실행 권한을 다시 적용하고 API를 시작한다.

검증은 DB·저장·권한·일반 텍스트 Job과 기존 mock 회귀 범위다. 실제 외부 분석 도구·GPU 실행의 검증은 포함하지 않는다. 별도 자동 보안 검토는 도구 제한으로 완료되지 않아 직접 소스 검토 및 집중 재현 테스트로 보완했다.

이번 검증 결과: 백엔드 148건, 프론트 134건, Ruff·mypy·프론트 린트·타입/빌드 통과. 실제 PostgreSQL 구 스키마 이관·제약조건·권한·스냅샷 보호, Redis/Celery 임시 작업의 성공·실패·재시도·취소, 새 환경의 DB/파일 백업·복구 검증 통과. 기존 Starlette/httpx 사용 중단 예정 경고 1건은 남아 있다.
