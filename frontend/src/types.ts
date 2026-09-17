export type BBox = [number, number, number, number];

export interface PdfSegment {
  pageIndex: number;
  bbox: BBox;
}

export interface OcrBlock {
  blockId: string;
  type: string;
  role: "content" | "discarded";
  text: string;
  editable: boolean;
  level?: number;
  segments: PdfSegment[];
}

export interface OcrPage {
  pageIndex: number;
  sourceSize: [number, number];
  blocks: OcrBlock[];
}

export interface OcrDocument {
  schemaVersion: number;
  documentId: string;
  language: LanguageCode;
  revision: number;
  /** Actual reviewed Markdown evidence, independent of document.status. */
  reviewComplete?: boolean;
  pages: OcrPage[];
  updatedAt?: string;
}

export interface TranslationBlock {
  translationBlockId: string;
  sourceBlockId: string;
  pageIndex: number;
  sourceText: string;
  translatedText: string | null;
  status: "queued" | "running" | "completed" | "failed" | "stale";
  errorMessage: string | null;
  isUserEdited: boolean;
}

export interface TranslationDocument {
  id: string;
  documentId: string;
  sourceLanguage: LanguageCode;
  sourceTranslationId: string | null;
  targetLanguage: LanguageCode;
  sourceRevision: number;
  status: "queued" | "running" | "review_required" | "completed" | "failed" | "stale";
  hasMissingAuxiliaryBlocks: boolean;
  blocks: TranslationBlock[];
}

export interface User {
  id: string;
  username: string;
  role: string;
  is_active: boolean;
}

export interface Project {
  id: string;
  owner_id: string;
  name: string;
  description: string | null;
  status: "active" | "archived";
  created_at: string;
  updated_at: string;
}

export type LanguageCode = "sv" | "en" | "ko";
export type ProcessingMode = "review_first" | "automatic";

export interface UploadOptions {
  processing_mode: ProcessingMode;
  source_language: LanguageCode;
  target_language: LanguageCode | null;
}

export interface DocumentRecord {
  id: string;
  owner_id: string;
  project_id: string | null;
  original_filename: string;
  sha256: string;
  page_count: number | null;
  source_language: LanguageCode;
  processing_mode: ProcessingMode;
  target_language: LanguageCode | null;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface ArchivedDocumentRecord {
  id: string;
  owner_id: string;
  owner_username: string;
  original_filename: string;
  page_count: number | null;
  source_language: LanguageCode;
  status: string;
  created_at: string;
  deleted_at: string;
}

export interface ProcessingJob {
  id: string;
  document_id: string;
  translation_id: string | null;
  job_type: "extract" | `translate_${LanguageCode}`;
  status: "queued" | "running" | "completed" | "failed" | "cancelled";
  external_task_id: string | null;
  progress: number;
  attempt_count: number;
  error_message: string | null;
  status_detail: "gpu_reserved" | "model_starting" | "gpu_manager_unavailable" | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface AuditEventRecord {
  id: string;
  created_at: string;
  event_type: string;
  user_id: string | null;
  username: string | null;
  project_id: string | null;
  document_id: string | null;
  document_filename: string | null;
  success: boolean | null;
  metadata: Record<string, unknown>;
}

export interface AuditEventPage {
  total: number;
  page: number;
  page_size: number;
  items: AuditEventRecord[];
}

/** date_from, date_to, user, event_type, document_id, success, page, page_size. */
export type AuditEventFilters = Record<string, string | number | undefined>;

export interface AdminUserRecord {
  id: string;
  username: string;
  role: "admin" | "researcher";
  is_active: boolean;
  created_at: string;
  last_login: string | null;
}

export interface AdminUserPage {
  total: number;
  page: number;
  page_size: number;
  items: AdminUserRecord[];
}

export type AdminUserFilters = Record<string, string | number | undefined>;
export interface AdminUserUpdate {
  role?: "admin" | "researcher";
  is_active?: boolean;
}

export type GpuReservation ="available" | "draining" | "reserved" | "unavailable" | "disabled";

export interface GpuStatus {
  enabled: boolean;
  reservation: GpuReservation;
  active_leases: number;
  services: Record<"translation" | "extraction", { state: string; error: string | null }>;
}
