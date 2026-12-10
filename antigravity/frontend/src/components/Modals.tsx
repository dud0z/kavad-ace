import { useRef, useState, type FormEvent } from "react";
import { Plus } from "lucide-react";
import { createProject, createRun } from "../api";
import { useToast } from "../context/toastContext";
import { errorText } from "../lib/format";
import { projectDisplayName, projectTargetLabel } from "../lib/labels";
import { inputClass, labelTextClass, textareaClass } from "../lib/styles";
import type { AnalysisRun, AntigenProfile, Project } from "../types";
import { Button, HelpTooltip, Modal, ModalActions } from "./ui";

export function CreateProjectModal({ profiles, onClose, onCreated }: {
  profiles: AntigenProfile[]; onClose: () => void; onCreated: (p: Project) => void;
}) {
  const toast = useToast();
  const [name, setName] = useState("");
  const [profileId, setProfileId] = useState<number | null>(profiles[0]?.id ?? null);
  const [description, setDescription] = useState("");
  const [targetProtein, setTargetProtein] = useState("");
  const [busy, setBusy] = useState(false);
  const [nameError, setNameError] = useState<string | null>(null);
  const nameRef = useRef<HTMLInputElement>(null);
  const profile = profiles.find((p) => p.id === profileId);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) {
      setNameError("공백을 제외한 프로젝트 이름을 입력해주세요.");
      nameRef.current?.focus();
      return;
    }
    if (busy) return;
    setBusy(true);
    try {
      onCreated(await createProject(name.trim(), profileId, description || undefined, profileId ? undefined : targetProtein.trim() || undefined));
    } catch (err) {
      toast.error("프로젝트 생성 실패", errorText(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal title="신규 항원 분석 프로젝트" onClose={onClose}>
      <form aria-label="프로젝트 생성" onSubmit={submit} className="space-y-5">
        <div>
          <label htmlFor="project-name" className={labelTextClass}>
            프로젝트 명칭 <span className="text-fg-danger">(필수)</span>
          </label>
          <input ref={nameRef} id="project-name" required maxLength={150} data-autofocus value={name}
            aria-invalid={Boolean(nameError)} aria-describedby={nameError ? "project-name-error" : undefined}
            onChange={(e) => { setName(e.target.value); setNameError(null); }}
            placeholder="예: 2026 표적 항원 모델 분석" className={`${inputClass} w-full`} />
          {nameError && <p id="project-name-error" role="alert" className="mt-1.5 text-body-sm text-fg-danger">{nameError}</p>}
        </div>
        <div>
          <div className="mb-1.5 flex items-center gap-1">
            <label htmlFor="project-profile" className="text-label-sm font-medium text-fg">항원 프로파일 (선택)</label>
            <HelpTooltip label="항원 프로파일" content="공개 데이터 조회 대상과 검색 규칙, 비교 기준을 묶어 저장한 설정입니다. 새 분석 회차를 만들 때 선택한 프로파일 버전이 함께 기록됩니다. 참조(CVV)는 비교 기준이며 생물학적 적합성 판단은 연구자의 몫입니다." />
          </div>
          <select id="project-profile" value={profileId ?? ""} onChange={(e) => setProfileId(e.target.value ? Number(e.target.value) : null)}
            aria-describedby={profile?.cvv_config_json?.name ? "project-profile-hint" : undefined} className={`${inputClass} w-full`}>
            <option value="">프로파일 없음 (자유 타겟 · 직접 설정)</option>
            {profiles.map((p) => (
              <option key={p.id} value={p.id}>{p.name} — {p.target_protein}</option>
            ))}
          </select>
          {!profileId && <p className="mt-2 text-body-xs text-fg-subtle">검색 조건과 기준 서열은 각 모듈에서 직접 설정할 수 있습니다.</p>}
          {profile?.cvv_config_json?.name && (
            <p id="project-profile-hint" className="text-body-xs text-fg-muted mt-1.5">
              참조(CVV): {profile.cvv_config_json.name}
              {profile.cvv_config_json.accession && <> · {profile.cvv_config_json.accession}</>}
            </p>
          )}
        </div>
        {!profileId && <div>
          <label htmlFor="project-target" className={labelTextClass}>타겟 단백질 / 항원명 (선택)</label>
          <input id="project-target" value={targetProtein} maxLength={100} onChange={e => setTargetProtein(e.target.value)}
            placeholder="예: Chicken SCAP (7LKH), Human Ubiquitin (1UBQ)" className={`${inputClass} w-full`} />
        </div>}
        <div>
          <label htmlFor="project-desc" className={labelTextClass}>설명 (선택)</label>
          <textarea id="project-desc" rows={3} value={description} onChange={(e) => setDescription(e.target.value)}
            className={`${textareaClass} w-full resize-none`} placeholder="연구 목적 및 메모" />
        </div>
        <ModalActions>
          <Button variant="tertiary" onClick={onClose}>취소</Button>
          <Button type="submit" busy={busy} icon={<Plus />}>프로젝트 생성</Button>
        </ModalActions>
      </form>
    </Modal>
  );
}

export function CreateRunModal({ project, profile, onClose, onCreated }: {
  project: Project; profile?: AntigenProfile; onClose: () => void; onCreated: (r: AnalysisRun) => void;
}) {
  const toast = useToast();
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      onCreated(await createRun(project.id, label.trim() || undefined));
    } catch (err) {
      toast.error("분석 생성 실패", errorText(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal title="새 분석 만들기" onClose={onClose}>
      <form aria-label="분석 회차 생성" onSubmit={submit} className="space-y-5">
        <div className="rounded-lg bg-surface-subtle border border-line p-4 text-body-sm text-fg-subtle space-y-1">
          <dl className="space-y-1">
            <div className="flex flex-wrap gap-x-2"><dt>프로젝트</dt><dd className="font-bold text-fg">{projectDisplayName(project)}</dd></div>
            {(!profile || profile.code === "CUSTOM") ? <div className="flex flex-wrap gap-x-2"><dt>분석 설정</dt><dd>자유 설정 · {projectTargetLabel(project)}</dd></div> : (
              <div className="flex flex-wrap gap-x-2">
                <dt>사용할 프로파일</dt>
                <dd><strong className="text-fg">{profile.code}</strong> · {profile.target_protein}</dd>
              </div>
            )}
          </dl>
        </div>
        <div>
          <div className="mb-1.5 flex items-center gap-1">
            <label htmlFor="run-label" className="text-label-sm font-medium text-fg">분석 이름 (선택)</label>
            <HelpTooltip label="새 분석" content="생성 시점의 프로파일 설정을 복사해 고정하고, 이 회차의 작업과 결과를 따로 저장합니다. 생성만으로 수집이나 예측이 실행되지는 않습니다. 이름을 비워두면 분석 번호로 표시합니다." />
          </div>
          <input id="run-label" data-autofocus value={label} onChange={(e) => setLabel(e.target.value)} maxLength={100}
            placeholder="예: 첫 화면 확인" className={`${inputClass} w-full`} />
        </div>
        <ModalActions>
          <Button variant="tertiary" onClick={onClose}>취소</Button>
          <Button type="submit" busy={busy} icon={<Plus />}>분석 만들기</Button>
        </ModalActions>
      </form>
    </Modal>
  );
}
