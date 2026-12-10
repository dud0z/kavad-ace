/** 모든 페이지에서 같은 본문 대상으로 이동하고 키보드 초점을 전달한다. */
export function SkipLink() {
  return <a href="#main" onClick={event => {
    const main = document.getElementById("main");
    if (main) { event.preventDefault(); main.focus(); }
  }}
    className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[200] focus:rounded-md focus:bg-surface-inverse focus:px-4 focus:py-3 focus:text-label-md focus:text-fg-inverse">
    본문 바로가기
  </a>;
}
