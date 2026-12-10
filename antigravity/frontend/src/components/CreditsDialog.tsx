import { Modal } from "./ui";

const ADVISORS = [
  { role: "멘토", name: "장상현", affiliation: "국가첨단백신개발센터" },
  { role: "지도교수", name: "최상일", affiliation: "대구가톨릭대학교" },
];
const TEAM_MEMBERS = ["김재병", "정우현", "박용범", "김재민"];

/** 작품 소개와 제작 참여자의 역할을 표시한다. */
export function CreditsDialog({ onClose }: { onClose: () => void }) {
  return <Modal title="Credits" onClose={onClose}>
    <div className="border-b border-line pb-5">
      <p className="text-label-sm font-semibold text-fg-primary">2026 대구가톨릭대학교</p>
      <p className="mt-2 break-keep text-heading-xs font-bold leading-relaxed text-fg-bolder">블렌디드메시업프로젝트<br />캡스톤 디자인 작품</p>
    </div>
    <dl className="grid gap-5 border-b border-line py-5 sm:grid-cols-2">
      {ADVISORS.map(person => <div key={person.role} className="min-w-0">
        <dt className="mb-2 text-label-sm text-fg-subtle">{person.role}</dt>
        <dd className="space-y-1">
          <span className="block text-label-md font-semibold">{person.name}</span>
          <span className="block text-body-xs text-fg-subtle">{person.affiliation}</span>
        </dd>
      </div>)}
    </dl>
    <section aria-labelledby="credits-team" className="border-b border-line py-5">
      <h3 id="credits-team" className="mb-3 text-label-sm text-fg-subtle">Team</h3>
      <ul className="flex flex-wrap gap-x-6 gap-y-2 text-label-md font-semibold">
        {TEAM_MEMBERS.map(name => <li key={name}>{name}</li>)}
      </ul>
    </section>
    <section aria-labelledby="credits-notice" className="pt-5">
      <h3 id="credits-notice" className="mb-2 text-label-sm text-fg-subtle">안내</h3>
      <p className="text-body-sm leading-relaxed text-fg-subtle">
        본 플랫폼은 대학 학부 캡스톤 프로젝트로 제작된 비영리·비실험(in silico) 학술 소프트웨어이며, 특정 기관의 공식 운영 서비스가 아닙니다.
      </p>
    </section>
  </Modal>;
}
