import type { CollectionRules } from "../types";

export interface CollectionForm {
  organism: string; protein_name: string; gene: string;
  length_min: string; length_max: string; extra_terms: string;
}

export function collectionForm(rules: CollectionRules = {}): CollectionForm {
  return {
    organism: rules.organism ?? "", protein_name: rules.protein_name ?? "", gene: rules.gene ?? "",
    length_min: String(rules.length_min ?? rules.length_range?.[0] ?? ""),
    length_max: String(rules.length_max ?? rules.length_range?.[1] ?? ""),
    extra_terms: (rules.extra_terms ?? []).join(", "),
  };
}

export const splitTerms = (text: string) => text.split(",").map(value => value.trim()).filter(Boolean);
export function collectionParams(form: CollectionForm) {
  return {
    organism: form.organism.trim(), protein_name: form.protein_name.trim(), gene: form.gene.trim(),
    length_min: form.length_min.trim() ? Number(form.length_min) : undefined,
    length_max: form.length_max.trim() ? Number(form.length_max) : undefined,
    extra_terms: splitTerms(form.extra_terms),
  };
}

export function collectionRangeError(form: CollectionForm): string | null {
  const { length_min: min, length_max: max } = collectionParams(form);
  if ([min, max].some(value => value !== undefined && (!Number.isInteger(value) || value < 1 || value > 1_000_000_000))) {
    return "서열 길이는 1~1,000,000,000 사이의 정수로 입력하세요.";
  }
  return min !== undefined && max !== undefined && min > max ? "최소 길이가 최대 길이보다 큽니다." : null;
}
