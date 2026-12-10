# mockup-test 전용 공개 데이터셋

사람 유비퀴틴의 공개 구조 **RCSB PDB 1UBQ**를 목업 테스트용으로 제공한다. 76개 잔기로 구성된 체인 A와 공식 메타데이터, 원본 PDB 파일을 사용한다.

- 원본: https://www.rcsb.org/structure/1UBQ
- 구조 DOI: https://doi.org/10.2210/pdb1UBQ/pdb
- 논문: Vijay-Kumar, S., Bugg, C.E., Cook, W.J. (1987), *Structure of ubiquitin refined at 1.8 A resolution*, J. Mol. Biol. 194:531–544. https://doi.org/10.1016/0022-2836(87)90679-6
- PDB 원본 및 API 데이터: CC0 1.0. https://www.rcsb.org/pages/policies
- 원본 URL·수집 시각·파일 크기·SHA-256: `data/1ubq/manifest.json`

## 적용

기존 `kavad-mockup-test`를 실행하고 관리자 `uiadmin`을 생성한 상태에서 저장소 루트의 PowerShell로 실행한다.

```powershell
pwsh -File scripts/seed_mockup_test.ps1
```

관리자 이름이 다르면 `-OwnerUsername 계정이름`을 지정한다. 기존 관리자 비밀번호나 권한은 변경하지 않는다.

http://localhost:5180/work 에서 **[목업 테스트 전용] 공개 유비퀴틴 · 1UBQ** 프로젝트를 선택한다.

- Step 1 → 서열 목록: 공개 RCSB 레코드 1건. NCBI 레코드로 출처를 바꾸지 않는다.
- Step 1 → 정렬·CVV 비교: 해당 레코드를 동일한 공개 참조와 내장 정렬기로 비교한 결과. 신규·변형 서열을 만들지 않는다.
- Step 2: 원본 1UBQ 3D 구조, 체인 A, 공식 실험법·해상도·출처. 대표구조는 자동 승인하지 않는다.
- 산출물·이력: 원본 구조, 메타데이터, 출처·체크섬, FASTA, 정렬 JSON 다운로드.
- 관리자 → 전체 작업·감사: 데이터 적재·정렬 완료 이력과 전용 적재 감사 기록.
- Step 3·4: 이 데이터셋에는 구조 예측·에피토프 결과가 없으므로 빈 상태로 표시한다. 실험 구조의 B-factor를 pLDDT로 바꾸거나 예측 점수를 만들어 채우지 않는다. 기존 mock 분석 실행 버튼은 이 공개 데이터셋의 재현 경로가 아니다.

## Step 3·4 공개 예측 결과

같은 적재 명령은 **[목업 테스트 전용] 공개 예측 결과 · 닭 SCAP 7LKH** 프로젝트도 추가한다. 기존 1UBQ 프로젝트는 유지한다. 이 프로젝트에서는 Step 3 구조·신뢰도 표와 Step 4 B-cell 결과·3D 강조를 볼 수 있다. 기본 판정은 기존 화면의 raw 점수 기준 0.25이며 원본 CSV에는 해당 판정 열이 없다. T-cell 결과는 공개 원본에 없어 비워 둔다.

- 공식 제공처: https://github.com/Magnushhoie/DiscoTope-3.0
- 고정 커밋: `35d9f2e55f97eaba2a7acefbc394db58fb9670bc`
- Step 3: 공식 `data/test_set_af2.zip`의 `test_set_af2/7lkh_A.pdb` (AlphaFold2). 원본 CA B-factor에서 pLDDT를 읽는다. 원본에 pTM·PAE가 없어 미확인으로 표시한다.
- Step 4: 공식 `output/7lkh/output/7lkh_A_discotope3.csv`. 원본 점수와 RSA를 보존한다. 실험 구조용 CSV의 고정 pLDDT 100은 신뢰도 값으로 사용하지 않고, 대응하는 공개 AlphaFold2 구조의 실제 pLDDT를 표시한다.
- RCSB 대상·생물종 확인: https://www.rcsb.org/structure/7LKH (닭 SCAP).
- 논문: Høie et al. (2024), *DiscoTope-3.0: improved B-cell epitope prediction using inverse folding latent representations*. https://doi.org/10.3389/fimmu.2024.1322712
- 코드·데이터 라이선스: CC BY-NC 4.0. 원본 `LICENSE`를 보관한다. 대학 캡스톤의 비상업적 목업 테스트용이다.

실험 구조와 공개 예측 구조는 같은 286개 잔기를 포함하지만 번호가 다르다. 모든 잔기 코드가 순서대로 정확히 일치하는지 검사한 다음, Step 4 결과를 화면의 예측 구조 좌표로 표시한다. 원본 CSV·구조와 `source_to_prediction_residues.json`을 산출물로 남겨 원본 체인·번호를 확인할 수 있다. 일대일 대응이 깨지거나 원본 체크섬이 다르면 적재를 거부한다. 새 서열·예측값을 생성하거나 예측 도구를 실행하지 않는다.

이미 실행 중인 이전 Docker 이미지라면 변경된 조회·표시 코드를 반영하도록 `kavad-mockup-test`의 API·워커·프론트엔드를 먼저 다시 빌드한다. fixture 데이터는 여전히 mockup-test 전용 적재 명령으로만 추가한다.

2026-10-20 검증: fixture·격리 테스트 11건, 프론트엔드 전체 150건, 백엔드 공개 결과 조회·관리자·인증 회귀 34건 통과. Ruff·mypy·프론트엔드 lint·TypeScript·빌드를 확인했다. 실제 mockup-test DB에서 두 프로젝트의 중복 방지·출처·파일 체크섬과 공개 예측 286개 잔기의 좌표 대응을 검증했다. 적재한 조회 응답을 실제 React/Mol* 컴포넌트로 읽기 전용 렌더링해 구조·표·미확인 지표와 행 선택에 따른 3D 강조도 확인했다. 이 브라우저 점검은 계정 비밀번호를 변경하거나 인증을 우회하지 않는다.

## 격리와 재실행

호스트 스크립트가 프로젝트 이름, 전용 네트워크, PostgreSQL·산출물 볼륨, mock 모드, DB 연결 대상을 확인한다. Python 적재 명령도 전용 실행 표시와 mock 환경을 검사한다. 다른 프로젝트에서는 적재를 거부한다.

이 폴더는 API·프론트엔드 Docker 빌드 컨텍스트 밖에 있다. 기본 프로파일 시드·운영 자동 적재·API 엔드포인트는 추가하지 않는다. 원본을 임시로 mockup-test API 컨테이너에 복사하고, 실제 화면 파일은 기존 mockup-test 전용 산출물 볼륨에 보관한다. 재빌드 후에도 DB와 볼륨이 유지되면 데이터가 남는다.

같은 명령을 반복하면 기존 프로젝트·회차를 재사용하고 파일 무결성만 확인한다. 기존 프로젝트·승인·사용자 데이터는 삭제하거나 덮어쓰지 않는다. 원본 fixture와 저장 파일이 변경됐다면 오류로 알린다.

검증 명령:

```powershell
python -m pytest -q mockup-test/test_seed.py
```
