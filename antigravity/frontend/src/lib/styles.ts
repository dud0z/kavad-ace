/**
 * KRDS 폼·표 공통 클래스. 컴포넌트로 감싸기엔 가벼운 요소(input/select/table)는 클래스 묶음으로 공유한다.
 * 수치는 KRDS component.css의 --krds-input--*, --krds-table--data-* 를 따른다.
 */

/** 입력 필드(small: 높이 40px, 15px, radius 6px). 테두리 gray-60, 활성 primary-50, 오류 danger-50 */
/** 필터·검색·정렬을 제목·동작 버튼과 구분하는 옅은 바탕의 띠 */
export const filterBarClass = "shrink-0 flex flex-wrap items-end gap-x-4 gap-y-2 rounded-lg border border-line bg-surface-subtle px-3 py-2";
export const inputClass =
  "h-10 rounded-md border border-line-dark bg-surface px-3 text-label-sm text-fg " +
  "hover:border-gray-80 focus:border-focus " +
  "disabled:cursor-not-allowed disabled:border-gray-30 disabled:bg-surface-disabled disabled:text-fg-disabled " +
  "aria-[invalid=true]:border-danger-50";

/** 여러 줄 입력. 높이 고정 대신 rows로 조절 */
export const textareaClass =
  "rounded-md border border-line-dark bg-surface px-3 py-2 text-label-sm text-fg " +
  "hover:border-gray-80 focus:border-focus " +
  "disabled:cursor-not-allowed disabled:bg-surface-disabled disabled:text-fg-disabled " +
  "aria-[invalid=true]:border-danger-50";

/** 입력 위 라벨 텍스트 */
export const labelTextClass = "block text-label-sm font-medium text-fg mb-1.5";

/** 체크박스·라디오 (20px) */
export const checkClass = "size-5 shrink-0 cursor-pointer disabled:cursor-not-allowed";

/** 데이터 표 (KRDS data table: 헤더 secondary-5 배경, 본문 구분선 gray-20) */
export const tbl = {
  /** 가로 스크롤 영역. 키보드로도 스크롤할 수 있게 tabIndex={0}과 aria-label을 함께 준다 */
  wrap: "relative overflow-auto rounded-lg border border-line bg-surface focus-inset",
  table: "w-full border-collapse text-left text-body-sm",
  thead: "bg-secondary-5 text-fg-bolder",
  th: "px-3 py-2.5 text-label-sm font-bold whitespace-nowrap border-b border-secondary-10",
  tr: "border-b border-line last:border-b-0",
  td: "px-3 py-2.5 align-middle text-fg-subtle",
};

/** 본문 내 텍스트 링크 */
export const linkClass = "text-link underline underline-offset-2 hover:text-primary-70 rounded-xs";
