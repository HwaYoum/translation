import { Fragment, useEffect, useRef, useState } from "react";
import { LoaderCircle, ShieldCheck } from "lucide-react";

import { api } from "./api";
import { useLanguage } from "./i18n";
import type { AuditEventRecord } from "./types";

const PAGE_SIZE = 25;

const eventTypes = [
  "login_succeeded",
  "login_failed",
  "google_login_succeeded",
  "google_login_failed",
  "logout",
  "admin_access",
  "admin_access_denied",
  "admin_bootstrapped",
  "user_role_changed",
  "user_status_changed",
  "document_uploaded",
  "document_deleted",
  "extraction_review_completed",
  "translation_queued",
  "translation_started",
  "translation_completed",
  "translation_review_completed",
  "translation_failed",
  "translation_retry_queued",
  "processing_job_failed",
  "processing_job_retried",
  "artifact_downloaded"
];

export function auditPageCount(total: number, pageSize = PAGE_SIZE) {
  return Math.max(1, Math.ceil(total / pageSize));
}

export function nextAuditSelection(currentId: string | null, eventId: string) {
  return currentId === eventId ? null : eventId;
}

/** The detail rows, in order. Only sanitized server fields are ever shown. */
export function auditDetailRows(event: AuditEventRecord): [string, string][] {
  return [
    ["ID", event.id],
    ["시각", event.created_at],
    ["이벤트 종류", event.event_type],
    ["사용자", `${event.username ?? "-"} (${event.user_id ?? "-"})`],
    ["문서", event.document_filename ?? "-"],
    ["문서 UUID", event.document_id ?? "-"],
    ["프로젝트", event.project_id ?? "-"]
  ];
}

export function AuditScreen() {
  const { t } = useLanguage();
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [page, setPage] = useState(1);
  const [items, setItems] = useState<AuditEventRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [selected, setSelected] = useState<AuditEventRecord | null>(null);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState("");
  const [detailError, setDetailError] = useState("");
  const detailRequest = useRef(0);

  useEffect(() => {
    let active = true;
    setLoading(true);
    api.listAuditEvents({ ...filters, page, page_size: PAGE_SIZE })
      .then((result) => {
        if (!active) return;
        setItems(result.items);
        setTotal(result.total);
      })
      .catch((caught) => {
        if (active) {
          setError(caught instanceof Error ? t(caught.message) : t("감사 로그를 불러오지 못했습니다."));
        }
      })
      .finally(() => active && setLoading(false));
    return () => { active = false; };
  }, [filters, page, t]);

  function updateFilter(key: string, value: string) {
    setPage(1);
    setExpandedId(null);
    setSelected(null);
    setFilters((current) => ({ ...current, [key]: value }));
  }

  function toggleDetail(event: AuditEventRecord) {
    const nextId = nextAuditSelection(expandedId, event.id);
    const requestId = ++detailRequest.current;
    setExpandedId(nextId);
    setSelected(null);
    setDetailError("");
    if (!nextId) return;

    setDetailLoading(true);
    api.getAuditEvent(event.id)
      .then((detail) => {
        if (detailRequest.current === requestId) setSelected(detail);
      })
      .catch((caught) => {
        if (detailRequest.current === requestId) {
          setDetailError(caught instanceof Error ? t(caught.message) : t("감사 로그 상세를 불러오지 못했습니다."));
        }
      })
      .finally(() => {
        if (detailRequest.current === requestId) setDetailLoading(false);
      });
  }

  const pageCount = auditPageCount(total);

  return (
    <div className="file-page-scroll">
      <section className="files-page" aria-labelledby="audit-title">
        <div className="section-heading files-page-heading">
          <div>
            <h1 id="audit-title">{t("감사 로그")}</h1>
            <p>{t("로그인, 다운로드, 처리 작업 이력을 확인합니다.")}</p>
          </div>
        </div>

        <div className="audit-filters">
          <label>
            {t("시작일")}
            <input
              type="date"
              value={filters.date_from ?? ""}
              onChange={(event) => updateFilter("date_from", event.target.value)}
            />
          </label>
          <label>
            {t("종료일")}
            <input
              type="date"
              value={filters.date_to ?? ""}
              onChange={(event) => updateFilter("date_to", event.target.value)}
            />
          </label>
          <label>
            {t("사용자")}
            <input
              type="text"
              value={filters.user ?? ""}
              onChange={(event) => updateFilter("user", event.target.value)}
            />
          </label>
          <label>
            {t("이벤트 종류")}
            <select
              value={filters.event_type ?? ""}
              onChange={(event) => updateFilter("event_type", event.target.value)}
            >
              <option value="">{t("전체")}</option>
              {eventTypes.map((value) => (
                <option key={value} value={value}>{value}</option>
              ))}
            </select>
          </label>
          <label>
            {t("문서 UUID")}
            <input
              type="text"
              value={filters.document_id ?? ""}
              onChange={(event) => updateFilter("document_id", event.target.value)}
            />
          </label>
          <label>
            {t("성공 여부")}
            <select
              value={filters.success ?? ""}
              onChange={(event) => updateFilter("success", event.target.value)}
            >
              <option value="">{t("전체")}</option>
              <option value="true">{t("성공")}</option>
              <option value="false">{t("실패")}</option>
            </select>
          </label>
        </div>

        {error && <p className="file-error" role="alert">{error}</p>}

        {loading ? (
          <div className="file-empty"><LoaderCircle className="spin" /> {t("감사 로그를 불러오는 중입니다.")}</div>
        ) : items.length === 0 ? (
          <div className="file-empty"><ShieldCheck aria-hidden="true" /> {t("감사 로그가 없습니다.")}</div>
        ) : (
          <div className="document-table-wrap file-table-wrap">
            <table className="document-table file-table audit-table">
              <thead>
                <tr>
                  <th>{t("시각")}</th>
                  <th>{t("이벤트 종류")}</th>
                  <th>{t("사용자")}</th>
                  <th>{t("문서")}</th>
                  <th>{t("성공 여부")}</th>
                  <th>{t("상세")}</th>
                </tr>
              </thead>
              <tbody>
                {items.map((event) => (
                  <Fragment key={event.id}>
                  <tr>
                    <td>{event.created_at}</td>
                    <td>{event.event_type}</td>
                    <td>{event.username ?? "-"}</td>
                    <td>{event.document_filename ?? event.document_id ?? "-"}</td>
                    <td>{event.success === null ? "-" : event.success ? t("성공") : t("실패")}</td>
                    <td>
                      <button
                        className="ghost-button"
                        type="button"
                        aria-expanded={expandedId === event.id}
                        aria-controls={`audit-detail-${event.id}`}
                        onClick={() => toggleDetail(event)}
                      >{t(expandedId === event.id ? "닫기" : "상세")}</button>
                    </td>
                  </tr>
                  {expandedId === event.id && (
                    <tr className="audit-detail-row">
                      <td colSpan={6}>
                        <section
                          className="audit-detail"
                          id={`audit-detail-${event.id}`}
                          aria-label={t("감사 로그 상세")}
                        >
                          {detailLoading ? (
                            <p><LoaderCircle className="spin" /> {t("감사 로그 상세를 불러오는 중입니다.")}</p>
                          ) : detailError ? (
                            <p className="file-error" role="alert">{detailError}</p>
                          ) : selected ? (
                            <>
                              <h2>{t("감사 로그 상세")}</h2>
                              <dl>
                                {auditDetailRows(selected).map(([label, value]) => (
                                  <Fragment key={label}>
                                    <dt>{label === "ID" ? label : t(label)}</dt>
                                    <dd>{value}</dd>
                                  </Fragment>
                                ))}
                              </dl>
                              <pre>{JSON.stringify(selected.metadata, null, 2)}</pre>
                            </>
                          ) : null}
                        </section>
                      </td>
                    </tr>
                  )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <div className="audit-pagination">
          <button
            className="ghost-button"
            type="button"
            disabled={page <= 1}
            onClick={() => setPage((current) => Math.max(1, current - 1))}
          >{t("이전")}</button>
          <span>{page} / {pageCount} · {total}</span>
          <button
            className="ghost-button"
            type="button"
            disabled={page >= pageCount}
            onClick={() => setPage((current) => Math.min(pageCount, current + 1))}
          >{t("다음")}</button>
        </div>
      </section>
    </div>
  );
}
