import { Component, type ReactNode } from "react";
import { RefreshCw } from "lucide-react";
import { Alert, Button, HelpTooltip } from "./ui";

/** 화면 렌더링 오류가 발생해도 저장된 데이터와 다른 분석의 탐색을 유지한다. */
export class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <Alert tone="danger" live="assertive" title="화면을 표시할 수 없습니다."
        action={<Button onClick={() => this.setState({ error: null })} icon={<RefreshCw />}>화면 다시 열기</Button>}>
        <div className="flex items-center gap-1">
          <p>화면을 다시 열거나 다른 분석을 선택해주세요.</p>
          <HelpTooltip label="화면 오류" content={<>
            <span className="block">화면을 다시 열어도 저장된 데이터는 변경하지 않습니다. 같은 오류가 계속되면 오류 상세를 확인해주세요.</span>
            <span className="block mt-1 break-words">오류 상세: {this.state.error.message}</span>
          </>} />
        </div>
      </Alert>
    );
  }
}
