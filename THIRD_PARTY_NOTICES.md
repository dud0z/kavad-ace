# Third-Party Licenses & Dataset Notices

본 저장소 자체 소스코드·설정·문서에는 루트 [LICENSE](LICENSE) (MIT License)가 적용됩니다.  
다만 아래 외부 데이터셋, 공개 테스트 픽스처, 외부 분석 엔진, 폰트 및 디자인 자원은 **각 원저작자·제공처의 원 라이선스 및 이용 약관을 그대로 따르며**, 루트 MIT 라이선스의 적용 범위에서 제외됩니다. 특히 `mockup-test/data/7lkh/`와 `antigravity/backend/fixtures/discotope/`의 데이터는 **CC BY-NC 4.0 (비상업적 용도 한정)**이므로 상업적 판매·이용 허용 범위에 포함되지 않습니다.

---

## 1. 저장소 내 포함 공개 데이터셋 및 픽스처

| 경로 | 출처 | 원 라이선스 / 조건 | 비고 |
|---|---|---|---|
| `mockup-test/data/1ubq/` | RCSB PDB Entry `1UBQ` (Vijay-Kumar et al., 1987) | **CC0 1.0 Universal** | [RCSB PDB Policies](https://www.rcsb.org/pages/policies) |
| `mockup-test/data/7lkh/`<br>`antigravity/backend/fixtures/discotope/` | DiscoTope-3.0 공개 벤치마크 출력 (Høie et al., 2024) | **CC BY-NC 4.0** (비상업적 학술 용도) | 원본 `mockup-test/data/7lkh/LICENSE` 보존 |
| `antigravity/backend/fixtures/ncbi/`<br>`antigravity/backend/fixtures/rcsb/` | NCBI Entrez Protein / RCSB PDB 공개 API 응답 녹화본 | 각 공공 DB 정책 준수 | 오프라인 회귀 테스트(`ADAPTER_MODE=mock`) 전용 |

---

## 2. 컨테이너 빌드·런타임 연동 외부 도구 및 라이브러리

| 도구 / 라이브러리 | 용도 | 원 라이선스 |
|---|---|---|
| **DiscoTope-3.0** (`Magnushhoie/DiscoTope-3.0`) | Step 4 B-cell 에피토프 예측 | **CC BY-NC 4.0** (비상업적 용도) |
| **MHCFlurry** | Step 4 T-cell 결합 친화도 예측 | Apache License 2.0 |
| **OpenMM / PDBFixer / MDTraj** | Step 3 분자 동역학(MD) 시뮬레이션 및 궤적 분석 | MIT / LGPL-2.1+ |
| **MAFFT** | Step 1 다중 서열 정렬(MSA) | BSD License |
| **Biopython** | 서열·구조 파싱 및 내장 정렬 | Biopython License / BSD-3-Clause |
| **Mol\*** (`molstar`) | 3D 단백질 구조·에피토프 시각화 | MIT License |
| **Pretendard GOV** | 한국어 공공 웹 타이포그래피 | SIL Open Font License 1.1 (OFL-1.1) |
| **KRDS UI/UX 가이드라인** | 디자인 토큰 및 접근성 기준 참고 | 대한민국 디지털 정부서비스 UI/UX 가이드라인 참고 |

---

## 3. 사용자 업로드 외부 데이터 주의사항

- **GISAID 데이터:** 본 저장소는 어떠한 GISAID 원시 서열 데이터도 포함하거나 재배포하지 않습니다. 사용자가 본인의 적법한 이용 권한으로 업로드한 GISAID 자료는 `restricted` 플래그로 격리되며, 플랫폼의 외부 다운로드 및 내보내기 경로에서 차단됩니다.
- **기관 명칭 및 비상업적 고지:** 본 소프트웨어는 대학 학부 캡스톤 디자인 과제로 개발된 비영리·비실험(in silico) 학술 도구이며, 국가첨단백신개발센터(KAVAD)의 공식 운영 서비스가 아닙니다.
