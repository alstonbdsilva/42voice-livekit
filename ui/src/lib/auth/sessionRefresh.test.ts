// @vitest-environment node
import { describe, expect, it } from 'vitest';

import { jwtExpiry, tokenNeedsRefresh } from './sessionRefresh';

function jwt(payload: object) {
  const b64 = (o: object) => Buffer.from(JSON.stringify(o)).toString('base64url');
  return `${b64({ alg: 'HS256' })}.${b64(payload)}.sig`;
}

describe('access token expiry helpers', () => {
  const now = 1_800_000_000_000;

  it('reads exp without verifying', () => {
    expect(jwtExpiry(jwt({ exp: 123 }))).toBe(123);
    expect(jwtExpiry('garbage')).toBeNull();
    expect(jwtExpiry(undefined)).toBeNull();
  });

  it('refreshes inside the last minute and after expiry, not before', () => {
    const at = (secondsLeft: number) => jwt({ exp: now / 1000 + secondsLeft });
    expect(tokenNeedsRefresh(at(600), 60, now)).toBe(false);
    expect(tokenNeedsRefresh(at(30), 60, now)).toBe(true);
    expect(tokenNeedsRefresh(at(-5), 60, now)).toBe(true);
    expect(tokenNeedsRefresh('not-a-jwt', 60, now)).toBe(false);
  });
});
