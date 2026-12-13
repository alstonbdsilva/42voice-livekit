// Partner "act as client" state, kept per browser tab (sessionStorage).
// The backend allowlist (api/services/auth/act_as.py) 403s the header on
// billing/plans/partner/superuser/auth/user-identity routes, so those never get it.

export const ACT_AS_HEADER = "X-Act-As-Org";
export const ACT_AS_WS_QUERY = "act_as_org";
export const ACT_AS_EVENT = "voice42:act-as-changed";
const KEY = "voice42.actAs";

export type ActAs = { orgId: number; name: string };

const NEVER_PREFIXES = ["/billing", "/plans", "/partner", "/superuser", "/auth", "/service-keys", "/email"];
const USER_OK_PREFIX = "/user/configurations/";

export function getActAs(): ActAs | null {
    if (typeof window === "undefined") return null;
    try {
        const raw = window.sessionStorage.getItem(KEY);
        const v = raw ? (JSON.parse(raw) as ActAs) : null;
        return v && typeof v.orgId === "number" ? v : null;
    } catch {
        return null;
    }
}

const emit = () => window.dispatchEvent(new CustomEvent(ACT_AS_EVENT));

export function startActAs(target: ActAs) {
    window.sessionStorage.setItem(KEY, JSON.stringify(target));
    emit();
}

export function exitActAs() {
    if (!getActAs()) return;
    window.sessionStorage.removeItem(KEY);
    emit();
}

/** Route path without the `/api/v1` prefix. */
function routePath(url: string): string {
    let p = url;
    try {
        p = new URL(url, "http://x").pathname;
    } catch {
        // keep as is
    }
    const i = p.indexOf("/api/v1");
    return i >= 0 ? p.slice(i + "/api/v1".length) : p;
}

/** True when a request to this URL should carry the act-as header. */
export function shouldSendActAs(url: string): boolean {
    const p = routePath(url);
    if (NEVER_PREFIXES.some((x) => p === x || p.startsWith(x + "/"))) return false;
    if (p === "/user" || p.startsWith("/user/")) return p.startsWith(USER_OK_PREFIX);
    return true;
}

/** Header to add for `url`, or `{}`. */
export function actAsHeaders(url: string): Record<string, string> {
    const a = getActAs();
    return a && shouldSendActAs(url) ? { [ACT_AS_HEADER]: String(a.orgId) } : {};
}

/** Query string suffix (`&act_as_org=..`) for WebSocket signaling URLs. */
export function actAsWsParam(): string {
    const a = getActAs();
    return a ? `&${ACT_AS_WS_QUERY}=${a.orgId}` : "";
}

/** True for the refusals that mean the acting session is no longer valid. */
export function isActAsFailure(status: number, code?: string): boolean {
    return (status === 403 && code === "act_as_not_allowed") || (status === 404 && code === "organization_not_found");
}
