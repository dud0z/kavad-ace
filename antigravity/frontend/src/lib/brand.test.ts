import { expect, it } from "vitest";
import source from "../../index.html?raw";
import manifestSource from "../../package.json?raw";
import lockSource from "../../package-lock.json?raw";
import { PLATFORM_FULL_NAME, PLATFORM_KOREAN_NAME, PLATFORM_NAME } from "./brand";

it("정적 페이지 제목·설명을 공통 명칭과 일치시킨다", () => {
  const page = new DOMParser().parseFromString(source, "text/html");
  expect(PLATFORM_NAME).toBe("KAVAD-ACE");
  expect(page.title).toBe(`${PLATFORM_NAME} · ${PLATFORM_KOREAN_NAME}`);
  const description = page.querySelector('meta[name="description"]')?.getAttribute("content");
  for (const name of [PLATFORM_NAME, PLATFORM_FULL_NAME, PLATFORM_KOREAN_NAME]) expect(description).toContain(name);
});

it("패키지와 잠금 파일의 프로젝트 이름을 일치시킨다", () => {
  const manifest = JSON.parse(manifestSource);
  const lock = JSON.parse(lockSource);
  expect(manifest.name).toBe("kavad-ace-frontend");
  expect(lock.name).toBe(manifest.name);
  expect(lock.packages[""].name).toBe(manifest.name);
});
