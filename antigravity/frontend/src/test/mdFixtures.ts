import type { ExternalMdExportResponse, ExternalMdInfo, MdResultResponse } from "../types";

// 생물학적 해석 없이 UI의 좌표·단위·상태 계약을 확인하는 합성값이다.
export const mdResult: MdResultResponse = {
  job_id: "MD-UI", status: "SUCCEEDED", structure_source: "predicted", structure_id: 11,
  pdb_sha256: "ui-hash", exchange_id: null, mode: "mock", is_mock: true, is_placeholder: true,
  duration_ns: 0.1, timestep_fs: 2, temperature_k: 300,
  mean_rmsd_angstrom: 1, final_rmsd_angstrom: 2, mean_rmsf_angstrom: 1,
  rmsd_series: [{ time_ps: 0, rmsd_angstrom: 0 }, { time_ps: 50, rmsd_angstrom: 1 }, { time_ps: 100, rmsd_angstrom: 2 }],
  rmsf_per_residue: [
    { chain: "A", residue_number: 42, insertion_code: "", residue: "-", rmsf_angstrom: 0 },
    { chain: "A", residue_number: 42, insertion_code: "B", residue: "-", rmsf_angstrom: 2 },
    { chain: "B", residue_number: 42, insertion_code: "", residue: "-", rmsf_angstrom: 1 },
  ],
  num_residues: 3, created_at: "2026-11-05T00:00:00Z", summary_artifact_id: 20, log_csv_artifact_id: 21, artifact_ids: [20, 21],
};
export const mdExport: ExternalMdExportResponse = {
  exchange_id: "MD-EXPORT-UI", artifact_id: 30, run_id: 1, structure_source: "predicted", structure_id: 11,
  input_artifact_id: 10, pdb_sha256: "ui-hash", num_residues: 3, chain_id: null, chain_ids: ["A", "B"],
  created_at: "2026-11-05T00:00:00Z", recommended_parameters: { duration_ns: 1, temperature_k: 300, timestep_fs: 2, report_interval: 1000 },
};
export const mdInfo: ExternalMdInfo = {
  available: true, default_source: "predicted", exports: [], latest_export: null,
  sources: [
    { id: "predicted", label: "Step 3 예측 구조", available: true, structure_id: 11, pdb_sha256: "ui-hash", num_residues: 3, chain_ids: ["A", "B"] },
    { id: "representative", label: "Step 2 대표구조 체인", available: true, structure_id: 22, pdb_sha256: "rep-hash", num_residues: 2, chain_ids: ["A"] },
  ],
};
