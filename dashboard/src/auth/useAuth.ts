import { createContext, useContext } from "react";
import type { MotorGuardApiClient } from "../api/client";
import type { UserSummary } from "../types/api";

export type AuthStatus = "loading" | "authenticated" | "unauthenticated";

export interface AuthContextValue {
  status: AuthStatus;
  user: UserSummary | null;
  apiClient: MotorGuardApiClient;
  login: (username: string, password: string) => Promise<UserSummary>;
  logout: () => Promise<void>;
  getAccessToken: () => string | null;
  refreshAccessToken: () => Promise<string | null>;
}

export const AuthContext = createContext<AuthContextValue | null>(null);

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return ctx;
}
