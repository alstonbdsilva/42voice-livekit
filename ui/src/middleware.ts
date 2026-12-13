import type { NextRequest } from 'next/server';
import { NextResponse } from 'next/server';

import { getServerBackendUrl } from '@/lib/apiClient';
import { OSS_REFRESH_COOKIE, OSS_TOKEN_COOKIE, OSS_USER_COOKIE } from '@/lib/auth/cookies';
import {
  clearSessionCookies,
  jwtExpiry,
  refreshSession,
  tokenNeedsRefresh,
  writeSessionTokens,
} from '@/lib/auth/sessionRefresh';

// Paths that don't require authentication in OSS mode.
// `/embed` serves the public website widget (e.g. /embed/voice42-widget.js),
// which must be fetchable without a session cookie so third-party sites can
// embed it — otherwise the middleware 307-redirects the asset to /auth/login.
const PUBLIC_PATHS = [
  '/auth/login',
  '/auth/signup',
  '/auth/forgot-password',
  '/auth/reset-password',
  '/auth/oauth/complete',
  '/embed',
];

let cachedAuthProvider: string | null = null;

async function fetchAuthProvider(): Promise<string> {
  if (cachedAuthProvider) {
    return cachedAuthProvider;
  }

  try {
    const backendUrl = getServerBackendUrl();
    const res = await fetch(`${backendUrl}/api/v1/health`);
    if (res.ok) {
      const data = await res.json();
      // Only cache a DEFINITIVE answer from the backend. Never cache a failure:
      // this is a module-scoped cache with no TTL, so a single early request
      // during container startup (before the api service is reachable) would
      // otherwise poison it to 'local' for the life of the worker — redirecting
      // every Stack user to the local /auth/login form even though the backend
      // reports `stack`.
      cachedAuthProvider = (data.auth_provider as string) || 'local';
      return cachedAuthProvider;
    }
  } catch {
    // Backend not reachable — fall through without caching so we retry next request.
  }

  // Provider unknown (backend unreachable). Return a non-'local' sentinel so the
  // middleware does NOT guard/redirect: assuming 'local' here would bounce Stack
  // users to /auth/login. Deliberately not cached — the next request retries.
  return 'unknown';
}

export async function middleware(request: NextRequest) {
  const authProvider = await fetchAuthProvider();

  // Only handle OSS mode
  if (authProvider !== 'local') {
    return NextResponse.next();
  }

  let token = request.cookies.get(OSS_TOKEN_COOKIE)?.value;
  const refreshToken = request.cookies.get(OSS_REFRESH_COOKIE)?.value;
  const userCookie = request.cookies.get(OSS_USER_COOKIE)?.value;
  const { pathname } = request.nextUrl;

  // Allow public paths without auth. Match on a path-segment boundary (exact
  // match or a `/`-delimited subpath) rather than a bare prefix, so a public
  // entry like `/embed` exempts `/embed` and `/embed/...` but NOT sibling
  // routes such as `/embed-admin` — a bare startsWith would let those bypass
  // authentication.
  if (PUBLIC_PATHS.some((p) => pathname === p || pathname.startsWith(`${p}/`))) {
    return NextResponse.next();
  }

  const toLogin = () => {
    const response = NextResponse.redirect(new URL('/auth/login', request.url));
    clearSessionCookies(response.cookies, request);
    return response;
  };

  // Refresh the 15-minute access token before it expires (Phase 2). The new
  // pair goes on the request too, so server components rendering this very
  // request read the fresh token.
  let refreshed: { token: string; refreshToken: string } | null = null;
  if (refreshToken && (!token || tokenNeedsRefresh(token))) {
    const result = await refreshSession(refreshToken, request.headers.get('user-agent'));
    if (result.ok) {
      refreshed = { token: result.token, refreshToken: result.refreshToken };
      token = result.token;
      request.cookies.set(OSS_TOKEN_COOKIE, result.token);
      request.cookies.set(OSS_REFRESH_COOKIE, result.refreshToken);
    } else if (result.definitive) {
      return toLogin();
    }
    // Otherwise (a parallel refresh won, backend unreachable) let the page
    // load; the browser already has, or will get, the winner's cookies.
  } else if (!refreshToken && token) {
    // Legacy 30-day token without a refresh token: fine until it expires.
    const exp = jwtExpiry(token);
    if (exp !== null && exp * 1000 <= Date.now()) return toLogin();
  }

  const withTokens = (response: NextResponse) => {
    if (refreshed) writeSessionTokens(response.cookies, request, refreshed.token, refreshed.refreshToken);
    return response;
  };
  const next = () => withTokens(NextResponse.next({ request: { headers: request.headers } }));

  // If no token, redirect to login
  if (!token) {
    if (refreshToken) return next();
    const loginUrl = new URL('/auth/login', request.url);
    return NextResponse.redirect(loginUrl);
  }

  // If user must change password on initial login, force redirect to /auth/change-password
  if (userCookie) {
    try {
      const parsed = JSON.parse(userCookie);
      if (parsed.must_change_password) {
        if (!pathname.startsWith('/auth/change-password')) {
          const changePwdUrl = new URL('/auth/change-password', request.url);
          return withTokens(NextResponse.redirect(changePwdUrl));
        }
        return next();
      }
    } catch {}
  }

  // If password change is not required, prevent navigating back to /auth/change-password
  if (pathname === '/auth/change-password') {
    return withTokens(NextResponse.redirect(new URL('/overview', request.url)));
  }

  return next();
}

// Configure which routes the middleware runs on
export const config = {
  matcher: [
    /*
     * Match all request paths except:
     * - api routes
     * - _next/static (static files)
     * - _next/image (image optimization files)
     * - favicon.ico (favicon file)
     * - public static assets (anything with a file extension, e.g. /voice42-logo.png)
     */
    '/((?!api|_next/static|_next/image|favicon.ico|.*\\.(?:png|jpe?g|gif|svg|webp|avif|ico|woff2?|ttf|otf)).*)',
  ],
};
