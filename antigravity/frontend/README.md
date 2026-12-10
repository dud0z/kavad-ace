# KAVAD-ACE 프런트엔드

**Antigen Candidate Evaluation Platform · 항원 후보 평가 플랫폼**

React + TypeScript + Vite + Tailwind CSS + Mol* 기반 웹 UI입니다. 전체 구성·실행 방법은 [구현 README](../README.md)를 참고하세요.

## 로컬 개발

이 디렉터리에서 실행합니다. 기본 API 주소는 `http://127.0.0.1:8000`이며, `VITE_API_TARGET` 환경변수로 변경할 수 있습니다.

```powershell
npm ci
npm run dev
```

## 검증

```powershell
npx tsc -p tsconfig.app.json --noEmit
npm run lint
npm test
npm run build
```

## 명칭

- 화면 공통 이름: `src/lib/brand.ts`
- 브라우저 제목·설명: `index.html`
- 공식 CI 원본: `public/brand/` — 기관명 `KAVAD`와 원본 이미지는 유지합니다.
- 기존 브라우저 저장소·세션·이벤트 식별자는 호환성을 위해 `kavad`를 유지합니다.
