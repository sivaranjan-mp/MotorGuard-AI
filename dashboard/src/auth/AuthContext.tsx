import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { MotorGuardApiClient } from "../api/client";
import type { TokenResponse, UserSummary } from "../types/api";
import {
  clearAllTokens,
  getAccessTokenFromMemory,
  getStoredRefreshToken,
  setAccessTokenInMemory,
  setStoredRefreshToken,
} from "./tokenStorage";
import {
  AuthContext,
  type AuthContextValue,
  type AuthStatus,
} from "./useAuth";

const REFRESH_LEAD_SECONDS = 60;
const MIN_REFRESH_DELAY_MS = 5_000;

export interface AuthProviderProps {
  children: ReactNode;
  baseUrl?: string;
}

export function AuthProvider({ children, baseUrl }: AuthProviderProps) {
  const [status, setStatus] = useState<AuthStatus>(() =>
    getStoredRefreshToken() ? "loading" : "unauthenticated",
  );
  const [user, setUser] = useState<UserSummary | null>(null);

  const refreshTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const inflightRefreshRef = useRef<Promise<string | null> | null>(null);
  const unauthenticatedClientRef = useRef<MotorGuardApiClient | null>(null);

  if (unauthenticatedClientRef.current === null) {
    unauthenticatedClientRef.current = new MotorGuardApiClient({ baseUrl });
  }

  const clearRefreshTimer = useCallback(() => {
    if (refreshTimerRef.current !== null) {
      clearTimeout(refreshTimerRef.current);
      refreshTimerRef.current = null;
    }
  }, []);

  const clearSessionState = useCallback(() => {
    clearRefreshTimer();
    clearAllTokens();
    setUser(null);
    setStatus("unauthenticated");
  }, [clearRefreshTimer]);

  const scheduleAutoRefreshRef = useRef<(expiresInSec: number) => void>(() => {});

  const applyTokenResponse = useCallback((tokenResp: TokenResponse) => {
    setAccessTokenInMemory(tokenResp.access_token);
    setStoredRefreshToken(tokenResp.refresh_token);
    setUser(tokenResp.user);
    setStatus("authenticated");
    scheduleAutoRefreshRef.current(tokenResp.expires_in);
  }, []);

  const refreshAccessToken = useCallback(async (): Promise<string | null> => {
    if (inflightRefreshRef.current) {
      return inflightRefreshRef.current;
    }

    const storedRefresh = getStoredRefreshToken();
    if (!storedRefresh) {
      clearSessionState();
      return null;
    }

    const promise = (async (): Promise<string | null> => {
      try {
        const client = unauthenticatedClientRef.current;
        if (!client) {
          return null;
        }
        const tokenResp = await client.refresh({
          refresh_token: storedRefresh,
        });
        applyTokenResponse(tokenResp);
        return tokenResp.access_token;
      } catch {
        clearSessionState();
        return null;
      } finally {
        inflightRefreshRef.current = null;
      }
    })();

    inflightRefreshRef.current = promise;
    return promise;
  }, [applyTokenResponse, clearSessionState]);

  scheduleAutoRefreshRef.current = (expiresInSec: number) => {
    clearRefreshTimer();
    const leadMs = Math.min(
      REFRESH_LEAD_SECONDS * 1000,
      Math.floor((expiresInSec * 1000) / 3),
    );
    const delayMs = Math.max(
      MIN_REFRESH_DELAY_MS,
      expiresInSec * 1000 - leadMs,
    );
    refreshTimerRef.current = setTimeout(() => {
      void refreshAccessToken();
    }, delayMs);
  };

  const apiClient = useMemo(
    () =>
      new MotorGuardApiClient({
        baseUrl,
        auth: {
          getAccessToken: getAccessTokenFromMemory,
          refreshAccessToken,
          onAuthFailure: clearSessionState,
        },
      }),
    [baseUrl, refreshAccessToken, clearSessionState],
  );

  // Hydrate existing tab session on mount using stored refresh token.
  useEffect(() => {
    let active = true;
    const storedRefresh = getStoredRefreshToken();
    if (!storedRefresh) {
      setStatus("unauthenticated");
      return () => {
        active = false;
      };
    }

    void refreshAccessToken().then((token) => {
      if (!active) {
        return;
      }
      if (!token) {
        setStatus("unauthenticated");
      }
    });

    return () => {
      active = false;
      clearRefreshTimer();
    };
  }, [refreshAccessToken, clearRefreshTimer]);

  const login = useCallback(
    async (username: string, password: string): Promise<UserSummary> => {
      const client = unauthenticatedClientRef.current;
      if (!client) {
        throw new Error("API client not initialized");
      }
      const tokenResp = await client.login({ username, password });
      applyTokenResponse(tokenResp);
      return tokenResp.user;
    },
    [applyTokenResponse],
  );

  const logout = useCallback(async (): Promise<void> => {
    const storedRefresh = getStoredRefreshToken();
    const currentAccess = getAccessTokenFromMemory();
    try {
      if (currentAccess) {
        await apiClient.logout(
          storedRefresh ? { refresh_token: storedRefresh } : undefined,
        );
      }
    } catch {
      // Best-effort server revocation; always clear local state.
    } finally {
      clearSessionState();
    }
  }, [apiClient, clearSessionState]);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      apiClient,
      login,
      logout,
      getAccessToken: getAccessTokenFromMemory,
      refreshAccessToken,
    }),
    [status, user, apiClient, login, logout, refreshAccessToken],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
