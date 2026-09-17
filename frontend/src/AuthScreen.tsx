import { FormEvent, useEffect, useRef, useState } from "react";
import { LoaderCircle } from "lucide-react";

import { api } from "./api";
import { BrandLogo } from "./BrandLogo";
import { LanguageSelect, useLanguage } from "./i18n";
import type { User } from "./types";

interface GoogleIdApi {
  initialize: (options: {
    client_id: string;
    callback: (response: { credential: string }) => void;
  }) => void;
  renderButton: (
    element: HTMLElement,
    options: { theme: string; size: string; text: string; width: number; locale: string }
  ) => void;
}

let googleApiPromise: Promise<GoogleIdApi> | null = null;
let googleCredentialHandler: ((credential: string) => void) | null = null;
let initializedGoogleClientId = "";

function loadGoogleIdentity(): Promise<GoogleIdApi> {
  const current = (window as typeof window & {
    google?: { accounts?: { id?: GoogleIdApi } };
  }).google?.accounts?.id;
  if (current) return Promise.resolve(current);
  if (googleApiPromise) return googleApiPromise;

  googleApiPromise = new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = "https://accounts.google.com/gsi/client";
    script.async = true;
    script.onload = () => {
      const api = (window as typeof window & {
        google?: { accounts?: { id?: GoogleIdApi } };
      }).google?.accounts?.id;
      if (api) resolve(api);
      else reject(new Error("Google 로그인을 불러오지 못했습니다."));
    };
    script.onerror = () => reject(new Error("Google 로그인을 불러오지 못했습니다."));
    document.head.append(script);
  });
  return googleApiPromise;
}

export function AuthScreen({ onAuthenticated }: { onAuthenticated: (user: User) => void }) {
  const { language, t } = useLanguage();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [inviteCode, setInviteCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const googleButtonRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (mode !== "login") return;
    let active = true;

    api.googleConfig()
      .then(async ({ client_id: clientId }) => {
        if (!clientId) return;
        const google = await loadGoogleIdentity();
        if (!active || !googleButtonRef.current) return;

        googleCredentialHandler = async (credential) => {
          setBusy(true);
          setError("");
          setNotice("");
          try {
            onAuthenticated(await api.googleLogin(credential));
          } catch (caught) {
            setError(
              caught instanceof Error ? t(caught.message) : t("요청을 처리하지 못했습니다.")
            );
          } finally {
            setBusy(false);
          }
        };
        if (initializedGoogleClientId !== clientId) {
          google.initialize({
            client_id: clientId,
            callback: ({ credential }) => googleCredentialHandler?.(credential)
          });
          initializedGoogleClientId = clientId;
        }
        googleButtonRef.current.replaceChildren();
        google.renderButton(googleButtonRef.current, {
          theme: "outline",
          size: "large",
          text: "continue_with",
          width: 356,
          locale: language
        });
      })
      .catch((caught) => {
        if (active) {
          setError(
            caught instanceof Error ? t(caught.message) : t("Google 로그인을 불러오지 못했습니다.")
          );
        }
      });

    return () => {
      active = false;
      googleCredentialHandler = null;
    };
  }, [language, mode, onAuthenticated, t]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      if (mode === "login") {
        onAuthenticated(await api.login(username, password));
      } else {
        await api.register(username, password, inviteCode);
        setMode("login");
        setPassword("");
        setInviteCode("");
        setNotice(t("회원가입이 완료되었습니다. 로그인해 주세요."));
      }
    } catch (caught) {
      setError(caught instanceof Error ? t(caught.message) : t("요청을 처리하지 못했습니다."));
    } finally {
      setBusy(false);
    }
  }

  function changeMode(nextMode: "login" | "register") {
    setMode(nextMode);
    setError("");
    setNotice("");
  }

  return (
    <main className="auth-page">
      <section className="auth-card" aria-labelledby="auth-title">
        <LanguageSelect className="auth-language-select" />
        <div className="auth-brand">
          <BrandLogo />
          <span>LITAILAB</span>
        </div>
        <div className="auth-heading">
          <p>{t("판결문 추출·교정·번역 시스템")}</p>
          <h1 id="auth-title">{mode === "login" ? t("로그인") : t("회원가입")}</h1>
        </div>

        <div className="auth-tabs" role="tablist" aria-label={t("계정 메뉴")}>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "login"}
            className={mode === "login" ? "active" : ""}
            onClick={() => changeMode("login")}
          >
            {t("로그인")}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "register"}
            className={mode === "register" ? "active" : ""}
            onClick={() => changeMode("register")}
          >
            {t("회원가입")}
          </button>
        </div>

        <form className="auth-form" onSubmit={submit}>
          <label>
            {t("아이디")}
            <input
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              autoComplete="username"
              minLength={mode === "register" ? 3 : 1}
              maxLength={100}
              required
            />
          </label>
          <label>
            {t("비밀번호")}
            <input
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              minLength={mode === "register" ? 8 : 1}
              maxLength={128}
              required
            />
          </label>
          {mode === "register" && (
            <label>
              {t("초대 코드")}
              <input
                type="password"
                value={inviteCode}
                onChange={(event) => setInviteCode(event.target.value)}
                autoComplete="off"
                maxLength={256}
                required
              />
            </label>
          )}
          {error && <p className="form-message error" role="alert">{error}</p>}
          {notice && <p className="form-message success" role="status">{notice}</p>}
          <button className="primary-button auth-submit" type="submit" disabled={busy}>
            {busy && <LoaderCircle className="spin" aria-hidden="true" />}
            {mode === "login" ? t("로그인") : t("계정 만들기")}
          </button>
        </form>
        {mode === "login" && (
          <>
            <div className="auth-divider"><span>{t("또는")}</span></div>
            <div
              ref={googleButtonRef}
              className="google-login"
              aria-label={t("Google 계정으로 로그인")}
              aria-busy={busy}
            />
          </>
        )}
      </section>
    </main>
  );
}
