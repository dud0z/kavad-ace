import type { ReactNode } from "react";
import { Settings2 } from "lucide-react";
import { Button } from "./ui";

/**
 * 모듈의 주 행동: 설정 대화상자를 열어 실행한다. 모든 모듈이 같은 이름 규칙("○○ 설정·실행")과 자리를 쓴다.
 * 결과가 아직 없으면 화면에서 가장 눈에 띄는 버튼으로, 결과가 있으면 결과를 가리지 않는 보조 버튼으로 둔다.
 * 실행을 맡긴 뒤에는 같은 자리에서 지금 상태를 알리고 설정을 다시 볼 수 있게 한다.
 */
export function RunSetupButton({ label, activeLabel, emphasized = false, icon, onClick, className }: {
  label: string;
  /** 대기·실행 중일 때의 상태 문구. 예: "예측 실행 중" */
  activeLabel?: string | null;
  /** 아직 결과가 없어 이 행동이 다음 할 일일 때 */
  emphasized?: boolean;
  icon?: ReactNode;
  onClick: () => void;
  className?: string;
}) {
  return <Button variant={emphasized && !activeLabel ? "primary" : "tertiary"} size="xs" icon={icon ?? <Settings2 />}
    aria-haspopup="dialog" onClick={onClick} className={className}>
    {activeLabel ? `${activeLabel} · 설정 보기` : label}
  </Button>;
}
