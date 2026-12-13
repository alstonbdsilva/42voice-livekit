'use client';

import React, { useEffect, useMemo, useRef, useState } from 'react';

import { getCurrentUserApiV1AuthMeGet } from '@/client/sdk.gen';
import logger from '@/lib/logger';

import { tokenNeedsRefresh } from '../sessionRefresh';
import type { AuthUser, LocalUser } from '../types';
import { AuthContext } from './AuthProvider';

export function LocalProviderWrapper({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<LocalUser | null>(null);
  const [loading, setLoading] = useState(true);
  const tokenRef = useRef<string | null>(null);

  useEffect(() => {
    if (typeof window === 'undefined') return;

    const initializeAuth = async () => {
      try {
        const response = await fetch('/api/auth/oss');
        if (response.ok) {
          const data = await response.json();
          tokenRef.current = data.token;
          setUser(data.user);
          logger.info('OSS auth initialized', { user: data.user });

          // If an admin disabled this account (or its partner) after sign-in,
          // end the session instead of leaving a half-working screen.
          try {
            const me = await getCurrentUserApiV1AuthMeGet({
              headers: { Authorization: `Bearer ${data.token}` },
            });
            const detail = (me.error as { detail?: unknown } | undefined)?.detail;
            if (
              me.response?.status === 403 &&
              typeof detail === 'string' &&
              detail.toLowerCase().includes('disabled')
            ) {
              await fetch('/api/auth/logout', { method: 'POST' });
              window.location.href = '/auth/login?reason=disabled';
              return;
            }
          } catch (error) {
            logger.warn('Could not verify account status', error);
          }
        } else if (response.status === 401) {
          // No token - redirect to login (but not if already on auth pages)
          if (!window.location.pathname.startsWith('/auth/')) {
            window.location.href = '/auth/login';
            return;
          }
        } else {
          logger.error('Failed to initialize OSS auth');
        }
      } catch (error) {
        logger.error('Error initializing OSS auth', error);
      } finally {
        setLoading(false);
      }
    };

    initializeAuth();
  }, []);

  // One refresh at a time for the whole tab, however many requests ask.
  const refreshPromise = useRef<Promise<string | null> | null>(null);

  const refreshAccessToken = React.useCallback((): Promise<string | null> => {
    if (!refreshPromise.current) {
      refreshPromise.current = (async () => {
        for (let attempt = 0; attempt < 2; attempt++) {
          const res = await fetch('/api/auth/refresh', { method: 'POST' });
          if (res.ok) {
            const data = await res.json();
            tokenRef.current = data.token;
            return data.token as string;
          }
          if (res.status === 401) {
            // Session revoked, expired or replayed: sign in again.
            setUser(null);
            tokenRef.current = null;
            window.location.href = '/auth/login';
            return null;
          }
          // 409: another tab/request rotated the token first (its cookies are
          // ours now) or the backend is briefly unreachable.
          await new Promise((resolve) => setTimeout(resolve, 400));
          const oss = await fetch('/api/auth/oss');
          if (oss.ok) {
            const data = await oss.json();
            if (data.token && !tokenNeedsRefresh(data.token)) {
              tokenRef.current = data.token;
              return data.token as string;
            }
          }
        }
        return tokenRef.current;
      })()
        .catch((error) => {
          logger.warn('Token refresh failed', error);
          return tokenRef.current;
        })
        .finally(() => {
          refreshPromise.current = null;
        });
    }
    return refreshPromise.current;
  }, []);

  const getAccessToken = React.useCallback(async () => {
    if (typeof window === 'undefined') {
      return 'ssr-placeholder-token';
    }
    if (!tokenRef.current) {
      logger.warn('No OSS token available after initialization');
      return '';
    }
    // Refresh shortly before the 15-minute access token expires.
    if (tokenNeedsRefresh(tokenRef.current)) {
      return (await refreshAccessToken()) ?? '';
    }
    return tokenRef.current;
  }, [refreshAccessToken]);

  const redirectToLogin = React.useCallback(() => {
    window.location.href = '/auth/login';
  }, []);

  const logout = React.useCallback(async () => {
    try {
      await fetch('/api/auth/logout', { method: 'POST' });
    } catch (error) {
      logger.error('Error during logout', error);
    }
    setUser(null);
    tokenRef.current = null;
    window.location.href = '/auth/login';
  }, []);

  const contextValue = useMemo(() => ({
    user: user as AuthUser,
    isAuthenticated: !!user,
    loading,
    getAccessToken,
    refreshAccessToken,
    redirectToLogin,
    logout,
    provider: 'local' as const,
  }), [user, loading, getAccessToken, refreshAccessToken, redirectToLogin, logout]);

  return (
    <AuthContext.Provider value={contextValue}>
      {children}
    </AuthContext.Provider>
  );
}
