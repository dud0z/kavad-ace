# KRDS UI 적용 기록 (2026-10-08)

프론트엔드 표현 계층에만 KRDS(디지털 정부서비스 UI/UX 가이드라인)를 적용한 작업의 기준과 결정 사항.
**도메인 로직·API 호출·데이터 처리·분석 결과 계산은 변경하지 않았다.** 바뀐 것은 마크업, 클래스, 접근성 속성, 레이아웃뿐이다.

## 기준 출처

- 토큰: `KRDS-uiux/krds-uiux` 저장소의 `resources/css/token/krds_tokens.css` (2024-12-09 생성본)
- 컴포넌트 수치: 같은 저장소의 `resources/css/component/component.css` (button, input, tab, table, modal, badge, critical-alerts)
- 서체: Pretendard GOV (`pretendard-gov@1.3.9`, OFL-1.1, Pretendard 원저작자 배포본). 가변 글꼴을 유니코드 범위별로 나눠 필요한 부분만 내려받는다.
- KRDS는 `html { font-size: 62.5% }`(1rem=10px)를 쓰지만, 이 앱은 Tailwind 기본(1rem=16px)이라 **px 기준으로 환산**했다.

## 토큰 구조 (`antigravity/frontend/src/index.css`)

| 계층 | 내용 | 예 |
|---|---|---|
| Primitive | KRDS light 팔레트 그대로 | `primary-50 #256ef4`, `gray-90 #1e2124`, `danger-60 #bd2c0f` |
| Semantic | 화면 역할 이름. 고대비 모드 도입 시 이 값만 재정의 | `surface`, `fg`, `fg-subtle`, `line`, `focus` |
| Typography | KRDS PC 크기, 모바일은 제목만 축소 | `text-body-sm`(15), `text-heading-sm`(19), 최소 `text-body-xs`(13) |
| Radius / Shadow | KRDS radius·alpha-shadow | `rounded-md`(6), `rounded-2xl`(12), `shadow-lg`(모달) |

Tailwind 기본 팔레트·글자 크기·radius·shadow는 `initial`로 지웠다. KRDS 토큰 밖의 값을 쓰면 클래스가 아무 효과도 내지 않으므로, 리뷰할 때 바로 드러난다.
`information` 계열은 클래스명을 줄이려고 `info`로 이름 붙였다.

## 컴포넌트 매핑

| 기존 | KRDS 대응 | 구현 위치 |
|---|---|---|
| 카드(`Card`) | 카드형 콘텐츠 영역 | `components/ui.tsx` |
| 버튼 5종(primary/success/secondary/ghost/danger) | primary / secondary / tertiary / text 버튼 + danger(확장) | `Button`, `LinkButton` |
| 버튼 크기 | xsmall 32 · small 40 · medium 48px | `size="xs"｜"sm"｜"md"` |
| 상태 배지 | badge (lighter 채움형) | `Badge` — tone: gray·primary·secondary·info·success·warning·danger |
| 경고/안내 박스 | critical alerts 계열 배너 | `Alert` (`compact` = 한 줄형) |
| 토스트 | 알림 (좌측 상태 막대 + 아이콘) | `context/Toast.tsx` |
| 모달 | modal (dim alpha-black75, radius 12, 제목 heading-medium) | `Modal` — 네이티브 `<dialog>` |
| 파이프라인 단계 | 탭(fill형) + 단계 상태 | `PipelineStepper` |
| Step 1 하위 화면 | 탭(line형, 활성 secondary-70 하단선) | `Tabs`, `TabPanel` |
| 프리셋 선택 버튼 | 토글 버튼 (`aria-pressed`) | `ToggleChip` |
| 입력·셀렉트·텍스트영역 | text input small(40px), 테두리 gray-60 → 활성 primary-50 → 오류 danger-50 | `lib/styles.ts` `inputClass`, `textareaClass` |
| 데이터 표 | data table (헤더 secondary-5, 구분선 gray-20) | `lib/styles.ts` `tbl` |
| 헤더 | 헤더 (흰 배경 + 하단 구분선) | `Navbar` |
| 바로가기 | 건너뛰기 링크 "본문 바로가기" | `App.tsx` |

## 레이아웃: 스크롤 최소화 (사용자 요청 반영)

- **데스크톱(lg ≥ 1024px)은 화면 높이에 맞춘 작업대형**이다. 헤더(한 줄)와 단계 탭은 높이가 고정되고, 아래 패널이 남은 높이를 채운다. 긴 내용은 **각 영역 안에서만** 스크롤된다(표, MSA, 후보 목록, 로그).
- **Step 1**은 하위 탭 4개로 나눴다: 데이터 수집 / 숙주 정규화 / 정렬·CVV 비교 / 서열 목록. 서열 목록에서 '참조로'를 누르면 정렬 탭으로 이동한다.
- **Job Engine**은 단계 탭 옆의 요약 버튼(실행 중 작업과 진행률, 실패 수)으로 줄였다. 목록·상세·로그·재시도·취소는 대화상자에서 다룬다. 완료·실패 토스트는 기존과 같이 동작한다.
- **Step 2**: 한 줄 검색 막대 → [3D 뷰어 | 후보 목록 + 승인] 2단 구성. 뷰어는 남은 높이를 채우고, 패널 크기가 바뀌면 다시 그린다(ResizeObserver).
- **산출물**: [산출물 표 2/3 | 스냅샷 + 승인 이력 1/3].
- **MSA**: 눈금·참조·Consensus 행을 위에 고정해, 서열을 스크롤해도 비교 기준이 화면에 남는다.
- 측정 결과(mock 데이터): 1440×900과 1280×720에서 모든 화면(Step 1 하위 탭 4개, Step 2, 산출물)의 페이지 스크롤이 0이다. 이보다 낮은 화면에서는 본문 영역 전체가 스크롤되는 방식으로 대응한다.
- 모바일(< 1024px)은 자연스러운 세로 흐름을 유지한다. 다만 하위 탭과 3칸 단계 탭 덕분에 길이가 크게 줄었다. 375px 폭에서 가로 넘침은 없다.

## 접근성 (KRDS 접근성 가이드 · WCAG 2.2 AA)

- **포커스**: KRDS 방식(흰 2px outline + primary-50 4px 링)을 `:focus-visible`에만 적용한다. 스크롤 영역 안쪽은 링이 잘리지 않도록 안쪽 링(`focus-inset`)을 쓴다.
- **키보드**: 탭은 화살표·Home·End로 이동한다(roving tabindex, `hooks/useRovingTabs.ts`). 모달은 포커스를 가두고 Esc로 닫으며, 닫히면 열기 전 위치로 포커스를 되돌린다. 파일 업로드 입력은 `sr-only`로 숨겨 키보드 포커스를 유지한다(기존 `hidden`은 키보드 접근 불가). 스크롤 영역은 `tabIndex=0` + `role="region"` + 이름을 갖는다.
- **시맨틱**: 헤더에 `h1`을 두고 카드는 `h2`, 소제목은 `h3`로 계층을 정리했다. 표에는 `caption`(sr-only)과 `scope`를 달았다. 폼 필드는 `label for`/`fieldset`/`legend`로 묶고, 진행 막대는 `role="progressbar"`, 로그는 `role="log"`를 쓴다.
- **색만으로 구분하지 않기**: 상태 배지는 아이콘과 텍스트를 함께 쓴다. 토글은 체크 아이콘과 굵기로, MSA 변이 잔기는 굵게·밑줄로 표시한다. 알림·토스트는 스크린리더용 유형 라벨("오류:" 등)을 붙였다. 🔒 이모지는 자물쇠 아이콘과 숨김 텍스트로 바꿨다.
- **움직임 줄이기**: `prefers-reduced-motion`이면 애니메이션·전환을 끈다.
- **대비** (WCAG 계산):

| 조합 | 대비 |
|---|---|
| 본문 gray-90 / 흰색 | 16.18 |
| 보조 gray-70 / gray-5 | 7.95 |
| 메타 gray-60 / gray-5 | 5.77 |
| placeholder·MSA 갭 gray-50 / 흰색 | 4.51 |
| primary 버튼 흰 글자 / primary-50 | 4.55 |
| 배지 (각 tone 60 / tone 5) | 5.04 ~ 10.01 |
| 비활성 gray-50 / gray-20 | 2.94 (WCAG 1.4.3 비활성 요소 예외) |

- **자동 검사**: axe-core 4.10 (wcag2a/aa, 21a/aa, 22aa, best-practice)로 모든 단계, Step 1 하위 탭, 작업 엔진 대화상자, 프로젝트 생성 모달을 데스크톱(1440×900)과 모바일(375×812)에서 검사했다. 위반 0건.

## 의도적 차이 (KRDS 원안과 다른 점)

| 항목 | KRDS | 이 앱 | 이유 |
|---|---|---|---|
| 기본 본문 크기 | 17px (body-medium) | 15px (body-small), 메타 13px | 표·서열·로그 중심의 밀집 데이터 화면 |
| 배지 글자 | 15px | 13px | 표 행 안의 다중 배지 |
| danger 버튼 | 별도 변형 없음 | tertiary 형태 + danger 글자색 | 작업 취소처럼 되돌릴 수 없는 동작을 구분 |
| 포커스 | `*:focus` | `:focus-visible` | 마우스 클릭 시 링 노출을 줄임 (키보드는 동일) |
| MSA 눈금 숫자 | — | 11px, `aria-hidden` | 1ch 칸 위의 장식 눈금. 위치 정보는 상단 텍스트로 제공 |
| 3D 뷰어 색 | — | hex 직접 지정 (gray-40 / primary-50 / 흰 배경) | WebGL 캔버스는 CSS 변수를 읽지 못함 |

## 남은 과제

- KRDS **고대비(선명한 화면) 모드**와 글자 크기 조절: semantic 토큰은 준비되어 있다. `[data-krds-mode]`에서 값을 재정의하고 헤더에 전환 버튼을 두면 된다.
- 위 최초 적용 기록의 화면·검사 결과는 2026-10-08 기준이다. 이후 변경은 아래 기록을 참고한다.

## 2026-10-20 미커밋 UI 정리

- 공식 [툴팁](https://www.krds.go.kr/html/site/component/component_08_05.html), [토스트](https://www.krds.go.kr/html/site/component/component_12_05.html), [버튼](https://www.krds.go.kr/html/site/component/component_05_02.html) 가이드라인을 확인했다. 기존 색상·서체·입력·표 토큰을 재사용했다.
- 접속·보안/감사 검색, 외부 파일 교환, Step 3/4, 3D 뷰어의 부가 설명은 제목·레이블·작업 버튼 옆 `?` 도움말로 정리했다. 입력 오류·조회 실패는 관련 컨트롤 가까이에 유지한다.
- 저장 실패·삭제 대기·예시 데이터·자리표시자 상태는 짧은 배지로 남기고 상세 설명을 도움말로 제공한다. 작업 결과 메시지는 토스트로 전환했다. 자리표시자의 연구 판단 사용 금지는 배지에도 명시한다.
- 잔기 선택의 기본 조작법은 표 제목의 도움말에 통합했다. 선택한 경우에만 선택 위치·필터 상태와 선택 행 보기/해제 컨트롤을 표시한다. 반복 선택 메시지는 화면 낭독용 상태 영역과 도움말로 제공한다.
- 토스트는 열린 네이티브 모달 내부로 옮겨 상위 레이어와 접근성 범위에서 표시하고, 모달을 닫으면 본문으로 복귀한다. 고정 위치이므로 콘텐츠를 밀어내지 않는다.
- 검증은 사용자 DB·외부 분석 엔진에 연결하지 않는 UI fixture와 컴포넌트 테스트로 수행했다. 보안 관리, 파일 교환, Step 3/4 데스크톱 화면과 375px 모바일 파일 교환 화면을 확인했다. 실제 구조 렌더링·분석 결과 정확성이나 전체 KRDS 적합성 인증을 뜻하지 않는다.
- 수정 전 파일과 검증 스크린샷은 로컬 `backup/krds-ui-20261020-before/`에 보관했다. Git에는 포함하지 않는다.

## 2026-11-01 결과 중심 홈 대시보드

- [KRDS 공식 UI Kit](https://github.com/KRDS-uiux/krds-uiux)의 컴포넌트 체계와 기존 프로젝트 토큰을 참조했다. 검색 입력·셀렉트·버튼·탭·배지·데이터 표를 재사용한다. 로그인 후 기본 탭은 **분석 결과**이며 기존 작업 목록은 별도 탭으로 유지한다. 공지와 관리 현황은 결과 영역 아래에 배치한다.
- 프로젝트마다 **현재 결과가 가장 최근에 등록된 회차 하나**를 표시한다. 현재 B/T 배치와 현재 대표구조·성공한 예측 구조의 등록일을 사용한다. 생성만 한 새 회차가 이전 결과를 가리지 않으며, 진행·대기 작업은 소속 회차 링크로 따로 표시한다. 회차 간 B/T 결과는 합치지 않는다.
- `GET /api/dashboard/results`는 인증된 공동 프로젝트 목록을 검색·프로파일·등록 상태로 필터링하고 10개씩 표시한다. 상단 숫자는 같은 필터 범위의 프로젝트 수이며, 서로 다른 프로젝트의 잔기 수를 합산하지 않는다. 조회 실패는 빈 결과와 구분하고 재시도를 제공한다.
- 홈·회차 요약·상세 API의 양성 잔기 집계는 `services/result_projection.py`를 공통으로 사용한다. 식별자는 **체인 + 원본 잔기 번호 + 삽입 코드**이며, 같은 좌표의 중복은 마지막 등록 행을 사용한다. B·T 동시는 두 집합의 교집합, 전체 양성 잔기는 합집합이다. 자리표시자는 양성 집계에서 제외한다. 현재 배치 ID가 바뀌면 회차의 `data_version`도 갱신한다.
- 홈은 실제 0개, 미등록, 확인 필요를 구분한다. T-cell 배치가 자리표시자인 경우 T와 동시 해당 수치를 확정된 0개로 표시하지 않는다. **B·T 모두 등록**은 결과 존재 여부이며 분석 전체의 완료·적합성 판정이 아니다. 샘플·외부 자료·실행 결과·출처 미확인·자리표시자는 저장된 결과와 작업 이력으로 구분하며 현재 실행 모드로 과거 결과를 추정하지 않는다.
- 프로젝트명과 결과 보기 링크는 해당 결과 회차로 이동한다. 구조는 Step 2/3, B·T 동시 수치는 Step 4의 `both` 필터로 연결한다. `/work?project=…&run=…&tab=step4&filter=both`처럼 전달하며 저장된 이전 탭보다 우선한다. 새로고침·복사 링크에도 선택을 유지하고, 다른 프로젝트·회차를 고르면 직행 정보를 해제한다.
- 표의 제목·행/열 머리글·이름 있는 스크롤 영역과 입력 레이블을 제공한다. 좁은 화면에서는 표 내부만 가로로 스크롤하며 첫 열의 프로젝트명으로도 상세에 진입할 수 있다. 브라우저에서 실제 CSS 폭 1393px·989px·393px·277px의 페이지 가로 넘침이 없음을 확인했다. 393px에서 Tab → Enter로 상세 진입, 동시 해당 링크의 단일 좌표 표시, 새로고침 후 필터 유지, 미등록 필터를 확인했다.
- 검증: 격리 SQLite DB·저장소와 화면용 좌표 데이터를 사용했다. 전체 백엔드 188건·프론트엔드 168건과 최종 UI 보완에 대한 프론트엔드 33건 회귀 검사를 통과했다. Ruff·mypy·TypeScript·Oxlint·프로덕션 빌드도 통과했다. 실제 PostgreSQL 데이터·외부 분석 엔진·배포 환경 및 전체 접근성 인증 검사는 이번 검증 범위가 아니다. 화면 검증 자료는 로컬 `backup/dashboard-desktop.jpg`에 보관한다.
