/** 공개 구조의 원본 번호 식별자. 서열 간 좌표 변환을 수행하지 않는다. */
export interface ResidueId {
  chainId: string;
  residueNumber: number;
  insertionCode: string;
  labelChainId?: string;
  modelIndex?: number;
}

export interface ResidueRow {
  pos: number;
  chain_id?: string | null;
  insertion_code?: string | null;
}

export function rowResidueId(row: ResidueRow): ResidueId | null {
  // 체인 미상의 결과를 번호만으로 임의의 구조 체인에 연결하지 않는다.
  return row.chain_id == null ? null : {
    chainId: row.chain_id, residueNumber: row.pos, insertionCode: row.insertion_code ?? "",
  };
}

export function residueMatches(actual: ResidueId, target: ResidueId): boolean {
  return actual.chainId === target.chainId && actual.residueNumber === target.residueNumber
    && actual.insertionCode === target.insertionCode
    && (target.modelIndex == null || actual.modelIndex === target.modelIndex)
    && (target.labelChainId == null || actual.labelChainId === target.labelChainId);
}

export function residueRowKey(row: ResidueRow): string {
  return JSON.stringify([row.chain_id ?? null, row.pos, row.insertion_code ?? ""]);
}

export function residueLabel(id: ResidueId): string {
  return `체인 ${id.chainId || "(빈 체인)"} · 잔기 ${id.residueNumber}${id.insertionCode}`;
}

export function matchesResidueQuery(row: ResidueRow, query: string): boolean {
  const text = query.trim().toLowerCase();
  return !text || `${row.chain_id ?? "?"}:${row.pos}${row.insertion_code ?? ""}`.toLowerCase().includes(text);
}

/** 체인·삽입 코드가 유일하게 일치하는 행만 연결한다. */
export function findResidueRow<T extends ResidueRow>(rows: T[], picked: ResidueId): T | null {
  const matches = rows.filter((row) => {
    const id = rowResidueId(row);
    return id !== null && residueMatches(picked, id);
  });
  return matches.length === 1 ? matches[0] : null;
}
