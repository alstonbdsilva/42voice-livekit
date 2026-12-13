// @vitest-environment node
import { NextRequest } from 'next/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const cookieStore = { set: vi.fn() };

vi.mock('next/headers', () => ({
  cookies: vi.fn(async () => cookieStore),
}));

import { OSS_REFRESH_COOKIE, OSS_TOKEN_COOKIE } from '@/lib/auth/cookies';

import { POST } from './route';

function req(refresh?: string) {
  const headers = new Headers();
  if (refresh) headers.set('cookie', `${OSS_REFRESH_COOKIE}=${refresh}`);
  return new NextRequest('https://app.voice42.com/api/auth/refresh', { method: 'POST', headers });
}

function backend(status: number, body: unknown) {
  const fetchMock = vi.fn(async () => new Response(JSON.stringify(body), { status }));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('POST /api/auth/refresh', () => {
  beforeEach(() => cookieStore.set.mockClear());
  afterEach(() => vi.unstubAllGlobals());

  it('is 401 without a refresh cookie and does not call the backend', async () => {
    const fetchMock = backend(200, {});
    expect((await POST(req())).status).toBe(401);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('stores the rotated pair', async () => {
    backend(200, { token: 'a2', refresh_token: 'r2', expires_in: 900 });
    const res = await POST(req('r1-ok'));
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ token: 'a2', expires_in: 900 });
    const written = Object.fromEntries(cookieStore.set.mock.calls.map((c) => [c[0], c[1]]));
    expect(written[OSS_TOKEN_COOKIE]).toBe('a2');
    expect(written[OSS_REFRESH_COOKIE]).toBe('r2');
  });

  it('refreshes once for parallel callers with the same token (no avalanche)', async () => {
    const fetchMock = backend(200, { token: 'a3', refresh_token: 'r3', expires_in: 900 });
    const results = await Promise.all([POST(req('r1-par')), POST(req('r1-par')), POST(req('r1-par'))]);
    expect(results.map((r) => r.status)).toEqual([200, 200, 200]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('clears cookies when the session is over (revoked / reused)', async () => {
    backend(401, { detail: { code: 'refresh_reused' } });
    const res = await POST(req('r1-dead'));
    expect(res.status).toBe(401);
    expect(cookieStore.set.mock.calls.every((c) => c[1] === '' && c[2].maxAge === 0)).toBe(true);
  });

  it('does not sign out when another refresh won the race', async () => {
    backend(401, { detail: { code: 'refresh_superseded' } });
    const res = await POST(req('r1-race'));
    expect(res.status).toBe(409);
    expect(cookieStore.set).not.toHaveBeenCalled();
  });
});
