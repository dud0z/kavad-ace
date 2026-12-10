import type { AdminResources } from "../adminApi";
import type { JobResources } from "../types";

export const resourceTime = "2026-11-09T00:00:00Z";
const gib = 1024 ** 3;

// 계산·실제 장치 없이 UI 계약만 확인하는 일반 자원 메타데이터다.
export function jobResources(): JobResources {
  return {
    request: { ram_grade: "small", ram_bytes: 2 * gib, gpu_required: true, resolved_platform: "CUDA" },
    reservation: { state: "HELD", ram_bytes: 2 * gib, gpu_slots: 1, gpu_device_alias: "GPU 1", gpu_uuid: "GPU-ui-01", reserved_at: resourceTime, released_at: null },
    observation: { state: "KNOWN", rss_bytes: gib, peak_rss_bytes: 1.5 * gib, observed_at: resourceTime },
    queue: { reason: null, reason_since: null, checked_at: resourceTime },
    retry_grades: [{ name: "small", ram_bytes: 2 * gib, available: true }, { name: "medium", ram_bytes: 4 * gib, available: true }, { name: "large", ram_bytes: 16 * gib, available: false }],
  };
}

export function adminResources(): AdminResources {
  return {
    pool: { id: "default", ram_capacity_bytes: 12 * gib, ram_reserved_bytes: 2 * gib, slot_capacity: 3, slots_reserved: 1,
      grades: [{ name: "small", ram_bytes: 2 * gib }, { name: "medium", ram_bytes: 4 * gib }, { name: "large", ram_bytes: 16 * gib }],
      default_grade: "small", paused: false, policy_version: 7,
      worker: { state: "KNOWN", observed_at: resourceTime, memory_limit_bytes: 16 * gib, memory_current_bytes: 3 * gib, concurrency: 3, reason: null, headroom_bytes: gib / 2 } },
    devices: [{ uuid: "GPU-ui-01", name: "화면 검증 GPU", enabled: true, reserved_slots: 1, telemetry_state: "KNOWN", observed_at: resourceTime, vram_total_bytes: 24 * gib, vram_used_bytes: 5 * gib, job_id: "UI-GPU-HELD" }],
    queue_counts: { WAITING_RAM: 2, WAITING_GPU_SLOT: 1 },
  };
}
