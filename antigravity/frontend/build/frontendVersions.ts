import { readFileSync } from "node:fs";

// 의존성 범위가 아니라 이번 빌드에 설치된 패키지의 실제 버전만 전달한다.
const packages = [
  ["react", "React", "화면 구성"],
  ["react-dom", "React DOM", "브라우저 렌더링"],
  ["typescript", "TypeScript", "타입 검사"],
  ["vite", "Vite", "개발 서버·프로덕션 빌드"],
  ["tailwindcss", "Tailwind CSS", "화면 스타일"],
  ["molstar", "Mol*", "3D 구조 뷰어"],
  ["lucide-react", "Lucide React", "아이콘"],
  ["pretendard-gov", "Pretendard GOV", "화면 서체"],
] as const;

export function frontendVersions() {
  return {
    built_at: new Date().toISOString(),
    tools: [
      ...packages.map(([packageName, name, purpose]) => {
        const pkg = JSON.parse(readFileSync(new URL(`../node_modules/${packageName}/package.json`, import.meta.url), "utf8")) as { version: string };
        return { name, purpose, version: pkg.version };
      }),
      { name: "Node.js", purpose: "프론트엔드 빌드 실행 환경", version: process.versions.node },
    ],
  };
}
