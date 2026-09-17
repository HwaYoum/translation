import type { GpuReservation } from "./types";

export function gpuBannerKey(reservation: GpuReservation): string | null {
  if (reservation === "reserved") return "GPU 사용 예약 중";
  if (reservation === "draining") return "GPU 예약 준비 중";
  if (reservation === "unavailable") return "GPU 관리자 연결 대기";
  return null;
}

export function jobStatusKey(status: string, detail: string | null): string {
  if (detail === "gpu_reserved") return "GPU 사용 대기";
  if (detail === "model_starting") return "모델 시작 중";
  if (detail === "gpu_manager_unavailable") return "GPU 관리자 연결 대기";
  if (status === "queued") return "대기";
  if (status === "running") return "진행 중";
  return "실패";
}
