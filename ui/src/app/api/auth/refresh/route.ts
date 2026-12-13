/*
  Refresh the access token with the httpOnly refresh cookie (Phase 2).
  200 {token}: new pair stored in cookies.
  401: the session is over (revoked, expired, reused, no refresh token);
       cookies cleared, the caller sends the user to /auth/login.
  409: not now (a parallel refresh won, or the backend is unreachable);
       re-read /api/auth/oss shortly, do not sign out.
*/
import { cookies } from 'next/headers';
import { NextRequest, NextResponse } from 'next/server';

import { OSS_REFRESH_COOKIE } from '@/lib/auth/cookies';
import { clearSessionCookies, refreshSession, writeSessionTokens } from '@/lib/auth/sessionRefresh';

export const dynamic = 'force-dynamic';

export async function POST(request: NextRequest) {
  const refreshToken = request.cookies.get(OSS_REFRESH_COOKIE)?.value;
  if (!refreshToken) {
    return NextResponse.json({ error: 'No session to refresh' }, { status: 401 });
  }

  const result = await refreshSession(refreshToken, request.headers.get('user-agent'));
  const cookieStore = await cookies();
  if (result.ok) {
    writeSessionTokens(cookieStore, request, result.token, result.refreshToken);
    return NextResponse.json({ token: result.token, expires_in: result.expiresIn });
  }
  if (result.definitive) {
    clearSessionCookies(cookieStore, request);
    return NextResponse.json({ error: result.code ?? 'session_ended' }, { status: 401 });
  }
  return NextResponse.json({ error: result.code ?? 'retry' }, { status: 409 });
}
