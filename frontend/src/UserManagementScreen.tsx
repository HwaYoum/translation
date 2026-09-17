import { useEffect, useState } from "react";
import { LoaderCircle, Search, Users } from "lucide-react";

import { api } from "./api";
import { useLanguage } from "./i18n";
import type { AdminUserRecord, AdminUserUpdate } from "./types";

const PAGE_SIZE = 25;

export function userUpdateConfirmation(
  user: Pick<AdminUserRecord, "role" | "is_active">,
  update: AdminUserUpdate
): "demote" | "deactivate" | null {
  if (user.role === "admin" && update.role === "researcher") return "demote";
  if (user.is_active && update.is_active === false) return "deactivate";
  return null;
}

export function UserManagementScreen({ currentUserId }: { currentUserId: string }) {
  const { language, t } = useLanguage();
  const [users, setUsers] = useState<AdminUserRecord[]>([]);
  const [search, setSearch] = useState("");
  const [role, setRole] = useState("");
  const [active, setActive] = useState("");
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [updatingId, setUpdatingId] = useState<string | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let mounted = true;
    setLoading(true);
    setError("");
    api.listAdminUsers({
      search,
      role,
      is_active: active,
      page,
      page_size: PAGE_SIZE
    })
      .then((result) => {
        if (!mounted) return;
        setUsers(result.items);
        setTotal(result.total);
      })
      .catch((caught) => {
        if (mounted) {
          setError(caught instanceof Error ? t(caught.message) : t("사용자 목록을 불러오지 못했습니다."));
        }
      })
      .finally(() => mounted && setLoading(false));
    return () => { mounted = false; };
  }, [active, page, role, search, t]);

  async function updateUser(user: AdminUserRecord, update: AdminUserUpdate) {
    const confirmation = userUpdateConfirmation(user, update);
    if (confirmation && !window.confirm(t(
      confirmation === "demote"
        ? "관리자 권한을 해제하시겠습니까?"
        : "이 사용자를 비활성화하시겠습니까?"
    ))) return;

    setUpdatingId(user.id);
    setError("");
    try {
      const updated = await api.updateAdminUser(user.id, update);
      setUsers((items) => items.map((item) => item.id === updated.id ? updated : item));
    } catch (caught) {
      setError(caught instanceof Error ? t(caught.message) : t("사용자 정보를 변경하지 못했습니다."));
    } finally {
      setUpdatingId(null);
    }
  }

  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const date = (value: string | null) => value
    ? new Date(value).toLocaleString(language === "ko" ? "ko-KR" : "en-GB")
    : "-";

  return (
    <div className="file-page-scroll">
      <section className="files-page" aria-labelledby="user-management-title">
        <div className="section-heading files-page-heading">
          <div>
            <h1 id="user-management-title">{t("사용자 관리")}</h1>
            <p>{t("사용자 역할과 계정 활성 상태를 관리합니다.")}</p>
          </div>
        </div>

        <div className="audit-filters">
          <label>
            {t("사용자 검색")}
            <span className="admin-user-search">
              <Search aria-hidden="true" />
              <input
                type="search"
                value={search}
                onChange={(event) => { setSearch(event.target.value); setPage(1); }}
              />
            </span>
          </label>
          <label>
            {t("역할")}
            <select value={role} onChange={(event) => { setRole(event.target.value); setPage(1); }}>
              <option value="">{t("전체")}</option>
              <option value="admin">admin</option>
              <option value="researcher">researcher</option>
            </select>
          </label>
          <label>
            {t("활성 상태")}
            <select value={active} onChange={(event) => { setActive(event.target.value); setPage(1); }}>
              <option value="">{t("전체")}</option>
              <option value="true">{t("활성")}</option>
              <option value="false">{t("비활성")}</option>
            </select>
          </label>
        </div>

        {error && <p className="file-error" role="alert">{error}</p>}
        {loading ? (
          <div className="file-empty"><LoaderCircle className="spin" /> {t("사용자 목록을 불러오는 중입니다.")}</div>
        ) : users.length === 0 ? (
          <div className="file-empty"><Users aria-hidden="true" /> {t("사용자가 없습니다.")}</div>
        ) : (
          <div className="document-table-wrap file-table-wrap">
            <table className="document-table admin-user-table">
              <thead>
                <tr>
                  <th>{t("사용자")}</th>
                  <th>{t("역할")}</th>
                  <th>{t("활성 상태")}</th>
                  <th>{t("가입 시각")}</th>
                  <th>{t("마지막 로그인")}</th>
                  <th>{t("계정 제어")}</th>
                </tr>
              </thead>
              <tbody>
                {users.map((managedUser) => {
                  const isSelf = managedUser.id === currentUserId;
                  const updating = updatingId === managedUser.id;
                  return (
                    <tr key={managedUser.id}>
                      <td>{managedUser.username}{isSelf ? ` (${t("현재 계정")})` : ""}</td>
                      <td>
                        <select
                          aria-label={t("{username} 역할", { username: managedUser.username })}
                          value={managedUser.role}
                          disabled={isSelf || updating}
                          onChange={(event) => void updateUser(managedUser, {
                            role: event.target.value as AdminUserRecord["role"]
                          })}
                        >
                          <option value="admin">admin</option>
                          <option value="researcher">researcher</option>
                        </select>
                      </td>
                      <td>{managedUser.is_active ? t("활성") : t("비활성")}</td>
                      <td>{date(managedUser.created_at)}</td>
                      <td>{date(managedUser.last_login)}</td>
                      <td>
                        <button
                          className="ghost-button"
                          type="button"
                          disabled={isSelf || updating}
                          onClick={() => void updateUser(managedUser, {
                            is_active: !managedUser.is_active
                          })}
                        >{managedUser.is_active ? t("비활성화") : t("활성화")}</button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        <div className="audit-pagination">
          <button className="ghost-button" type="button" disabled={page <= 1} onClick={() => setPage(page - 1)}>{t("이전")}</button>
          <span>{page} / {pageCount} · {total}</span>
          <button className="ghost-button" type="button" disabled={page >= pageCount} onClick={() => setPage(page + 1)}>{t("다음")}</button>
        </div>
      </section>
    </div>
  );
}
