import { cookies } from 'next/headers';
import { NextRequest, NextResponse } from 'next/server';

import {
  OSS_REFRESH_COOKIE,
  OSS_TOKEN_COOKIE,
  OSS_USER_COOKIE,
  SESSION_MAX_AGE,
  sessionCookieOptions,
} from '@/lib/auth/cookies';

export async function POST(request: NextRequest) {
  const { token, user, refresh_token: refreshToken } = await request.json();

  if (!token) {
    return NextResponse.json({ error: 'Missing token' }, { status: 400 });
  }

  const cookieStore = await cookies();
  const options = sessionCookieOptions(request, SESSION_MAX_AGE);

  cookieStore.set(OSS_TOKEN_COOKIE, token, options);
  cookieStore.set(OSS_USER_COOKIE, JSON.stringify(user), options);
  // Always overwrite: a refresh token left over from another account must
  // never be used to refresh this one.
  if (refreshToken) {
    cookieStore.set(OSS_REFRESH_COOKIE, refreshToken, options);
  } else {
    cookieStore.set(OSS_REFRESH_COOKIE, '', sessionCookieOptions(request, 0));
  }

  return NextResponse.json({ success: true });
}
