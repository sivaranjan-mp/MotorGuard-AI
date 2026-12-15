/**
 * Token storage strategy:
 * - Short-lived JWT access token is kept strictly in memory (never localStorage/sessionStorage)
 *   to limit exposure to XSS token theft.
 * - Rotating refresh token is stored in tab-scoped sessionStorage (cleared when the tab closes
 *   or on explicit logout) because the backend uses JSON refresh-token rotation rather than
 *   HttpOnly cookies.
 */

const REFRESH_TOKEN_KEY = "motorguard.refresh_token";

let inMemoryAccessToken: string | null = null;

export function getAccessTokenFromMemory(): string | null {
  return inMemoryAccessToken;
}

export function setAccessTokenInMemory(token: string | null): void {
  inMemoryAccessToken = token;
}

export function getStoredRefreshToken(): string | null {
  try {
    return window.sessionStorage.getItem(REFRESH_TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setStoredRefreshToken(token: string | null): void {
  try {
    if (token === null) {
      window.sessionStorage.removeItem(REFRESH_TOKEN_KEY);
    } else {
      window.sessionStorage.setItem(REFRESH_TOKEN_KEY, token);
    }
  } catch {
    // Ignore storage unavailability in restricted browser contexts.
  }
}

export function clearAllTokens(): void {
  inMemoryAccessToken = null;
  setStoredRefreshToken(null);
}
