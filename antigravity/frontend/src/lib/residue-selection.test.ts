import { describe, expect, it } from "vitest";
import { findResidueRow, residueMatches, residueRowKey, rowResidueId } from "./residue-selection";

describe("공개 구조 잔기 식별자", () => {
  it("동일 번호의 다른 체인·삽입 코드를 구별한다", () => {
    const rows = [
      { pos: 42, chain_id: "A", insertion_code: "" },
      { pos: 42, chain_id: "B", insertion_code: "" },
      { pos: 42, chain_id: "A", insertion_code: "C" },
    ];
    const picked = { chainId: "A", residueNumber: 42, insertionCode: "C" };
    expect(findResidueRow(rows, picked)).toBe(rows[2]);
    expect(new Set(rows.map(residueRowKey)).size).toBe(3);
  });

  it("체인 미상 또는 중복된 표 행을 임의로 선택하지 않는다", () => {
    const picked = { chainId: "A", residueNumber: 42, insertionCode: "" };
    expect(rowResidueId({ pos: 42 })).toBeNull();
    expect(findResidueRow([{ pos: 42 }], picked)).toBeNull();
    expect(findResidueRow([{ pos: 42, chain_id: "A" }, { pos: 42, chain_id: "A" }], picked)).toBeNull();
    expect(findResidueRow([{ pos: 42, chain_id: "A" }], { ...picked, insertionCode: "C" })).toBeNull();
  });

  it("클릭에서 확보한 모델·label 체인을 강조 때 유지한다", () => {
    const actual = { chainId: "A", residueNumber: 42, insertionCode: "", modelIndex: 0, labelChainId: "X" };
    expect(residueMatches(actual, { ...actual, modelIndex: 1 })).toBe(false);
    expect(residueMatches(actual, { ...actual, labelChainId: "Y" })).toBe(false);
    expect(residueMatches(actual, actual)).toBe(true);
  });
});
