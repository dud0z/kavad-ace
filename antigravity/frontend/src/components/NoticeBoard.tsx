import { useContext, useId, useState, type FormEvent } from "react";
import { Megaphone, Pin, Plus, RefreshCw } from "lucide-react";
import { AuthContext } from "../context/authContext";
import { useLoader } from "../hooks/useLoader";
import { errorText, formatTime } from "../lib/format";
import { inputClass, labelTextClass, textareaClass } from "../lib/styles";
import { createNotice, listNotices, removeNotice, updateNotice, type Notice } from "../noticeApi";
import { LoadFeedback } from "./LoadFeedback";
import { Alert, Badge, Button, Card, Modal, ModalActions } from "./ui";

const PAGE_SIZE = 5;
export function NoticeBoard() {
  const formId = useId();
  const admin = useContext(AuthContext)?.user.role === "admin";
  const [offset, setOffset] = useState(0);
  const notices = useLoader(() => listNotices(offset, PAGE_SIZE), [offset], { keepPreviousData: false });
  const [selected, setSelected] = useState<Notice | null>(null);
  const [editing, setEditing] = useState<Notice | "new" | null>(null);
  const [deleting, setDeleting] = useState<Notice | null>(null);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [pinned, setPinned] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const edit = (item: Notice | "new") => {
    setSelected(null); setEditing(item); setError(null);
    setTitle(item === "new" ? "" : item.title); setBody(item === "new" ? "" : item.body); setPinned(item === "new" ? false : item.pinned);
  };
  const save = async (event: FormEvent) => {
    event.preventDefault(); if (!editing || busy || !title.trim() || !body.trim()) return;
    setBusy(true); setError(null);
    try {
      const value = { title: title.trim(), body: body.trim(), pinned };
      if (editing === "new") await createNotice(value); else await updateNotice(editing.id, value);
      setEditing(null); setNotice("공지사항을 저장했습니다."); await notices.reload();
    } catch (err) { setError(errorText(err)); } finally { setBusy(false); }
  };
  const remove = async (event: FormEvent) => {
    event.preventDefault(); if (!deleting || busy) return;
    setBusy(true); setError(null);
    try {
      await removeNotice(deleting.id); setDeleting(null); setSelected(null); setNotice("공지사항을 삭제했습니다.");
      if (notices.data?.items.length === 1 && offset > 0) setOffset(Math.max(0, offset - PAGE_SIZE)); else await notices.reload();
    } catch (err) { setError(errorText(err)); } finally { setBusy(false); }
  };
  return <Card labelledBy="portal-notices" className="!p-0 overflow-hidden">
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-3 md:px-5">
      <h2 id="portal-notices" className="flex items-center gap-2 text-heading-xs font-bold text-secondary-80"><Megaphone aria-hidden className="size-5" />공지사항</h2>
      <div className="flex items-center gap-1">
        <Button size="xs" variant="text" aria-label="공지사항 새로고침" icon={<RefreshCw />} busy={notices.loading} onClick={() => void notices.reload()} />
        {admin && <Button size="xs" variant="tertiary" icon={<Plus />} onClick={() => edit("new")}>공지 작성</Button>}
      </div>
    </div>
    <div className="px-4 md:px-5">
      <LoadFeedback resource={notices} label="공지사항" />
      {notice && <p role="status" className="pt-3 text-body-xs text-fg-success">{notice}</p>}
      {notices.data && (notices.data.items.length ? <ul className="divide-y divide-line">
        {notices.data.items.map(item => <li key={item.id}>
          <button type="button" onClick={() => setSelected(item)} className="flex w-full items-start gap-3 rounded-sm py-3.5 text-left hover:text-fg-primary focus-inset">
            <span className="min-w-0 flex-1">
              <span className="flex items-center gap-2">{item.pinned && <Badge tone="primary"><Pin aria-hidden className="mr-1 size-3" />고정</Badge>}<span className="truncate font-medium">{item.title}</span></span>
              <span className="mt-1 block truncate text-body-xs text-fg-muted">{item.body.split(/\r?\n/)[0]}</span>
            </span>
            <time dateTime={item.published_at} className="shrink-0 pt-0.5 text-body-xs text-fg-muted">{formatTime(item.published_at).split(" ")[0]}</time>
          </button>
        </li>)}
      </ul> : <p className="py-5 text-center text-body-sm text-fg-muted">등록된 공지사항이 없습니다.</p>)}
    </div>
    {notices.data && notices.data.total > PAGE_SIZE && <div className="flex items-center justify-end gap-3 border-t border-line px-4 py-2">
      <Button size="xs" variant="text" disabled={offset === 0 || notices.loading} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>이전 공지</Button>
      <span className="text-body-xs">{Math.floor(offset / PAGE_SIZE) + 1} / {Math.ceil(notices.data.total / PAGE_SIZE)}</span>
      <Button size="xs" variant="text" disabled={offset + PAGE_SIZE >= notices.data.total || notices.loading} onClick={() => setOffset(offset + PAGE_SIZE)}>다음 공지</Button>
    </div>}
    {selected && <Modal title={selected.title} onClose={() => setSelected(null)}>
      <div className="space-y-4"><p className="text-body-xs text-fg-muted">게시 {formatTime(selected.published_at)}{selected.updated_at !== selected.published_at && <> · 수정 {formatTime(selected.updated_at)}</>}</p>
        <p className="whitespace-pre-wrap break-words text-body-sm">{selected.body}</p>
        <ModalActions>{admin && <><Button variant="text" onClick={() => { setError(null); setDeleting(selected); setSelected(null); }}>삭제</Button><Button variant="tertiary" onClick={() => edit(selected)}>수정</Button></>}<Button onClick={() => setSelected(null)}>닫기</Button></ModalActions>
      </div>
    </Modal>}
    {editing && <Modal title={editing === "new" ? "공지사항 작성" : "공지사항 수정"} onClose={() => { if (!busy) setEditing(null); }}>
      <form aria-label="공지사항 작성" onSubmit={event => void save(event)} className="space-y-4">
        <p className="text-body-xs text-fg-subtle">제목·내용은 필수 입력이며, 상단 고정은 선택입니다.</p>
        <p className="text-body-xs text-fg-muted">로그인 없이 공개되는 공지입니다.</p>
        <div><label className={labelTextClass}>제목<input className={`${inputClass} mt-2 w-full`} value={title} onChange={event => setTitle(event.target.value)} maxLength={160} required disabled={busy} aria-describedby={`${formId}-title-count`} /></label><p id={`${formId}-title-count`} className="mt-2 text-right text-body-xs text-fg-subtle">{title.length} / 160자</p></div>
        <div><label className={labelTextClass}>내용<textarea className={`${textareaClass} mt-2 w-full`} value={body} onChange={event => setBody(event.target.value)} rows={8} maxLength={10000} required disabled={busy} aria-describedby={`${formId}-body-count`} /></label><p id={`${formId}-body-count`} className="mt-2 text-right text-body-xs text-fg-subtle">{body.length.toLocaleString()} / 10,000자</p></div>
        <label className="flex items-center gap-2 text-body-sm"><input type="checkbox" checked={pinned} onChange={event => setPinned(event.target.checked)} disabled={busy} />상단 고정</label>
        {error && <Alert tone="danger" live="assertive">{error}</Alert>}
        <ModalActions><Button variant="tertiary" onClick={() => setEditing(null)} disabled={busy}>취소</Button><Button type="submit" busy={busy} disabled={!title.trim() || !body.trim()}>공지 저장</Button></ModalActions>
      </form>
    </Modal>}
    {deleting && <Modal title="공지사항 삭제 확인" onClose={() => { if (!busy) setDeleting(null); }} size="sm">
      <form onSubmit={event => void remove(event)} className="space-y-4"><p className="text-body-sm">‘{deleting.title}’ 공지를 목록에서 삭제하시겠습니까?</p>
        {error && <Alert tone="danger" live="assertive">{error}</Alert>}
        <ModalActions><Button variant="tertiary" disabled={busy} onClick={() => setDeleting(null)}>취소</Button><Button type="submit" busy={busy}>삭제 확인</Button></ModalActions>
      </form>
    </Modal>}
  </Card>;
}
