import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
// KRDS 기본 서체 Pretendard GOV (가변, 유니코드 범위별 분할 로드)
import "pretendard-gov/dist/web/variable/pretendardvariable-gov-dynamic-subset.css";
import "./index.css";
import App from "./App.tsx";
import { ToastProvider } from "./context/Toast";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { AuthGate } from "./components/AuthGate";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ToastProvider>
      <ErrorBoundary><AuthGate><App /></AuthGate></ErrorBoundary>
    </ToastProvider>
  </StrictMode>,
);
