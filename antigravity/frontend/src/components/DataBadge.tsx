import { FlaskConical, Lock, SquareDashed } from "lucide-react";
import { Badge } from "./ui";

/**
 * 결과를 그대로 쓰면 안 되는 데이터의 표시. 화면마다 다른 말(MOCK·예시·Restricted·반출 차단)을 쓰지 않고
 * 세 가지 이름으로만 부른다. 색만이 아니라 아이콘과 글자로 함께 전달한다.
 */
const KINDS = {
  sample: { label: "샘플 데이터", short: "샘플", icon: FlaskConical,
    title: "실제 조회·계산 결과가 아닌 샘플입니다. 연구 결과로 사용할 수 없습니다." },
  restricted: { label: "내보내기 제한", short: "제한", icon: Lock,
    title: "이용 약관상 재배포할 수 없는 데이터입니다. 내려받기와 내보내기에서 제외됩니다." },
  placeholder: { label: "자리표시자", short: "자리표시자", icon: SquareDashed,
    title: "계산한 값이 아니라 자리를 채운 값입니다. 연구 판단에 사용할 수 없습니다." },
} as const;
export type DataKind = keyof typeof KINDS;

export function DataBadge({ kind, size = "full", detail, title, className }: {
  kind: DataKind;
  /** full: 이름 전체, short: 좁은 표 칸용 줄임말, icon: 아이콘만(이름은 화면 낭독기와 툴팁으로 제공) */
  size?: "full" | "short" | "icon";
  /** 이름 뒤에 붙이는 상황 설명. 예: "모드", "포함 · 다운로드 차단" */
  detail?: string;
  title?: string;
  className?: string;
}) {
  const { label, short, icon: Icon, title: fallback } = KINDS[kind];
  return <Badge tone="warning" title={title ?? fallback} className={className}>
    <Icon aria-hidden />
    {size === "icon" ? <span className="sr-only">{label}</span> : `${size === "short" ? short : label}${detail ? ` ${detail}` : ""}`}
  </Badge>;
}
