/**
 * Server-side access-token refresh for local auth (Phase 2), shared by the
 * middleware (edge) and the /api/auth/{oss,refresh} route handlers (node).
 *
 * The refresh token lives only in the httpOnly OSS_REFRESH_COOKIE; the
 * backend rotates it on every use and treats a replayed old token as theft.
 * To avoid a refresh avalanche (many prefetches/tabs refreshing with the same
 * token at once), refreshes are single-flight per token in each runtime, and
 * a just-finished result is reused for a few seconds by late duplicates. A
 * duplicate that still loses the race gets `refresh_superseded` from the
 * backend, which is reported as non-definitive: the browser will already
 * have the winner's cookies, so callers must not sign the user out for it.
 */
import type { NextRequest } from 'next/server';

import { getServerBackendUrl } from '@/lib/apiClient';

import {
  OSS_REFRESH_COOKIE,
  OSS_TOKEN_COOKIE,
  OSS_USER_COOKIE,
  SESSION_MAX_AGE,
  sessionCookieOptions,
} from './cookies';

/** Refresh when the access token has less than this left. */
export const REFRESH_SKEW_SECONDS = 60;
const RECENT_RESULT_MS = 10_000;

export type RefreshResult =
  | { ok: true; token: string; refreshToken: string; expiresIn: number }
  | { ok: false; definitive: boolean; code?: string };

/** `exp` (seconds) of a JWT, without verifying it. Null if unreadable. */
export function jwtExpiry(token: string | undefined | null): number | null {
  try {
    const part = (token ?? '').split('.')[1];
    if (!part) return null;
    const b64 = part.replace(/-/g, '+').replace(/_/g, '/');
    const json = atob(b64.padEnd(Math.ceil(b64.length / 4) * 4, '='));
    const exp = JSON.parse(json).exp;
    return typeof exp === 'number' ? exp : null;
  } catch {
    return null;
  }
}

/** True when the token expires within `skewSeconds` (or already has). */
export function tokenNeedsRefresh(
  token: string | undefined | null,
  skewSeconds = REFRESH_SKEW_SECONDS,
  now = Date.now(),
): boolean {
  const exp = jwtExpiry(token);
  return exp !== null && exp * 1000 - now < skewSeconds * 1000;
}

const inflight = new Map<string, Promise<RefreshResult>>();
const recent = new Map<string, { at: number; result: RefreshResult }>();

async function callBackend(refreshToken: string, userAgent?: string | null): Promise<RefreshResult> {
  try {
    const headers: Record<string, string> = { 'Content-Type': 'application/json' };
    if (userAgent) headers['User-Agent'] = userAgent;
    const res = await fetch(`${getServerBackendUrl()}/api/v1/auth/token/refresh`, {
      method: 'POST',
      headers,
      body: JSON.stringify({ refresh_token: refreshToken }),
      cache: 'no-store',
    });
    if (res.ok) {
      const data = await res.json();
      return { ok: true, token: data.token, refreshToken: data.refresh_token, expiresIn: data.expires_in };
    }
    let code: string | undefined;
    try {
      code = (await res.json())?.detail?.code;
    } catch {
      // not JSON
    }
    if (res.status === 401 && code === 'refresh_superseded') return { ok: false, definitive: false, code };
    // Invalid / expired / revoked / reused refresh token, or a disabled account.
    if (res.status === 401 || res.status === 403) return { ok: false, definitive: true, code };
    return { ok: false, definitive: false, code };
  } catch {
    return { ok: false, definitive: false }; // backend unreachable: try again later
  }
}

/** Single-flight refresh of one refresh token. */
export function refreshSession(refreshToken: string, userAgent?: string | null): Promise<RefreshResult> {
  const now = Date.now();
  for (const [key, entry] of recent) {
    if (now - entry.at > RECENT_RESULT_MS) recent.delete(key);
  }
  const done = recent.get(refreshToken);
  if (done) return Promise.resolve(done.result);

  let pending = inflight.get(refreshToken);
  if (!pending) {
    pending = callBackend(refreshToken, userAgent)
      .then((result) => {
        if (result.ok) recent.set(refreshToken, { at: Date.now(), result });
        return result;
      })
      .finally(() => inflight.delete(refreshToken));
    inflight.set(refreshToken, pending);
  }
  return pending;
}

type CookieWriter = {
  set: (name: string, value: string, options: ReturnType<typeof sessionCookieOptions>) => unknown;
};

/** Write the refreshed token pair. */
export function writeSessionTokens(
  store: CookieWriter,
  request: NextRequest,
  token: string,
  refreshToken: string,
): void {
  const options = sessionCookieOptions(request, SESSION_MAX_AGE);
  store.set(OSS_TOKEN_COOKIE, token, options);
  store.set(OSS_REFRESH_COOKIE, refreshToken, options);
}

/** Clear every session cookie (same attributes as when set). */
export function clearSessionCookies(store: CookieWriter, request: NextRequest): void {
  const options = sessionCookieOptions(request, 0);
  store.set(OSS_TOKEN_COOKIE, '', options);
  store.set(OSS_USER_COOKIE, '', options);
  store.set(OSS_REFRESH_COOKIE, '', options);
}
