/**
 * "Where did the admin come from" for the agent editor.
 *
 * A super admin opens an agent from All Agents, a partner page or a client page.
 * The editor's back arrow should return there, not to their own agent list.
 * The place is carried in a `returnTo` query parameter, and only paths inside the
 * admin area are accepted, so a crafted link can never send someone elsewhere.
 */

export const RETURN_TO_PARAM = "returnTo";

/** The path if it is a safe in-app admin path, otherwise null. */
export function safeReturnTo(value: string | null | undefined): string | null {
    if (!value) return null;
    if (!value.startsWith("/superadmin/")) return null;
    // No protocol-relative or absolute URLs, backslash tricks or path climbing.
    if (value.includes("//") || value.includes("\\") || value.includes("..")) {
        return null;
    }
    return value;
}

/** `path` with `?returnTo=...` added (unchanged when the return path is not safe). */
export function withReturnTo(path: string, returnTo: string | null | undefined): string {
    const safe = safeReturnTo(returnTo);
    if (!safe) return path;
    const separator = path.includes("?") ? "&" : "?";
    return `${path}${separator}${RETURN_TO_PARAM}=${encodeURIComponent(safe)}`;
}
