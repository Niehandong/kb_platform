// 当前登录的账号，以及平台已启用的模块。应用启动时读取一次，登录、改密后更新。
import { createContext, ReactNode, useCallback, useContext, useEffect, useState } from "react";
import { Account, http, ModulesInfo, tokenStore } from "./api";

interface AuthState {
  account: Account | null;
  /** 已启用的模块；登录后才有 */
  modules: ModulesInfo | null;
  loading: boolean;
  signIn: (token: string, account: Account) => void;
  signOut: () => void;
  refresh: () => Promise<void>;
}

const AuthContext = createContext<AuthState>(null!);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [account, setAccount] = useState<Account | null>(null);
  const [modules, setModules] = useState<ModulesInfo | null>(null);
  const [loading, setLoading] = useState(true);

  // 账号必须先改初始密码时，/modules 会被拒绝；改完密码后 account 变化会再读一次
  useEffect(() => {
    if (!account || account.must_change_password) return;
    http
      .get<ModulesInfo>("/modules")
      .then((r) => setModules(r.data))
      .catch(() => setModules(null));
  }, [account]);

  const refresh = useCallback(async () => {
    if (!tokenStore.get()) {
      setAccount(null);
      setLoading(false);
      return;
    }
    try {
      setAccount((await http.get<Account>("/auth/me")).data);
    } catch {
      setAccount(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const signIn = (token: string, next: Account) => {
    tokenStore.set(token);
    setAccount(next);
  };
  const signOut = () => {
    // 让认证服务删掉这个会话；失败也照常清掉本地凭证
    http.post("/auth/logout").catch(() => undefined);
    tokenStore.clear();
    setAccount(null);
    setModules(null);
  };

  return (
    <AuthContext.Provider value={{ account, modules, loading, signIn, signOut, refresh }}>{children}</AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);
