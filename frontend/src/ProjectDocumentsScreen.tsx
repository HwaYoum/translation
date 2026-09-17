import { FormEvent, useEffect, useState } from "react";
import {
  ArrowLeft,
  FileText,
  FolderOpen,
  LoaderCircle,
  Upload
} from "lucide-react";

import { api } from "./api";
import { BrandLogo } from "./BrandLogo";
import type { DocumentRecord, Project } from "./types";

export function ProjectDocumentsScreen({
  project,
  onBack
}: {
  project: Project;
  onBack: () => void;
}) {
  const [documents, setDocuments] = useState<DocumentRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    api.listProjectDocuments(project.id)
      .then((items) => active && setDocuments(items))
      .catch((caught) => {
        if (active) setError(caught instanceof Error ? caught.message : "문서를 불러오지 못했습니다.");
      })
      .finally(() => active && setLoading(false));
    return () => { active = false; };
  }, [project.id]);

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file) return;
    const form = event.currentTarget;
    setUploading(true);
    setError("");
    try {
      const created = await api.uploadProjectDocument(project.id, file);
      setDocuments((items) => [created, ...items]);
      setFile(null);
      form.reset();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "PDF를 업로드하지 못했습니다.");
    } finally {
      setUploading(false);
    }
  }

  return (
    <div className="app-shell project-documents-shell">
      <aside className="sidebar">
        <div className="brand">
          <BrandLogo />
          LITAILAB
        </div>
        <button className="create-task" type="button" onClick={onBack}>
          <ArrowLeft aria-hidden="true" /> 프로젝트 목록으로
        </button>
        <div className="nav-label"><FolderOpen aria-hidden="true" /> 현재 프로젝트</div>
        <div className="project-sidebar-copy">
          <strong>{project.name}</strong>
          <span>문서 {documents.length}개</span>
        </div>
        <div className="sidebar-footer">문서 번역 작업공간</div>
      </aside>

      <main className="main project-main">
        <header className="topbar">
          <div className="file-title">
            <button className="icon-back-button" type="button" aria-label="프로젝트 목록으로" onClick={onBack}>
              <ArrowLeft aria-hidden="true" />
            </button>
            <span>{project.name}</span>
          </div>
          <span className="signed-in-user">{project.status === "active" ? "진행 중" : "보관됨"}</span>
        </header>

        <section className="project-documents-content" aria-labelledby="documents-title">
          <div className="documents-heading">
            <div>
              <h1 id="documents-title">문서 목록</h1>
              <p>이 프로젝트에서 작업할 판결문 PDF를 관리합니다.</p>
            </div>
          </div>

          {project.status === "active" && (
            <form className="upload-card" onSubmit={upload}>
              <div className="upload-card-copy">
                <span className="upload-icon"><Upload aria-hidden="true" /></span>
                <div>
                  <strong>PDF 업로드</strong>
                  <p>원본은 설정된 로컬/NAS 저장소의 UUID 경로에 보존됩니다.</p>
                </div>
              </div>
              <div className="upload-controls">
                <input
                  type="file"
                  accept="application/pdf,.pdf"
                  aria-label="업로드할 PDF"
                  onChange={(event) => setFile(event.target.files?.[0] ?? null)}
                  required
                />
                <button className="primary-button large" type="submit" disabled={!file || uploading}>
                  {uploading ? <LoaderCircle className="spin" aria-hidden="true" /> : <Upload aria-hidden="true" />}
                  업로드
                </button>
              </div>
            </form>
          )}

          {error && <p className="project-error" role="alert">{error}</p>}
          {loading ? (
            <div className="projects-empty"><LoaderCircle className="spin" /> 문서를 불러오는 중입니다.</div>
          ) : documents.length === 0 ? (
            <div className="projects-empty">
              <FileText aria-hidden="true" />
              <strong>등록된 문서가 없습니다.</strong>
              <span>PDF를 업로드하면 원본 저장과 문서 기록이 함께 생성됩니다.</span>
            </div>
          ) : (
            <div className="document-table-wrap">
              <table className="document-table">
                <thead>
                  <tr>
                    <th>파일명</th>
                    <th>언어</th>
                    <th>상태</th>
                    <th>등록일</th>
                  </tr>
                </thead>
                <tbody>
                  {documents.map((document) => (
                    <tr key={document.id}>
                      <td><FileText aria-hidden="true" /><strong>{document.original_filename}</strong></td>
                      <td>{document.source_language.toUpperCase()}</td>
                      <td><span className="status-pill active">업로드 완료</span></td>
                      <td>{new Date(document.created_at).toLocaleDateString("ko-KR")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </main>
    </div>
  );
}
