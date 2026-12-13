import type { Client } from '@/client/client';
import type { CreateClientConfig } from '@/client/client.gen';
import { ACT_AS_HEADER, actAsHeaders, exitActAs, getActAs, isActAsFailure } from '@/lib/actAs';
import { reportPlanRefusal } from '@/lib/planRequired';

export function getServerBackendUrl() {
    return process.env.BACKEND_URL || 'http://api:8000';
}

/**
 * Resolve the base URL the browser should use to reach the backend API.
 *
 * Precedence:
 *   1. NEXT_PUBLIC_BACKEND_URL — explicit build-time operator config, always wins.
 *   2. backendApiEndpoint — the URL the backend reports it is running on via /health
 *      (surfaced through AppConfigContext). This is the address the browser actually
 *      reaches the backend at; for a backend on a private IP it is that private IP.
 *      Unknown at module init, so createClientConfig seeds without it and
 *      AppConfigProvider upgrades the client once /health resolves.
 *   3. window.location.origin — same-origin public deployment.
 *
 * This is the browser→API order. It is intentionally NOT tunnel-aware: the
 * Cloudflare tunnel URL is only for externally-hosted consumers (telephony
 * webhooks, MCP, external API triggers) that cannot reach a private IP — see
 * resolveWebhookBaseUrl.
 */
export function resolveBrowserBackendUrl(backendApiEndpoint?: string | null): string {
    return (
        process.env.NEXT_PUBLIC_BACKEND_URL ||
        backendApiEndpoint ||
        (typeof window !== 'undefined' ? window.location.origin : '')
    );
}

export function getBackendApiUrl(): string {
    return resolveBrowserBackendUrl();
}

export const createClientConfig: CreateClientConfig = (config) => {
    // Use different URLs for server-side vs client-side
    const isServer = typeof window === 'undefined';
    let baseUrl: string;

    if (isServer) {
        baseUrl = getServerBackendUrl();
    } else {
        // The backend-reported endpoint is not known yet at module init;
        // AppConfigProvider upgrades the client base URL once /health reports it
        // (when no explicit NEXT_PUBLIC_BACKEND_URL is configured).
        baseUrl = resolveBrowserBackendUrl();
    }

    return {
        ...config,
        baseUrl,
    };
};

let interceptorRegistered = false;

/**
 * Register a request interceptor that attaches a fresh access token
 * to every outgoing SDK request. Idempotent — safe for React strict mode.
 */
export function setupAuthInterceptor(
    apiClient: Client,
    getAccessToken: () => Promise<string>,
    refreshAccessToken?: () => Promise<string | null>,
) {
    if (interceptorRegistered) return;
    interceptorRegistered = true;

    // A 401 on a signed request means the access token expired early or the
    // session was revoked: refresh once (single-flight in the provider). The
    // refresh sends the user to login if the session is over. Only GET/HEAD
    // are replayed, since a consumed request body cannot be sent again.
    if (refreshAccessToken) {
        apiClient.interceptors.response?.use(async (response, request) => {
            const sent = request?.headers.get('Authorization');
            if (response.status !== 401 || !sent?.startsWith('Bearer ') || request.url.includes('/api/v1/auth/')) {
                return response;
            }
            const token = await refreshAccessToken();
            if (!token || `Bearer ${token}` === sent || !['GET', 'HEAD'].includes(request.method)) {
                return response;
            }
            const headers = new Headers(request.headers);
            headers.set('Authorization', `Bearer ${token}`);
            return fetch(new Request(request, { headers }));
        });
    }

    // A refusal for lack of a plan opens the plan popup, whichever screen asked.
    apiClient.interceptors.response?.use(async (response, request) => {
        await reportPlanRefusal(response);
        // An acting request the server no longer accepts ends the act-as session.
        if (!response.ok && request?.headers.has(ACT_AS_HEADER) && getActAs()) {
            try {
                const body = (await response.clone().json()) as { detail?: { code?: string } };
                if (isActAsFailure(response.status, body?.detail?.code)) {
                    exitActAs();
                    window.location.assign('/partner/clients');
                }
            } catch {
                // not a JSON error body
            }
        }
        return response;
    });

    apiClient.interceptors.request.use(async (request) => {
        for (const [k, v] of Object.entries(actAsHeaders(request.url))) request.headers.set(k, v);
        if (request.headers.get('Authorization')) {
            return request;
        }
        try {
            const token = await getAccessToken();
            request.headers.set('Authorization', `Bearer ${token}`);
        } catch {
            // If token retrieval fails, let the request proceed without auth
        }
        return request;
    });
}
