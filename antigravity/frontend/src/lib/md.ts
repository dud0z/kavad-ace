import type { MdResidue, MdRunSummary } from "../types";
import type { ResidueId } from "./residue-selection";

export const mdResidueId = (row: MdResidue): ResidueId => ({
  chainId: row.chain, residueNumber: row.residue_number, insertionCode: row.insertion_code,
});

export const coordinateKey = (chain: string, number: number, insertion = "") => JSON.stringify([chain, number, insertion]);
export const mdCoordinateKey = (row: MdResidue) => coordinateKey(row.chain, row.residue_number, row.insertion_code);

/** 표시된 모집단의 기술통계(SD 분모 n). 빈 구간은 0으로 오인하지 않는다. */
export function descriptiveStats(values: number[]) {
  if (!values.length) return null;
  const mean = values.reduce((sum, value) => sum + value, 0) / values.length;
  const sd = Math.sqrt(values.reduce((sum, value) => sum + (value - mean) ** 2, 0) / values.length);
  return { mean, sd };
}

const AMINO_ACIDS: Record<string, string> = { A: "Ala", R: "Arg", N: "Asn", D: "Asp", C: "Cys", E: "Glu", Q: "Gln", G: "Gly", H: "His", I: "Ile", L: "Leu", K: "Lys", M: "Met", F: "Phe", P: "Pro", S: "Ser", T: "Thr", W: "Trp", Y: "Tyr", V: "Val", U: "Sec", O: "Pyl", X: "Xaa" };
export const aminoAcidLabel = (code?: string | null) => code ? AMINO_ACIDS[code] ? `${code} (${AMINO_ACIDS[code]})` : code : "—";

/** 숫자 0은 유효한 결과이며 미실행·실패와 구분한다. */
export function mdSummaryText(md: MdRunSummary | null | undefined): string | null {
  if (!md || md.status !== "SUCCEEDED" || md.mean_rmsd_angstrom == null || !Number.isFinite(md.mean_rmsd_angstrom)) return null;
  return `MD RMSD ${md.mean_rmsd_angstrom.toFixed(2)} Å${md.is_placeholder ? " · 자리표시자" : md.is_mock ? " · Mock" : ""}`;
}
