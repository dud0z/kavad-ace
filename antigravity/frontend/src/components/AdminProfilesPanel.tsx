import { useState, type FormEvent, type ReactNode } from "react";
import { Plus, RefreshCw } from "lucide-react";
import { createAdminProfile, deleteAdminProfile, listAdminProfiles, updateAdminProfile, type AdminProfile, type AdminProfilePayload, type AdminProfileUpdate } from "../adminApi";
import { useToast } from "../context/toastContext";
import { useLoader } from "../hooks/useLoader";
import { collectionForm, collectionParams, collectionRangeError, splitTerms } from "../lib/collectionRules";
import { errorText } from "../lib/format";
import { inputClass, labelTextClass, tbl, textareaClass } from "../lib/styles";
import type { CollectionRules } from "../types";
import { CollectionRuleFields } from "./CollectionRuleFields";
import { LoadFeedback } from "./LoadFeedback";
import { Alert, Badge, Button, EmptyState, Modal, ModalActions } from "./ui";

export function AdminProfilesPanel() {
  const profiles = useLoader(listAdminProfiles, []);
  const toast = useToast();
  const [editing, setEditing] = useState<AdminProfile | "new" | null>(null);
  const [removing, setRemoving] = useState<AdminProfile | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const [removeError, setRemoveError] = useState<string | null>(null);
  const toggle = async (profile: AdminProfile) => {
    if (busy !== null) return;
    setBusy(profile.id);
    try {
      await updateAdminProfile(profile.id, { active: !profile.active });
      toast.success(`${profile.name} 프로파일을 ${profile.active ? "비활성화" : "활성화"}했습니다.`);
      await profiles.reload();
    } catch (error) { toast.error("프로파일 상태 변경 실패", errorText(error)); }
    finally { setBusy(null); }
  };
  const remove = async (event: FormEvent) => {
    event.preventDefault();
    if (!removing || busy !== null) return;
    setBusy(removing.id); setRemoveError(null);
    try {
      const result = await deleteAdminProfile(removing.id);
      toast.success(result.action === "deactivated" ? "연결된 프로젝트 이력을 보존하고 프로파일을 비활성화했습니다." : "프로파일을 삭제했습니다.");
      setRemoving(null);
      await profiles.reload();
    } catch (error) { setRemoveError(errorText(error)); }
    finally { setBusy(null); }
  };
  return <section aria-label="항원 프로파일 관리" className="space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div><h2 className="text-heading-sm font-bold">항원 프로파일 관리</h2>
        <p className="mt-1 text-body-sm text-fg-subtle">검색 조건과 기준 서열을 재사용할 수 있습니다. 기존 분석에 저장된 설정은 바뀌지 않습니다.</p></div>
      <div className="flex gap-2"><Button variant="tertiary" size="sm" icon={<RefreshCw />} busy={profiles.loading} onClick={() => void profiles.reload()}>새로고침</Button>
        <Button size="sm" icon={<Plus />} onClick={() => setEditing("new")}>새 프로파일 등록</Button></div>
    </div>
    <LoadFeedback resource={profiles} label="항원 프로파일" />
    {profiles.data?.length === 0 && <EmptyState>등록된 프로파일이 없습니다. 프로파일 없이도 자유 설정 프로젝트를 만들 수 있습니다.</EmptyState>}
    {Boolean(profiles.data?.length) && <div className="overflow-x-auto rounded-lg border border-line" tabIndex={0} role="region" aria-label="프로파일 목록 가로 스크롤">
      <table className={`${tbl.table} min-w-[1050px]`}><caption className="sr-only">항원 프로파일 목록</caption>
        <thead><tr>{["코드", "명칭", "타겟 단백질", "버전", "상태", "연결된 프로젝트 수", "작업"].map(label => <th key={label} scope="col" className={tbl.th}>{label}</th>)}</tr></thead>
        <tbody>{profiles.data?.map(profile => <tr key={profile.id} className={tbl.tr}>
          <td className={`${tbl.td} font-mono whitespace-nowrap`}>{profile.code}</td><td className={`${tbl.td} min-w-40`}>{profile.name}</td>
          <td className={tbl.td}>{profile.target_protein}</td><td className={tbl.td}>{profile.version}</td>
          <td className={tbl.td}><Badge tone={profile.active ? "success" : undefined}>{profile.active ? "활성" : "비활성"}</Badge></td>
          <td className={tbl.td}>{profile.project_count}</td>
          <td className={tbl.td}><div className="flex gap-1 whitespace-nowrap">
            <Button size="xs" variant="tertiary" disabled={busy !== null} aria-label={`${profile.code} 수정`} onClick={() => setEditing(profile)}>수정</Button>
            <Button size="xs" variant="tertiary" busy={busy === profile.id} disabled={busy !== null} aria-label={`${profile.code} ${profile.active ? "비활성화" : "활성화"}`} onClick={() => void toggle(profile)}>{profile.active ? "비활성화" : "활성화"}</Button>
            <Button size="xs" variant="text" disabled={busy !== null} aria-label={`${profile.code} 제거`} onClick={() => { setRemoving(profile); setRemoveError(null); }}>제거</Button>
          </div></td>
        </tr>)}</tbody>
      </table>
    </div>}
    {editing && <ProfileEditor profile={editing === "new" ? null : editing} onClose={() => setEditing(null)} onSaved={async () => { setEditing(null); await profiles.reload(); }} />}
    {removing && <Modal title="프로파일 제거 확인" onClose={() => { if (busy === null) setRemoving(null); }}>
      <form onSubmit={remove} className="space-y-3">
        <p className="font-bold">{removing.name} ({removing.code})</p>
        <p>{removing.project_count > 0 ? `연결된 프로젝트 ${removing.project_count}개가 있어 비활성화(신규 선택 숨김) 처리됩니다. 기존 프로젝트와 분석 이력은 보존됩니다.` : "연결된 프로젝트가 없어 프로파일을 완전히 삭제합니다. 삭제 후에는 복원할 수 없습니다."}</p>
        {removeError && <Alert tone="danger" live="assertive">{removeError}</Alert>}
        <ModalActions><Button variant="tertiary" disabled={busy !== null} onClick={() => setRemoving(null)}>취소</Button>
          <Button type="submit" busy={busy !== null}>{removing.project_count > 0 ? "비활성화 확인" : "삭제 확인"}</Button></ModalActions>
      </form>
    </Modal>}
  </section>;
}

function FormField({ label, children }: { label: string; children: ReactNode }) {
  return <label className={`${labelTextClass} block`}>{label}<span className="mt-1 block">{children}</span></label>;
}

function ProfileEditor({ profile, onClose, onSaved }: { profile: AdminProfile | null; onClose: () => void; onSaved: () => Promise<void> }) {
  const toast = useToast();
  const [name, setName] = useState(profile?.name ?? "");
  const [code, setCode] = useState(profile?.code ?? "");
  const [version, setVersion] = useState(profile?.version ?? "1.0.0");
  const [target, setTarget] = useState(profile?.target_protein ?? "");
  const originalRules = (profile?.collection_rules_json ?? {}) as CollectionRules;
  const [conditions, setConditions] = useState(() => collectionForm(originalRules));
  const [query, setQuery] = useState(originalRules.query ?? "");
  const [structureQuery, setStructureQuery] = useState(String(profile?.structure_rules_json?.query ?? ""));
  const [resolution, setResolution] = useState(String(profile?.structure_rules_json?.max_resolution ?? ""));
  const [cvvName, setCvvName] = useState(profile?.cvv_config_json.name ?? "");
  const [accession, setAccession] = useState(profile?.cvv_config_json.accession ?? "");
  const [sequence, setSequence] = useState(profile?.cvv_config_json.sequence ?? "");
  const [alleles, setAlleles] = useState((profile?.hla_json?.alleles ?? []).join(", "));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const close = () => { if (!busy) onClose(); };
  const textInput = (value: string, setter: (text: string) => void, required = false, maxLength = 100) =>
    <input className={`${inputClass} w-full`} value={value} onChange={event => setter(event.target.value)} required={required} maxLength={maxLength} />;

  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    const lengthError = collectionRangeError(conditions);
    if (lengthError) { setError(lengthError); return; }
    if (!name.trim() || !target.trim()) { setError("명칭과 타겟 단백질을 입력하세요."); return; }
    if (!sequence.trim() && (cvvName.trim() || accession.trim())) { setError("CVV 명칭이나 Accession을 입력했다면 기준 서열도 입력하세요. CVV를 제거하려면 세 항목을 모두 비우세요."); return; }
    setBusy(true); setError(null);
    try {
      const changes: AdminProfileUpdate = { name: name.trim(), target_protein: target.trim(), version: version.trim() };
      // 편집하지 않은 설정은 PATCH에서 생략하고, 편집한 객체의 다른 키도 보존한다.
      if (!profile || JSON.stringify(conditions) !== JSON.stringify(collectionForm(originalRules)) || query !== (originalRules.query ?? "")) {
        const rules: CollectionRules = { ...originalRules };
        delete rules.length_range;
        for (const [key, value] of Object.entries({ ...collectionParams(conditions), query: query.trim() })) {
          if (value === undefined || value === "" || Array.isArray(value) && !value.length) delete rules[key];
          else rules[key] = value;
        }
        changes.collection_rules_json = rules;
      }
      if (!profile || structureQuery !== String(profile.structure_rules_json?.query ?? "") || resolution !== String(profile.structure_rules_json?.max_resolution ?? "")) {
        const rules = { ...profile?.structure_rules_json };
        if (structureQuery.trim()) rules.query = structureQuery.trim(); else delete rules.query;
        if (resolution.trim()) rules.max_resolution = Number(resolution); else delete rules.max_resolution;
        changes.structure_rules_json = rules;
      }
      if (!profile || cvvName !== (profile.cvv_config_json.name ?? "") || accession !== (profile.cvv_config_json.accession ?? "") || sequence !== (profile.cvv_config_json.sequence ?? "")) {
        changes.cvv_config_json = sequence.trim() ? { ...profile?.cvv_config_json, name: cvvName.trim(), accession: accession.trim(), sequence: sequence.toUpperCase().replace(/\s+/g, "") } : {};
      }
      if (!profile || alleles !== (profile.hla_json?.alleles ?? []).join(", ")) {
        changes.hla_json = { ...profile?.hla_json, alleles: splitTerms(alleles) };
      }
      if (profile) await updateAdminProfile(profile.id, changes);
      else await createAdminProfile({ code: code.trim(), active: true, host_categories_json: {}, clustering_json: {}, ...changes } as AdminProfilePayload);
      toast.success(profile ? "프로파일을 수정했습니다. 기존 분석 설정은 유지됩니다." : "프로파일을 등록했습니다.");
      await onSaved();
    } catch (error) { setError(errorText(error)); }
    finally { setBusy(false); }
  };
  return <Modal title={profile ? "프로파일 수정" : "새 프로파일 등록"} size="lg" onClose={close}>
    <form onSubmit={save} className="space-y-5">
      <fieldset disabled={busy} className="space-y-5">
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <FormField label="명칭 (필수)">{textInput(name, setName, true)}</FormField>
          <FormField label="코드 (필수)"><input className={`${inputClass} w-full`} value={code} onChange={event => setCode(event.target.value)} required disabled={Boolean(profile)} pattern="[A-Za-z0-9][A-Za-z0-9_.\-]*" maxLength={50} placeholder="예: PUBLIC-UBQ" /></FormField>
          <FormField label="버전 (필수)"><input className={`${inputClass} w-full`} value={version} onChange={event => setVersion(event.target.value)} required pattern="[0-9]+\.[0-9]+\.[0-9]+" maxLength={20} placeholder="1.0.0" /></FormField>
          <FormField label="타겟 단백질 (필수)">{textInput(target, setTarget, true)}</FormField>
        </div>
        {profile && <p className="text-body-xs text-fg-subtle">코드는 변경할 수 없습니다. 내용을 수정하고 버전을 유지하면 패치 버전이 자동 증가합니다.</p>}
        <fieldset className="space-y-3 border-t border-line pt-3"><legend className="font-bold">NCBI 수집 규칙 (선택)</legend>
          <CollectionRuleFields prefix="profile-collection" value={conditions} onChange={setConditions} />
          <FormField label="직접 검색식 (우선 적용)"><textarea className={`${textareaClass} w-full font-mono`} rows={2} value={query} onChange={event => setQuery(event.target.value)} /></FormField>
        </fieldset>
        <fieldset className="grid grid-cols-1 sm:grid-cols-2 gap-3 border-t border-line pt-3"><legend className="font-bold">RCSB 구조 검색 규칙 (선택)</legend>
          <FormField label="기본 검색어">{textInput(structureQuery, setStructureQuery, false, 2000)}</FormField>
          <FormField label="최대 해상도 (Å)"><input className={`${inputClass} w-full`} type="number" min={0} step="any" value={resolution} onChange={event => setResolution(event.target.value)} placeholder="제한 없음" /></FormField>
        </fieldset>
        <fieldset className="space-y-3 border-t border-line pt-3"><legend className="font-bold">참조 서열 (CVV · 선택)</legend>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3"><FormField label="CVV 명칭">{textInput(cvvName, setCvvName)}</FormField><FormField label="Accession">{textInput(accession, setAccession)}</FormField></div>
          <FormField label="아미노산 서열"><textarea className={`${textareaClass} w-full font-mono`} rows={3} value={sequence} onChange={event => setSequence(event.target.value)} placeholder="비워 두면 각 분석에서 기준 서열을 직접 지정합니다." /></FormField>
        </fieldset>
        <FormField label="기본 HLA 대립유전자 (쉼표 구분 · 선택)">{textInput(alleles, setAlleles, false, 5000)}</FormField>
      </fieldset>
      {error && <Alert tone="danger" live="assertive">{error}</Alert>}
      <ModalActions><Button variant="tertiary" disabled={busy} onClick={close}>취소</Button><Button type="submit" busy={busy}>{profile ? "수정 저장" : "등록"}</Button></ModalActions>
    </form>
  </Modal>;
}
