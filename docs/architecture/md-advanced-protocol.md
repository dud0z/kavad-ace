# 고급 MD 프로토콜

웹의 접이식 고급 설정은 `GET /api/runs/{run_id}/md-protocol`에서 기본값·단위·입력 검증 규칙을 읽는다. 실행과 내보내기는 기존 요청의 `protocol` 객체를 사용하며, 누락한 항목에는 서버 기본값을 채운다. DB 테이블은 변경하지 않는다.

| 필드 | 단위 | 기본값 |
|---|---|---:|
| ph | 전처리 수소 추가 pH | 7.0 |
| padding_nm | nm | 1.0 |
| ionic_strength_molar | M | 0.15 |
| nonbonded_cutoff_nm | nm | 1.0 |
| timestep_fs | fs | 2.0 |
| report_interval | steps | 1000 |
| nvt_equilibration_ps | ps | 100 |
| npt_equilibration_ps | ps | 100 |
| pressure_bar | bar | 1.0 |

실행 시간(ns)은 **본 계산 구간**이다. 에너지 최소화 → NVT → NPT → 본 계산 순서로 진행하며, 평형화 시간 0은 해당 단계를 생략한다. NPT에서 MonteCarloBarostat를 추가하고 상태를 보존해 Context를 다시 초기화한다. NPT 평형화를 사용하면 본 계산에서도 압력 조절을 유지한다. 지정한 시간만으로 실제 평형화 완료를 보장하지 않는다.

평형화 동안에는 결과 reporter를 붙이지 않는다. 본 계산 직전에 시간·스텝 수를 0으로 초기화하고, 그 시점의 프레임을 RMSD 기준으로 사용한다. 요청 시간은 타임스텝 단위로 반올림하므로 실제 시간은 결과와 폼의 계산값에 표시된다. 진행 상태는 각 단계의 스텝 수·시간을 보고하며 평형화에도 취소 확인을 적용한다.

요청값은 Job.params_json 및 패키지 manifest의 recommended_parameters.protocol, 실제 사용값은 md_summary.json의 protocol에 저장된다. 외부 CLI도 동일 검증 코드를 사용하며 `--help`에 표시된 옵션으로 변경할 수 있다. 새 패키지의 가져오기는 프로토콜 존재·유한수·타임스텝·리포트 간격과 프레임 시각의 일치를 검증한다. 기존 패키지는 계속 가져올 수 있으며, 설정이 없는 과거 결과는 ‘미기록’으로 표시한다. 기존 어댑터를 protocol 없이 직접 호출한 경우는 호환성을 위해 평형화 없는 이전 동작을 유지한다.

AMBER14/TIP3P, PME, HBonds, LangevinMiddle 및 마찰 계수는 현재 모델 구성으로 고정되어 있으며 UI에도 이를 명시한다. 처리 한도는 원본 프레임 100,000개다. 초과 시 요청을 거부하고 간격 변경을 안내하며 결과를 자동으로 잘라내지 않는다.

출처가 확인되지 않은 자유 변이 생성은 지원하지 않는다. 비교에는 공개된 비병원성 변이 구조를 별도 입력한다. `applyMutations` 등 미지원 설정은 조용히 무시하지 않고 API에서 거부한다.

참고: [OpenMM MonteCarloBarostat](https://docs.openmm.org/latest/api-python/generated/openmm.openmm.MonteCarloBarostat.html), [Context 상태·시간 관리](https://docs.openmm.org/latest/api-python/generated/openmm.openmm.Context.html), [PDBFixer](https://github.com/openmm/pdbfixer).

