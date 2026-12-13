import { cookies } from 'next/headers';
import { NextRequest, NextResponse } from 'next/server';

import { getServerBackendUrl } from '@/lib/apiClient';
import { OSS_REFRESH_COOKIE } from '@/lib/auth/cookies';
import { clearSessionCookies } from '@/lib/auth/sessionRefresh';

export async function POST(request: NextRequest) {
  // End the backend session too, so the refresh token stops working.
  const refreshToken = request.cookies.get(OSS_REFRESH_COOKIE)?.value;
  if (refreshToken) {
    try {
      await fetch(`${getServerBackendUrl()}/api/v1/auth/logout`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: refreshToken }),
        cache: 'no-store',
      });
    } catch {
      // Best effort: the cookies are cleared either way.
    }
  }

  const cookieStore = await cookies();
  clearSessionCookies(cookieStore, request);

  return NextResponse.json({ success: true });
}
