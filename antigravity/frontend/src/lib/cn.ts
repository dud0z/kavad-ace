import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

/**
 * KRDS 타이포 토큰(text-body-sm 등)을 글자 크기로 인식시킨 tailwind-merge.
 * 등록하지 않으면 text-fg(색상)와 같은 그룹으로 오인해 한쪽을 지운다.
 */
const twMerge = extendTailwindMerge({
  extend: {
    theme: {
      text: [
        "heading-lg", "heading-md", "heading-sm", "heading-xs", "heading-xxs",
        "body-lg", "body-md", "body-sm", "body-xs",
        "label-md", "label-sm", "label-xs",
      ],
    },
  },
});

export const cn = (...inputs: ClassValue[]) => twMerge(clsx(inputs));
