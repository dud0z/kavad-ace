import { useRunWorkspace } from "../context/runWorkspaceContext";
import type { ResidueId } from "../lib/residue-selection";

/** 구조 ID가 일치할 때만 모듈 사이의 관심 좌표를 공유한다. */
export function useSharedResidueSelection(structureId: number | null | undefined) {
  const { sharedResidueId, sharedStructureId, setSharedResidueId } = useRunWorkspace();
  if (!setSharedResidueId || sharedResidueId === undefined) return undefined;
  return {
    id: structureId != null && (sharedStructureId === undefined || sharedStructureId === structureId) ? sharedResidueId : null,
    onChange: (id: ResidueId | null) => {
      if (structureId == null) return;
      // 뷰어 내부 모델 식별자는 다른 뷰어 인스턴스에 전파하지 않는다.
      setSharedResidueId(id ? { chainId: id.chainId, residueNumber: id.residueNumber, insertionCode: id.insertionCode } : null, structureId);
    },
  };
}
