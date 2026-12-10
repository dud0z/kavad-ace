import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import { frontendVersions } from "./build/frontendVersions.ts";

export default defineConfig({
  define: { __FRONTEND_VERSIONS__: JSON.stringify(frontendVersions()) },
  plugins: [react()],
  test: {
    environment: "jsdom",
    environmentOptions: { jsdom: { url: "http://localhost/" } },
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    pool: "threads",
  },
});
