import { useEffect, useState } from "react";
import { LoaderCircle } from "lucide-react";

import { api } from "./api";
import { AuthScreen } from "./AuthScreen";
import { FilesScreen } from "./FilesScreen";
import { useLanguage } from "./i18n";
import type { User } from "./types";

function App() {
  const { t } = useLanguage();
  const [user, setUser] = useState<User | null | undefined>(undefined);

  useEffect(() => {
    api.me().then(setUser).catch(() => setUser(null));
  }, []);

  async function logout() {
    try {
      await api.logout();
    } finally {
      setUser(null);
    }
  }

  if (user === undefined) {
    return (
      <main className="entry-loading" aria-label={t("로그인 상태 확인 중")}>
        <LoaderCircle className="spin" aria-hidden="true" />
      </main>
    );
  }
  if (user === null) return <AuthScreen onAuthenticated={setUser} />;
  return <FilesScreen user={user} onLogout={logout} />;
}

export default App;
