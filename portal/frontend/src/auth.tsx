// 当前登录的账号。登录、改密在认证管理界面（/auth/login），这里只读取。
import { createContext, ReactNode, useContext, useEffect, useState } from "react";
import { Account, http, tokenStore } from "./api";
import { loginUrl } from "./platform/apps";

interface AuthState {
  account: Account | null;
  signOut: () => void;
}

const AuthContext = createContext<AuthState>(null!);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [account, setAccount] = useState<Account | null>(null);

  useEffect(() => {
    if (!tokenStore.get()) {
      location.replace(loginUrl());
      return;
    }
    http.get<Account>("/auth/me").then((r) => {
      if (r.data.must_change_password) location.replace(`/auth/change-password?redirect=${encodeURIComponent(location.pathname)}`);
      else setAccount(r.data);
    });
  }, []);

  const signOut = () => {
    http.post("/auth/logout").catch(() => undefined).finally(() => {
      tokenStore.clear();
      location.replace(loginUrl("/"));
    });
  };

  if (!account) return null;
  return <AuthContext.Provider value={{ account, signOut }}>{children}</AuthContext.Provider>;
}

export const useAuth = () => useContext(AuthContext);
