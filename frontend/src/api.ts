import type {
  AdminUserFilters,
  AdminUserPage,
  AdminUserRecord,
  AdminUserUpdate,
  ArchivedDocumentRecord,
  AuditEventFilters,
  AuditEventPage,
  AuditEventRecord,
  DocumentRecord,
  GpuStatus,
  OcrDocument,
  ProcessingJob,
  Project,
  TranslationDocument,
  UploadOptions,
  User
} from "./types";

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
    this.name = "ApiError";
  }
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, { ...init, credentials: "include" });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    const message =
      typeof payload?.detail === "string" ? payload.detail : "요청을 처리하지 못했습니다.";
    throw new ApiError(message, response.status);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export const api = {
  register: (username: string, password: string, inviteCode: string) =>
    requestJson<User>("/api/auth/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password, invite_code: inviteCode })
    }),

  login: (username: string, password: string) =>
    requestJson<User>("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password })
    }),

  googleConfig: () =>
    requestJson<{ client_id: string }>("/api/auth/google/config"),

  googleLogin: (credential: string) =>
    requestJson<User>("/api/auth/google", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ credential })
    }),

  logout: () => requestJson<void>("/api/auth/logout", { method: "POST" }),

  me: () => requestJson<User>("/api/auth/me"),

  listProjects: () => requestJson<Project[]>("/api/projects"),

  createProject: (payload: { name: string; description: string | null }) =>
    requestJson<Project>("/api/projects", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    }),

  updateProject: (
    projectId: string,
    payload: Partial<Pick<Project, "name" | "description" | "status">>
  ) =>
    requestJson<Project>(`/api/projects/${projectId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    }),

  listProjectDocuments: (projectId: string) =>
    requestJson<DocumentRecord[]>(`/api/projects/${projectId}/documents`),

  uploadProjectDocument: (projectId: string, file: File) => {
    const body = new FormData();
    body.append("file", file);
    return requestJson<DocumentRecord>(`/api/projects/${projectId}/documents`, {
      method: "POST",
      body
    });
  },

  listFiles: () => requestJson<DocumentRecord[]>("/api/documents"),

  listArchivedDocuments: () =>
    requestJson<ArchivedDocumentRecord[]>("/api/admin/documents/archived"),

  deleteDocuments: (documentIds: string[]) =>
    requestJson<{ deleted: number }>("/api/documents/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ document_ids: documentIds })
    }),

  uploadFile: (file: File, options: UploadOptions) => {
    const body = new FormData();
    body.append("file", file);
    body.append("processing_mode", options.processing_mode);
    body.append("source_language", options.source_language);
    if (options.target_language) body.append("target_language", options.target_language);
    return requestJson<DocumentRecord>("/api/documents", { method: "POST", body });
  },

  getExtraction: (documentId: string) =>
    requestJson<OcrDocument>(`/api/documents/${documentId}/extraction`),

  updateExtractionBlock: (
    documentId: string,
    blockId: string,
    payload: { text: string; type: string; role: "content" | "discarded" }
  ) =>
    requestJson(`/api/documents/${documentId}/blocks/${blockId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    }),

  mergeExtractionBlocks: (documentId: string, blockId: string, otherBlockId: string) =>
    requestJson(`/api/documents/${documentId}/blocks/${blockId}/merge`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ other_block_id: otherBlockId })
    }),

  splitExtractionBlock: (documentId: string, blockId: string, offset: number) =>
    requestJson(`/api/documents/${documentId}/blocks/${blockId}/split`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ offset })
    }),

  completeExtractionReview: (documentId: string) =>
    requestJson<{ status: string; revision: number }>(
      `/api/documents/${documentId}/review/complete`,
      { method: "POST" }
    ),

  listTranslations: (documentId: string) =>
    requestJson<TranslationDocument[]>(`/api/documents/${documentId}/translations`),

  startTranslation: (
    documentId: string,
    targetLanguage: string,
    sourceLanguage?: string,
    sourceTranslationId?: string | null
  ) =>
    requestJson<TranslationDocument>(`/api/documents/${documentId}/translations`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source_language: sourceLanguage,
        source_translation_id: sourceTranslationId,
        target_language: targetLanguage
      })
    }),

  updateTranslationBlock: (translationId: string, blockId: string, text: string) =>
    requestJson(`/api/translations/${translationId}/blocks/${blockId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text })
    }),

  completeTranslationReview: (translationId: string) =>
    requestJson<TranslationDocument>(
      `/api/translations/${translationId}/review/complete`,
      { method: "POST" }
    ),

  includeAuxiliaryTranslationBlocks: (translationId: string) =>
    requestJson<TranslationDocument>(
      `/api/translations/${translationId}/include-auxiliary-blocks`,
      { method: "POST" }
    ),

  retryTranslation: (translationId: string) =>
    requestJson<TranslationDocument>(`/api/translations/${translationId}/retry`, {
      method: "POST"
    }),

  retryProcessingJob: (jobId: string) =>
    requestJson<ProcessingJob>(`/api/jobs/${jobId}/retry`, { method: "POST" }),

  listDocumentJobs: (documentId: string) =>
    requestJson<ProcessingJob[]>(`/api/documents/${documentId}/jobs`),

  gpuStatus: () => requestJson<GpuStatus>("/api/system/gpu-status"),

  listAuditEvents: (filters: AuditEventFilters = {}) => {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(filters)) {
      if (value !== undefined && value !== "") query.set(key, String(value));
    }
    return requestJson<AuditEventPage>(`/api/admin/audit-events?${query}`);
  },

  getAuditEvent: (eventId: string) =>
    requestJson<AuditEventRecord>(`/api/admin/audit-events/${eventId}`),

  listAdminUsers: (filters: AdminUserFilters = {}) => {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(filters)) {
      if (value !== undefined && value !== "") query.set(key, String(value));
    }
    return requestJson<AdminUserPage>(`/api/admin/users?${query}`);
  },

  updateAdminUser: (userId: string, update: AdminUserUpdate) =>
    requestJson<AdminUserRecord>(`/api/admin/users/${userId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(update)
    })
};

export async function downloadFromApi(url: string, fallbackName: string): Promise<void> {
  const response = await fetch(url, { credentials: "include" });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    const message =
      typeof payload?.detail === "string" ? payload.detail : "다운로드하지 못했습니다.";
    throw new ApiError(message, response.status);
  }
  const blob = await response.blob();
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const filename = disposition.match(/filename="([^"]+)"/)?.[1] ?? fallbackName;
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(objectUrl);
}
