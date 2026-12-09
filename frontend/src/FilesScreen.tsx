import { type ChangeEvent, type DragEvent, useEffect, useMemo, useRef, useState } from "react";
import {
  Archive,
  ArrowLeft,
  ChevronDown,
  CircleCheck,
  CircleX,
  Download,
  FileSearch,
  FileText,
  LoaderCircle,
  LogOut,
  RotateCcw,
  Search,
  ShieldCheck,
  Trash2,
  Upload,
  Users,
  UserRound
} from "lucide-react";

import { api, downloadFromApi } from "./api";
import { AuditScreen } from "./AuditScreen";
import { BrandLogo } from "./BrandLogo";
import { DocumentWorkspace } from "./DocumentWorkspace";
import { gpuBannerKey } from "./gpuStatus";
import { LanguageSelect, translate, useLanguage, type UiLanguage } from "./i18n";
import { UserManagementScreen } from "./UserManagementScreen";
import type {
  ArchivedDocumentRecord,
  DocumentRecord,
  GpuStatus,
  LanguageCode,
  ProcessingMode,
  UploadOptions,
  User
} from "./types";

type View = "home" | "files" | "detail" | "archive" | "audit" | "users";
type UploadStatus = "waiting" | "uploading" | "uploaded" | "failed";

const languages: { value: LanguageCode; label: string }[] = [
  { value: "sv", label: "스웨덴어" },
  { value: "en", label: "영어" },
  { value: "ko", label: "한국어" }
];

export interface UploadQueueItem {
  id: string;
  file: File;
  options: UploadOptions;
  status: UploadStatus;
  document?: DocumentRecord;
  error?: string;
}

export function toggleSelectedDocument(ids: string[], documentId: string) {
  return ids.includes(documentId)
    ? ids.filter((id) => id !== documentId)
    : [...ids, documentId];
}

export async function uploadFilesSequentially(
  items: UploadQueueItem[],
  upload: (file: File, options: UploadOptions) => Promise<DocumentRecord>,
  onChange: (item: UploadQueueItem) => void,
  uploadError = "PDF를 업로드하지 못했습니다."
) {
  for (const item of items) {
    const uploading = { ...item, status: "uploading" as const, error: undefined };
    onChange(uploading);
    try {
      const document = await upload(item.file, item.options);
      onChange({ ...uploading, status: "uploaded", document });
    } catch (caught) {
      onChange({
        ...uploading,
        status: "failed",
        error: caught instanceof Error ? caught.message : uploadError
      });
    }
  }
}

const statusOptions = [
  "uploaded",
  "extracting",
  "extracted",
  "review_required",
  "reviewed",
  "translate_queued",
  "translating",
  "translation_review_required",
  "completed",
  "failed"
] as const;

export function statusLabel(status: string, language: UiLanguage = "ko") {
  const label = {
    uploaded: "추출 대기",
    extracting: "추출 중",
    extracted: "추출 완료",
    review_required: "원문 검토 필요",
    reviewed: "원문 검토 완료",
    translate_queued: "번역 대기",
    translating: "번역 중",
    translation_review_required: "번역 검토 필요",
    completed: "완료",
    failed: "처리 실패"
  }[status] ?? status;
  return translate(language, label);
}

export function statusTone(status: string) {
  return {
    extracted: "success",
    reviewed: "success",
    completed: "success",
    extracting: "progress",
    translating: "progress",
    uploaded: "waiting",
    translate_queued: "waiting",
    review_required: "attention",
    translation_review_required: "attention",
    failed: "failed"
  }[status] ?? "waiting";
}

function localDate(value: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return [
    date.getFullYear(),
    String(date.getMonth() + 1).padStart(2, "0"),
    String(date.getDate()).padStart(2, "0")
  ].join("-");
}

export function documentMatchesFilters(
  document: DocumentRecord,
  query: string,
  status: string,
  startDate: string,
  endDate: string
) {
  const normalizedQuery = query.trim().toLocaleLowerCase();
  const uploadedDate = localDate(document.created_at);
  return document.original_filename.toLocaleLowerCase().includes(normalizedQuery) &&
    (status === "all" || document.status === status) &&
    (!startDate || uploadedDate >= startDate) &&
    (!endDate || uploadedDate <= endDate);
}

function uploadStatusLabel(status: UploadStatus, language: UiLanguage) {
  if (status === "waiting") return translate(language, "대기");
  if (status === "uploading") return translate(language, "업로드 중");
  if (status === "uploaded") return translate(language, "업로드 완료");
  return translate(language, "실패");
}

function uploadedAt(value: string, language: UiLanguage) {
  return new Date(value).toLocaleString(language === "ko" ? "ko-KR" : "en-GB", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit"
  });
}

export function FilesScreen({
  user,
  onLogout
}: {
  user: User;
  onLogout: () => void | Promise<void>;
}) {
  const { language, t } = useLanguage();
  const [documents, setDocuments] = useState<DocumentRecord[]>([]);
  const [archivedDocuments, setArchivedDocuments] = useState<ArchivedDocumentRecord[]>([]);
  const [view, setView] = useState<View>("home");
  const [activeDocument, setActiveDocument] = useState<DocumentRecord | null>(null);
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [loading, setLoading] = useState(true);
  const [archiveLoading, setArchiveLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [isDraggingFiles, setIsDraggingFiles] = useState(false);
  const [processingMode, setProcessingMode] = useState<ProcessingMode>("review_first");
  const [sourceLanguage, setSourceLanguage] = useState<LanguageCode>("sv");
  const [targetLanguage, setTargetLanguage] = useState<LanguageCode>("en");
  const [uploadQueue, setUploadQueue] = useState<UploadQueueItem[]>([]);
  const [deleteMode, setDeleteMode] = useState(false);
  const [selectedDocumentIds, setSelectedDocumentIds] = useState<string[]>([]);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [deleteAcknowledged, setDeleteAcknowledged] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState("");
  const [gpuStatus, setGpuStatus] = useState<GpuStatus | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const uploadInProgress = useRef(false);
  const fileDragDepth = useRef(0);

  useEffect(() => {
    let active = true;
    api.listFiles()
      .then((items) => active && setDocuments(items))
      .catch((caught) => {
        if (active) {
          setError(caught instanceof Error ? t(caught.message) : t("파일을 불러오지 못했습니다."));
        }
      })
      .finally(() => active && setLoading(false));
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (view !== "home" && view !== "files") return;
    let active = true;
    const timer = globalThis.setInterval(() => {
      api.listFiles()
        .then((items) => active && setDocuments(items))
        .catch((caught) => {
          if (active) setError(caught instanceof Error ? t(caught.message) : t("파일 상태를 갱신하지 못했습니다."));
        });
    }, 2000);
    return () => {
      active = false;
      globalThis.clearInterval(timer);
    };
  }, [t, view]);

  useEffect(() => {
    let active = true;
    const refreshGpuStatus = () => {
      api.gpuStatus()
        .then((status) => active && setGpuStatus(status))
        .catch(() => active && setGpuStatus({
          enabled: true,
          reservation: "unavailable",
          active_leases: 0,
          services: {
            translation: { state: "error", error: null },
            extraction: { state: "error", error: null }
          }
        }));
    };
    refreshGpuStatus();
    const timer = globalThis.setInterval(refreshGpuStatus, 5000);
    return () => {
      active = false;
      globalThis.clearInterval(timer);
    };
  }, []);

  useEffect(() => {
    if (view !== "archive") return;
    let active = true;
    setArchiveLoading(true);
    api.listArchivedDocuments()
      .then((items) => active && setArchivedDocuments(items))
      .catch((caught) => {
        if (active) setError(caught instanceof Error ? t(caught.message) : t("보관 문서를 불러오지 못했습니다."));
      })
      .finally(() => active && setArchiveLoading(false));
    return () => { active = false; };
  }, [t, view]);

  const filteredDocuments = useMemo(() => {
    return documents.filter((document) => documentMatchesFilters(
      document,
      query,
      statusFilter,
      startDate,
      endDate
    ));
  }, [documents, endDate, query, startDate, statusFilter]);

  function leaveDeleteMode() {
    setDeleteMode(false);
    setSelectedDocumentIds([]);
    setDeleteDialogOpen(false);
    setDeleteAcknowledged(false);
  }

  function showHome() {
    leaveDeleteMode();
    setView("home");
    setActiveDocument(null);
  }

  function showFiles() {
    leaveDeleteMode();
    setView("files");
    setActiveDocument(null);
  }

  function showDocument(document: DocumentRecord) {
    leaveDeleteMode();
    setActiveDocument(document);
    setView("detail");
  }

  function showArchive() {
    leaveDeleteMode();
    setActiveDocument(null);
    setError("");
    setView("archive");
  }

  function updateDocumentStatus(status: string) {
    setActiveDocument((current) => current ? { ...current, status } : current);
    setDocuments((items) => items.map((item) =>
      item.id === activeDocument?.id ? { ...item, status } : item
    ));
  }

  function openFilePicker() {
    showHome();
    fileInput.current?.click();
  }

  function changeSourceLanguage(next: LanguageCode) {
    setSourceLanguage(next);
    if (targetLanguage === next) setTargetLanguage(next === "en" ? "sv" : "en");
  }

  function updateUploadItem(updated: UploadQueueItem) {
    setUploadQueue((items) => items.map((item) => item.id === updated.id ? updated : item));
    const created = updated.document;
    if (updated.status === "uploaded" && created) {
      setDocuments((items) => [created, ...items]);
    }
  }

  async function runUploads(items: UploadQueueItem[]) {
    if (uploadInProgress.current) return;
    uploadInProgress.current = true;
    setUploading(true);
    try {
      await uploadFilesSequentially(items, api.uploadFile, updateUploadItem, t("PDF를 업로드하지 못했습니다."));
    } finally {
      uploadInProgress.current = false;
      setUploading(false);
    }
  }

  async function uploadFiles(files: File[]) {
    if (files.length === 0 || uploadInProgress.current) return;

    const options: UploadOptions = {
      processing_mode: processingMode,
      source_language: sourceLanguage,
      target_language: processingMode === "automatic" ? targetLanguage : null
    };
    const selectedAt = Date.now();
    const items = files.map((file, index): UploadQueueItem => ({
      id: `${selectedAt}-${index}`,
      file,
      options,
      status: "waiting"
    }));
    setError("");
    setUploadQueue(items);
    await runUploads(items);
  }

  function uploadPickedFiles(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.currentTarget.files ?? []);
    event.currentTarget.value = "";
    void uploadFiles(files);
  }

  function enterFileDropZone(event: DragEvent<HTMLDivElement>) {
    if (!event.dataTransfer.types.includes("Files")) return;
    event.preventDefault();
    fileDragDepth.current += 1;
    setIsDraggingFiles(true);
  }

  function dragOverFileDropZone(event: DragEvent<HTMLDivElement>) {
    if (!event.dataTransfer.types.includes("Files")) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = uploadInProgress.current ? "none" : "copy";
  }

  function leaveFileDropZone(event: DragEvent<HTMLDivElement>) {
    if (!event.dataTransfer.types.includes("Files")) return;
    fileDragDepth.current = Math.max(0, fileDragDepth.current - 1);
    if (fileDragDepth.current === 0) setIsDraggingFiles(false);
  }

  function dropFiles(event: DragEvent<HTMLDivElement>) {
    if (!event.dataTransfer.types.includes("Files")) return;
    event.preventDefault();
    fileDragDepth.current = 0;
    setIsDraggingFiles(false);
    void uploadFiles(Array.from(event.dataTransfer.files));
  }

  async function retryUpload(item: UploadQueueItem) {
    await runUploads([{ ...item, status: "waiting", error: undefined }]);
  }

  async function deleteSelectedDocuments() {
    if (!deleteAcknowledged || !selectedDocumentIds.length) return;
    setDeleting(true);
    setError("");
    try {
      await api.deleteDocuments(selectedDocumentIds);
      setDocuments((items) => items.filter((item) => !selectedDocumentIds.includes(item.id)));
      if (activeDocument && selectedDocumentIds.includes(activeDocument.id)) showFiles();
      setSelectedDocumentIds([]);
      setDeleteMode(false);
      setDeleteDialogOpen(false);
      setDeleteAcknowledged(false);
    } catch (caught) {
      setError(caught instanceof Error ? t(caught.message) : t("파일을 삭제하지 못했습니다."));
    } finally {
      setDeleting(false);
    }
  }

  async function downloadArchivedDocument(document: ArchivedDocumentRecord) {
    setError("");
    try {
      await downloadFromApi(
        `/api/admin/documents/${document.id}/file`,
        document.original_filename
      );
    } catch (caught) {
      setError(caught instanceof Error ? t(caught.message) : t("보관 원본을 내려받지 못했습니다."));
    }
  }

  const title = view === "files"
    ? t("파일")
    : view === "users"
      ? t("사용자 관리")
    : view === "audit"
      ? t("감사 로그")
    : view === "archive"
      ? t("관리자 보관함")
    : view === "detail" && activeDocument
      ? activeDocument.original_filename
      : t("판결문 번역 작업공간");

  return (
    <div className="app-shell files-shell">
      <aside className="sidebar">
        <button className="brand brand-button" type="button" onClick={showHome}>
          <BrandLogo />
          LITAILAB
        </button>
        <input
          ref={fileInput}
          type="file"
          accept="application/pdf,.pdf"
          multiple
          hidden
          onChange={uploadPickedFiles}
        />
        <button
          className="create-task"
          type="button"
          disabled={uploading}
          onClick={openFilePicker}
        >
          {uploading ? <LoaderCircle className="spin" aria-hidden="true" /> : <Upload aria-hidden="true" />}
          {t("PDF 업로드")}
        </button>
        <button
          className={`file-nav ${view === "files" ? "active" : ""}`}
          type="button"
          onClick={showFiles}
        >
          <FileText aria-hidden="true" /> {t("파일")}
        </button>
        {user.role === "admin" && (
          <>
            <button
              className={`file-nav ${view === "archive" ? "active" : ""}`}
              type="button"
              onClick={showArchive}
            >
              <Archive aria-hidden="true" /> {t("관리자 보관함")}
            </button>
            <button
              className={`file-nav ${view === "audit" ? "active" : ""}`}
              type="button"
              onClick={() => setView("audit")}
            >
              <ShieldCheck aria-hidden="true" /> {t("감사 로그")}
            </button>
            <button
              className={`file-nav ${view === "users" ? "active" : ""}`}
              type="button"
              onClick={() => setView("users")}
            >
              <Users aria-hidden="true" /> {t("사용자 관리")}
            </button>
          </>
        )}
        <div className="sidebar-file-heading">{t("최근 업로드")}</div>
        <div className="document-list">
          {documents.map((document) => (
            <button
              className={`document-card ${activeDocument?.id === document.id ? "active" : ""}`}
              key={document.id}
              type="button"
              onClick={() => showDocument(document)}
            >
              <span className="pdf-badge">PDF</span>
              <span className="document-copy">
                <strong>{document.original_filename}</strong>
                <small>{statusLabel(document.status, language)}</small>
              </span>
            </button>
          ))}
          {!loading && documents.length === 0 && (
            <div className="empty-list">{t("업로드된 파일이 없습니다.")}</div>
          )}
        </div>
        <div className="sidebar-footer"><FileText aria-hidden="true" /> {t("로컬/NAS 문서 저장소")}</div>
      </aside>

      <main className="main file-main">
        <header className="topbar">
          <div className="file-title">
            {view === "detail" && (
              <button className="icon-back-button" type="button" onClick={showFiles} aria-label={t("파일 목록으로")}>
                <ArrowLeft aria-hidden="true" />
              </button>
            )}
            <span>{title}</span>
          </div>
          <details className="account-menu">
            <summary>
              <UserRound aria-hidden="true" />
              <span>{user.username}</span>
              <ChevronDown aria-hidden="true" />
            </summary>
            <div className="account-menu-panel">
              <div>
                <strong>{user.username}</strong>
                <small>{user.role}</small>
              </div>
              <LanguageSelect className="account-language-select" />
              <button type="button" onClick={() => void onLogout()}>
                <LogOut aria-hidden="true" /> {t("로그아웃")}
              </button>
            </div>
          </details>
        </header>

        {gpuStatus && gpuBannerKey(gpuStatus.reservation) && (
          <div className={`gpu-status-banner ${gpuStatus.reservation}`} role="status">
            <strong>{t(gpuBannerKey(gpuStatus.reservation) ?? "")}</strong>
            <span>{t(
              gpuStatus.reservation === "reserved"
                ? "동료가 GPU를 사용 중입니다. 작업은 대기열에 보존되고 예약 해제 후 자동 시작됩니다."
                : gpuStatus.reservation === "draining"
                  ? "현재 작업을 마친 뒤 동료의 GPU 예약이 시작됩니다."
                  : "GPU 관리자에 연결할 수 없습니다. 작업은 실패하지 않고 대기합니다."
            )}</span>
          </div>
        )}

        {view === "home" && (
          <div className="file-page-scroll">
            <section className="file-home" aria-labelledby="upload-title">
              <div className="file-home-heading">
                <p>Document Translation Studio</p>
                <h1 id="upload-title">{t("판결문 추출·교정·번역")}</h1>
                <span>{t("PDF를 업로드하면 원본을 안전하게 로컬 저장소에 보관합니다.")}</span>
              </div>
              <div
                className={`file-upload-zone${isDraggingFiles && !uploading ? " is-dragging" : ""}`}
                onDragEnter={enterFileDropZone}
                onDragOver={dragOverFileDropZone}
                onDragLeave={leaveFileDropZone}
                onDrop={dropFiles}
              >
                <span className="file-upload-icon"><Upload aria-hidden="true" /></span>
                <strong>{t("판결문 PDF 업로드")}</strong>
                <p>{t("PDF를 여기에 놓거나 선택하세요. 파일별 최대 100MB까지 지원합니다.")}</p>
                <div className="file-upload-options">
                  <label>
                    <span>{t("처리 방식")}</span>
                    <select
                      value={processingMode}
                      disabled={uploading}
                      onChange={(event) => setProcessingMode(event.target.value as ProcessingMode)}
                    >
                      <option value="review_first">{t("교정 후 번역")}</option>
                      <option value="automatic">{t("자동 추출·번역")}</option>
                    </select>
                  </label>
                  <label>
                    <span>{t("원문 언어")}</span>
                    <select
                      value={sourceLanguage}
                      disabled={uploading}
                      onChange={(event) => changeSourceLanguage(event.target.value as LanguageCode)}
                    >
                      {languages.map((language) => (
                        <option key={language.value} value={language.value}>{t(language.label)}</option>
                      ))}
                    </select>
                  </label>
                  {processingMode === "automatic" && (
                    <label>
                      <span>{t("대상 언어")}</span>
                      <select
                        value={targetLanguage}
                        disabled={uploading}
                        onChange={(event) => setTargetLanguage(event.target.value as LanguageCode)}
                      >
                        {languages
                          .filter((language) => language.value !== sourceLanguage)
                          .map((language) => (
                            <option key={language.value} value={language.value}>{t(language.label)}</option>
                          ))}
                      </select>
                    </label>
                  )}
                </div>
                <button
                  className="primary-button large"
                  type="button"
                  disabled={uploading}
                  onClick={openFilePicker}
                >
                  {uploading ? <LoaderCircle className="spin" aria-hidden="true" /> : <Upload aria-hidden="true" />}
                  {t("파일 선택")}
                </button>
              </div>
              {uploadQueue.length > 0 && (
                <section className="upload-queue" aria-live="polite" aria-label={t("업로드 목록")}>
                  <div className="upload-queue-heading">
                    <strong>{t("업로드 목록")}</strong>
                    <span>{t("{count}개 파일", { count: uploadQueue.length })}</span>
                  </div>
                  {uploadQueue.map((item) => (
                    <div className="upload-queue-item" key={item.id}>
                      <span className="pdf-badge">PDF</span>
                      <div className="upload-queue-file">
                        <strong>{item.file.name}</strong>
                        {item.error && <small>{t(item.error)}</small>}
                      </div>
                      <span className={`upload-queue-status ${item.status}`}>
                        {item.status === "uploading" && <LoaderCircle className="spin" aria-hidden="true" />}
                        {item.status === "uploaded" && <CircleCheck aria-hidden="true" />}
                        {item.status === "failed" && <CircleX aria-hidden="true" />}
                        {item.status === "waiting" && <FileText aria-hidden="true" />}
                        {uploadStatusLabel(item.status, language)}
                      </span>
                      {item.status === "failed" && (
                        <button
                          className="ghost-button"
                          type="button"
                          disabled={uploading}
                          onClick={() => void retryUpload(item)}
                        >
                          <RotateCcw aria-hidden="true" /> {t("재시도")}
                        </button>
                      )}
                    </div>
                  ))}
                </section>
              )}
              {error && <p className="file-error" role="alert">{error}</p>}
              <section className="recent-files" aria-labelledby="recent-files-title">
                <div className="section-heading">
                  <div>
                    <h2 id="recent-files-title">{t("최근 파일")}</h2>
                    <p>{t("최근 업로드한 파일과 현재 처리 상태입니다.")}</p>
                  </div>
                  <button className="ghost-button" type="button" onClick={showFiles}>{t("전체 보기")}</button>
                </div>
                {loading ? (
                  <div className="file-empty"><LoaderCircle className="spin" /> {t("파일을 불러오는 중입니다.")}</div>
                ) : documents.length === 0 ? (
                  <div className="file-empty"><FileSearch aria-hidden="true" /> {t("아직 업로드된 파일이 없습니다.")}</div>
                ) : (
                  <div className="recent-file-list">
                    {documents.slice(0, 5).map((document) => (
                      <button type="button" key={document.id} onClick={() => showDocument(document)}>
                        <span className="pdf-badge">PDF</span>
                        <strong>{document.original_filename}</strong>
                        <span className={`file-status ${statusTone(document.status)}`}>
                          {statusLabel(document.status, language)}
                        </span>
                        <time>{uploadedAt(document.created_at, language)}</time>
                      </button>
                    ))}
                  </div>
                )}
              </section>
            </section>
          </div>
        )}

        {view === "files" && (
          <div className="file-page-scroll">
            <section className="files-page" aria-labelledby="files-title">
              <div className="section-heading files-page-heading">
                <div>
                  <h1 id="files-title">{t("전체 파일")}</h1>
                  <p>{t("업로드한 판결문을 검색하고 처리 상태별로 확인합니다.")}</p>
                </div>
                <div className="file-filters">
                  <label className="file-search">
                    <Search aria-hidden="true" />
                    <span className="sr-only">{t("파일명 검색")}</span>
                    <input
                      value={query}
                      onChange={(event) => setQuery(event.target.value)}
                      placeholder={t("파일명 검색")}
                    />
                  </label>
                  <select
                    aria-label={t("처리 상태 필터")}
                    value={statusFilter}
                    onChange={(event) => setStatusFilter(event.target.value)}
                  >
                    <option value="all">{t("모든 상태")}</option>
                    {statusOptions.map((status) => (
                      <option key={status} value={status}>{statusLabel(status, language)}</option>
                    ))}
                  </select>
                  <label className="date-filter">
                    <span>{t("시작일")}</span>
                    <span className={`date-input ${startDate ? "" : "empty"}`}>
                      <input
                        type="date"
                        aria-label={t("업로드 시작일")}
                        value={startDate}
                        max={endDate || undefined}
                        onChange={(event) => setStartDate(event.target.value)}
                      />
                      <span className="date-input-placeholder" aria-hidden="true">
                        {language === "ko" ? "연도-월-일" : "YYYY-MM-DD"}
                      </span>
                    </span>
                  </label>
                  <label className="date-filter">
                    <span>{t("종료일")}</span>
                    <span className={`date-input ${endDate ? "" : "empty"}`}>
                      <input
                        type="date"
                        aria-label={t("업로드 종료일")}
                        value={endDate}
                        min={startDate || undefined}
                        onChange={(event) => setEndDate(event.target.value)}
                      />
                      <span className="date-input-placeholder" aria-hidden="true">
                        {language === "ko" ? "연도-월-일" : "YYYY-MM-DD"}
                      </span>
                    </span>
                  </label>
                  {deleteMode ? (
                    <div className="delete-mode-actions">
                      <button
                        className="danger-button"
                        type="button"
                        disabled={!selectedDocumentIds.length}
                        onClick={() => {
                          setDeleteAcknowledged(false);
                          setDeleteDialogOpen(true);
                        }}
                      >
                        <Trash2 aria-hidden="true" /> {t("선택 삭제 ({count})", { count: selectedDocumentIds.length })}
                      </button>
                      <button className="ghost-button" type="button" onClick={leaveDeleteMode}>{t("취소")}</button>
                    </div>
                  ) : (
                    <button className="ghost-button" type="button" onClick={() => setDeleteMode(true)}>
                      <Trash2 aria-hidden="true" /> {t("파일 삭제")}
                    </button>
                  )}
                </div>
              </div>
              {error && <p className="file-error" role="alert">{error}</p>}
              {loading ? (
                <div className="file-empty"><LoaderCircle className="spin" /> {t("파일을 불러오는 중입니다.")}</div>
              ) : filteredDocuments.length === 0 ? (
                <div className="file-empty"><FileSearch aria-hidden="true" /> {t("조건에 맞는 파일이 없습니다.")}</div>
              ) : (
                <div className="document-table-wrap file-table-wrap">
                  <table className="document-table file-table">
                    <thead>
                      <tr>
                        <th>
                          {deleteMode ? <label className="file-select-all">
                            <input
                              type="checkbox"
                              aria-label={t("현재 목록 전체 선택")}
                              checked={filteredDocuments.length > 0 && filteredDocuments.every(
                                (document) => selectedDocumentIds.includes(document.id)
                              )}
                              onChange={(event) => {
                                const visibleIds = filteredDocuments.map((document) => document.id);
                                setSelectedDocumentIds((ids) => event.target.checked
                                  ? [...new Set([...ids, ...visibleIds])]
                                  : ids.filter((id) => !visibleIds.includes(id)));
                              }}
                            />
                            {t("파일명")}
                          </label> : t("파일명")}
                        </th>
                        <th>{t("상태")}</th>
                        <th>{t("언어")}</th>
                        <th>{t("페이지")}</th>
                        <th>{t("업로드 시각")}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {filteredDocuments.map((document) => (
                        <tr key={document.id}>
                          <td>
                            {deleteMode && <input
                              type="checkbox"
                              aria-label={t("{filename} 선택", { filename: document.original_filename })}
                              checked={selectedDocumentIds.includes(document.id)}
                              onChange={() => setSelectedDocumentIds((ids) =>
                                toggleSelectedDocument(ids, document.id)
                              )}
                            />}
                            <FileText aria-hidden="true" />
                            <button type="button" onClick={() => showDocument(document)}>
                              {document.original_filename}
                            </button>
                          </td>
                          <td>
                            <span className={`file-status ${statusTone(document.status)}`}>
                              {statusLabel(document.status, language)}
                            </span>
                          </td>
                          <td>{document.source_language.toUpperCase()}</td>
                          <td>{document.page_count ?? "–"}</td>
                          <td>{uploadedAt(document.created_at, language)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </div>
        )}

        {view === "detail" && activeDocument && (
          <section className="file-detail" aria-label={t("{filename} 작업 화면", { filename: activeDocument.original_filename })}>
            <div className="file-detail-status">
              <span className={`file-status ${statusTone(activeDocument.status)}`}>
                {statusLabel(activeDocument.status, language)}
              </span>
              <span>{t("원본은 로컬/NAS 저장소에 보관됩니다.")}</span>
            </div>
            <DocumentWorkspace
              document={activeDocument}
              onStatusChange={updateDocumentStatus}
            />
          </section>
        )}
        {view === "archive" && user.role === "admin" && (
          <div className="file-page-scroll">
            <section className="files-page" aria-labelledby="archive-title">
              <div className="section-heading files-page-heading">
                <div>
                  <h1 id="archive-title">{t("관리자 보관함")}</h1>
                  <p>{t("사용자가 삭제한 문서의 NAS 보관 상태를 확인하고 원본을 내려받습니다.")}</p>
                </div>
              </div>
              {error && <p className="file-error" role="alert">{error}</p>}
              {archiveLoading ? (
                <div className="file-empty"><LoaderCircle className="spin" /> {t("보관 문서를 불러오는 중입니다.")}</div>
              ) : archivedDocuments.length === 0 ? (
                <div className="file-empty"><Archive aria-hidden="true" /> {t("보관된 문서가 없습니다.")}</div>
              ) : (
                <div className="document-table-wrap file-table-wrap">
                  <table className="document-table file-table archive-table">
                    <thead>
                      <tr>
                        <th>{t("파일명")}</th>
                        <th>{t("사용자")}</th>
                        <th>{t("상태")}</th>
                        <th>{t("업로드 시각")}</th>
                        <th>{t("삭제 시각")}</th>
                        <th>{t("원본")}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {archivedDocuments.map((document) => (
                        <tr key={document.id}>
                          <td><FileText aria-hidden="true" /><strong>{document.original_filename}</strong></td>
                          <td>{document.owner_username}</td>
                          <td><span className="file-status">{t("관리자 보관")}</span></td>
                          <td>{uploadedAt(document.created_at, language)}</td>
                          <td>{uploadedAt(document.deleted_at, language)}</td>
                          <td>
                            <button
                              className="ghost-button"
                              type="button"
                              onClick={() => void downloadArchivedDocument(document)}
                            ><Download aria-hidden="true" /> PDF</button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </div>
        )}
        {view === "audit" && user.role === "admin" && <AuditScreen />}
        {view === "users" && user.role === "admin" && (
          <UserManagementScreen currentUserId={user.id} />
        )}
        {deleteDialogOpen && (
          <div className="delete-dialog-backdrop">
            <section
              className="delete-dialog"
              role="dialog"
              aria-modal="true"
              aria-labelledby="delete-dialog-title"
            >
              <Trash2 aria-hidden="true" />
              <h2 id="delete-dialog-title">{t("선택한 파일을 삭제하시겠습니까?")}</h2>
              <p><strong>{t("사용자 화면에서는 복구할 수 없습니다.")}</strong> {t("원본과 작업 이력은 NAS 및 관리자 보관함에 유지됩니다.")}</p>
              <ul>
                {documents
                  .filter((document) => selectedDocumentIds.includes(document.id))
                  .map((document) => <li key={document.id}>{document.original_filename}</li>)}
              </ul>
              <label className="delete-acknowledgement">
                <input
                  type="checkbox"
                  checked={deleteAcknowledged}
                  onChange={(event) => setDeleteAcknowledged(event.target.checked)}
                />
                {t("관리자 보관 정책을 확인했습니다.")}
              </label>
              <div className="delete-dialog-actions">
                <button
                  className="ghost-button"
                  type="button"
                  disabled={deleting}
                  onClick={() => setDeleteDialogOpen(false)}
                >{t("취소")}</button>
                <button
                  className="danger-button"
                  type="button"
                  disabled={!deleteAcknowledged || deleting}
                  onClick={() => void deleteSelectedDocuments()}
                >{deleting ? t("삭제 중") : t("목록에서 삭제")}</button>
              </div>
            </section>
          </div>
        )}
      </main>
    </div>
  );
}
