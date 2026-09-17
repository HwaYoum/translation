import { FormEvent, useEffect, useState } from "react";
import {
  Archive,
  FolderOpen,
  LoaderCircle,
  LogOut,
  Pencil,
  Plus
} from "lucide-react";

import { api } from "./api";
import { BrandLogo } from "./BrandLogo";
import type { Project, User } from "./types";

export function ProjectsScreen({
  user,
  onLogout,
  onOpen
}: {
  user: User;
  onLogout: () => void | Promise<void>;
  onOpen: (project: Project) => void;
}) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<Project | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");

  useEffect(() => {
    let active = true;
    api.listProjects()
      .then((items) => active && setProjects(items))
      .catch((caught) => {
        if (active) setError(caught instanceof Error ? caught.message : "프로젝트를 불러오지 못했습니다.");
      })
      .finally(() => active && setLoading(false));
    return () => { active = false; };
  }, []);

  function openCreate() {
    setEditing(null);
    setName("");
    setDescription("");
    setError("");
    setFormOpen(true);
  }

  function openEdit(project: Project) {
    setEditing(project);
    setName(project.name);
    setDescription(project.description ?? "");
    setError("");
    setFormOpen(true);
  }

  async function saveProject(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const payload = { name: name.trim(), description: description.trim() || null };
      if (editing) {
        const updated = await api.updateProject(editing.id, payload);
        setProjects((items) => items.map((item) => item.id === updated.id ? updated : item));
      } else {
        const created = await api.createProject(payload);
        setProjects((items) => [created, ...items]);
      }
      setFormOpen(false);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "프로젝트를 저장하지 못했습니다.");
    } finally {
      setBusy(false);
    }
  }

  async function archiveProject(project: Project) {
    if (!window.confirm(`'${project.name}' 프로젝트를 보관할까요?`)) return;
    setError("");
    try {
      const updated = await api.updateProject(project.id, { status: "archived" });
      setProjects((items) => items.map((item) => item.id === updated.id ? updated : item));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "프로젝트를 보관하지 못했습니다.");
    }
  }

  return (
    <div className="app-shell projects-shell">
      <aside className="sidebar">
        <div className="brand">
          <BrandLogo />
          LITAILAB
        </div>
        <button className="create-task" type="button" onClick={openCreate}>
          <Plus aria-hidden="true" /> 새 프로젝트
        </button>
        <div className="nav-label"><FolderOpen aria-hidden="true" /> 프로젝트</div>
        <div className="project-sidebar-copy">
          <strong>{user.username}</strong>
          <span>내 프로젝트 {projects.length}개</span>
        </div>
        <button className="sidebar-logout" type="button" onClick={() => void onLogout()}>
          <LogOut aria-hidden="true" /> 로그아웃
        </button>
      </aside>

      <main className="main project-main">
        <header className="topbar">
          <div className="file-title"><FolderOpen aria-hidden="true" /><span>프로젝트 목록</span></div>
          <span className="signed-in-user">{user.username}</span>
        </header>
        <section className="projects-content" aria-labelledby="projects-title">
          <div className="projects-heading">
            <div>
              <h1 id="projects-title">프로젝트</h1>
              <p>판결문 작업을 프로젝트별로 관리합니다.</p>
            </div>
            <button className="primary-button large" type="button" onClick={openCreate}>
              <Plus aria-hidden="true" /> 새 프로젝트
            </button>
          </div>

          {error && <p className="project-error" role="alert">{error}</p>}
          {loading ? (
            <div className="projects-empty"><LoaderCircle className="spin" /> 프로젝트를 불러오는 중입니다.</div>
          ) : projects.length === 0 ? (
            <div className="projects-empty">
              <FolderOpen aria-hidden="true" />
              <strong>아직 프로젝트가 없습니다.</strong>
              <span>새 프로젝트를 만들어 작업을 시작하세요.</span>
            </div>
          ) : (
            <div className="project-grid">
              {projects.map((project) => (
                <article className={`project-card ${project.status}`} key={project.id}>
                  <div className="project-card-head">
                    <span className="project-icon"><FolderOpen aria-hidden="true" /></span>
                    <span className={`status-pill ${project.status}`}>
                      {project.status === "active" ? "진행 중" : "보관됨"}
                    </span>
                  </div>
                  <h2>{project.name}</h2>
                  <p>{project.description || "설명이 없습니다."}</p>
                  <small>수정 {new Date(project.updated_at).toLocaleDateString("ko-KR")}</small>
                  <div className="project-card-actions">
                    {project.status === "active" && (
                      <button className="secondary-button" type="button" onClick={() => onOpen(project)}>
                        <FolderOpen aria-hidden="true" /> 열기
                      </button>
                    )}
                    <button className="ghost-button" type="button" onClick={() => openEdit(project)}>
                      <Pencil aria-hidden="true" /> 수정
                    </button>
                    {project.status === "active" && (
                      <button className="ghost-button" type="button" onClick={() => void archiveProject(project)}>
                        <Archive aria-hidden="true" /> 보관
                      </button>
                    )}
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>
      </main>

      {formOpen && (
        <div className="project-modal-backdrop" role="presentation">
          <section className="project-modal" role="dialog" aria-modal="true" aria-labelledby="project-form-title">
            <div className="project-modal-head">
              <h2 id="project-form-title">{editing ? "프로젝트 수정" : "새 프로젝트"}</h2>
              <button type="button" aria-label="닫기" onClick={() => setFormOpen(false)}>×</button>
            </div>
            <form onSubmit={saveProject}>
              <label>
                프로젝트 이름
                <input value={name} onChange={(event) => setName(event.target.value)} maxLength={200} required autoFocus />
              </label>
              <label>
                설명
                <textarea value={description} onChange={(event) => setDescription(event.target.value)} maxLength={4000} rows={5} />
              </label>
              <div className="project-modal-actions">
                <button className="ghost-button" type="button" onClick={() => setFormOpen(false)}>취소</button>
                <button className="primary-button" type="submit" disabled={busy || !name.trim()}>
                  {busy && <LoaderCircle className="spin" aria-hidden="true" />}
                  저장
                </button>
              </div>
            </form>
          </section>
        </div>
      )}
    </div>
  );
}
