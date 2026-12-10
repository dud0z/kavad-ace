import type { CollectionForm } from "../lib/collectionRules";
import { inputClass, labelTextClass } from "../lib/styles";

/** 수집 화면과 프로파일 편집에서 같은 검색 조건과 단위를 사용한다. */
export function CollectionRuleFields({ value, onChange, prefix, disabled = false }: {
  value: CollectionForm; onChange: (form: CollectionForm) => void; prefix: string; disabled?: boolean;
}) {
  const fields: { key: keyof CollectionForm; label: string; placeholder: string; numeric?: boolean }[] = [
    { key: "organism", label: "생물종 / 유기체 (Organism)", placeholder: "예: Gallus gallus" },
    { key: "protein_name", label: "단백질명 (Protein Name)", placeholder: "예: ubiquitin" },
    { key: "gene", label: "유전자명 (Gene)", placeholder: "예: SCAP" },
    { key: "extra_terms", label: "추가 키워드 (선택)", placeholder: "쉼표로 구분" },
    { key: "length_min", label: "최소 길이 (aa)", placeholder: "제한 없음", numeric: true },
    { key: "length_max", label: "최대 길이 (aa)", placeholder: "제한 없음", numeric: true },
  ];
  return <div className="grid grid-cols-1 min-[400px]:grid-cols-2 gap-2">
    {fields.map(field => <div key={field.key} className="min-w-0">
      <label htmlFor={`${prefix}-${field.key}`} className={labelTextClass}>{field.label}</label>
      <input id={`${prefix}-${field.key}`} className={`${inputClass} w-full`} disabled={disabled}
        type={field.numeric ? "number" : "text"} min={field.numeric ? 1 : undefined} max={field.numeric ? 1_000_000_000 : undefined}
        step={field.numeric ? 1 : undefined} value={value[field.key]} placeholder={field.placeholder}
        onChange={event => onChange({ ...value, [field.key]: event.target.value })} />
    </div>)}
  </div>;
}
