/*
  Provides authentication token to LocalProviderWrapper once loaded
  in the browser. Refreshes the access token first when it is about to
  expire and a refresh cookie exists (Phase 2).
  Returns 401 if no token cookie exists (user needs to log in).
*/
import { cookies } from 'next/headers';
import { NextRequest, NextResponse } from 'next/server';

import { getAuthProvider } from '@/lib/auth/config';
import { OSS_REFRESH_COOKIE, OSS_TOKEN_COOKIE, OSS_USER_COOKIE } from '@/lib/auth/cookies';
import {
  clearSessionCookies,
  refreshSession,
  tokenNeedsRefresh,
  writeSessionTokens,
} from '@/lib/auth/sessionRefresh';

export async function GET(request: NextRequest) {
  const authProvider = await getAuthProvider();

  // Only handle OSS mode
  if (authProvider !== 'local') {
    return NextResponse.json({ error: 'Not in OSS mode' }, { status: 400 });
  }

  const cookieStore = await cookies();
  let token = cookieStore.get(OSS_TOKEN_COOKIE)?.value;
  const user = cookieStore.get(OSS_USER_COOKIE)?.value;
  const refreshToken = cookieStore.get(OSS_REFRESH_COOKIE)?.value;

  if (refreshToken && (!token || tokenNeedsRefresh(token))) {
    const result = await refreshSession(refreshToken, request.headers.get('user-agent'));
    if (result.ok) {
      token = result.token;
      writeSessionTokens(cookieStore, request, result.token, result.refreshToken);
    } else if (result.definitive) {
      clearSessionCookies(cookieStore, request);
      return NextResponse.json({ error: 'Not authenticated' }, { status: 401 });
    }
  }

  // If no token exists, return 401 (user needs to sign up or log in)
  if (!token) {
    return NextResponse.json({ error: 'Not authenticated' }, { status: 401 });
  }

  // Return the auth info as JSON
  return NextResponse.json({
    token,
    user: user ? JSON.parse(user) : { id: token, name: 'Local User', provider: 'local' },
  });
}
