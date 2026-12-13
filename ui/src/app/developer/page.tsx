"use client";

import { ChevronDown, ChevronRight, Loader2, RefreshCw, Search } from "lucide-react";
import { Fragment, useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import {
    getMaintenanceApiV1DeveloperMaintenanceGet,
    listDeveloperAuditLogsApiV1DeveloperAuditLogsGet,
    listDeveloperLogsApiV1DeveloperLogsGet,
    listDeveloperUsersApiV1DeveloperUsersGet,
    putMaintenanceApiV1DeveloperMaintenancePut,
    setDeveloperDeveloperApiV1DeveloperUsersUserIdDeveloperPost,
    setDeveloperSuperuserApiV1DeveloperUsersUserIdSuperuserPost,
    setDeveloperUserStatusApiV1DeveloperUsersUserIdStatusPut,
} from "@/client/sdk.gen";
import type { DeveloperAuditLogItem, DeveloperLogItem, DeveloperUser, MaintenanceState } from "@/client/types.gen";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { detailFromError } from "@/lib/apiError";
import { useAuth } from "@/lib/auth";

const BTN =
    "h-8 rounded-sm text-xs font-medium border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-100 dark:hover:bg-zinc-800 flex items-center gap-1.5";
const PILL = "inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium";

/** 409s carry `detail: { code, message }`; everything else is a plain string detail. */
function errorMessage(error: unknown, fallback: string): string {
    const detail = (error as { detail?: unknown } | null)?.detail;
    if (detail && typeof detail === "object" && !Array.isArray(detail)) {
        const message = (detail as { message?: unknown }).message;
        if (typeof message === "string") return message;
    }
    return detailFromError(error, fallback);
}

const fmt = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleString() : "-");

export default function DeveloperConsolePage() {
    const { user, loading: authLoading } = useAuth();
    const isDeveloper = Boolean((user as { is_developer?: boolean } | null)?.is_developer);

    if (authLoading) {
        return (
            <div className="container mx-auto flex justify-center p-12">
                <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
            </div>
        );
    }
    if (!user || !isDeveloper) {
        return <div className="container mx-auto p-6 text-muted-foreground">Only developers can open the developer console.</div>;
    }

    return (
        <div className="container mx-auto space-y-6 px-4 py-8">
            <div>
                <h1 className="text-3xl font-bold">Developer console</h1>
                <p className="text-muted-foreground">Platform admins, maintenance mode, the audit log and recent application errors.</p>
            </div>
            <Tabs defaultValue="admins">
                <TabsList>
                    <TabsTrigger value="admins">Admins</TabsTrigger>
                    <TabsTrigger value="maintenance">Maintenance</TabsTrigger>
                    <TabsTrigger value="audit">Audit log</TabsTrigger>
                    <TabsTrigger value="logs">Logs</TabsTrigger>
                </TabsList>
                <TabsContent value="admins" className="pt-4"><AdminsTab /></TabsContent>
                <TabsContent value="maintenance" className="pt-4"><MaintenanceTab /></TabsContent>
                <TabsContent value="audit" className="pt-4"><AuditTab /></TabsContent>
                <TabsContent value="logs" className="pt-4"><LogsTab /></TabsContent>
            </Tabs>
        </div>
    );
}

// ---------------------------------------------------------------- Admins

type UserAction = "grant_super" | "revoke_super" | "disable" | "enable" | "grant_dev" | "revoke_dev";

const ACTION_COPY: Record<UserAction, { title: string; verb: string }> = {
    grant_super: { title: "Grant super-admin", verb: "Grant super-admin" },
    revoke_super: { title: "Revoke super-admin", verb: "Revoke super-admin" },
    disable: { title: "Disable super-admin", verb: "Disable" },
    enable: { title: "Re-enable super-admin", verb: "Enable" },
    grant_dev: { title: "Grant developer", verb: "Grant developer" },
    revoke_dev: { title: "Revoke developer", verb: "Revoke developer" },
};

function AdminsTab() {
    const { getAccessToken } = useAuth();
    const [users, setUsers] = useState<DeveloperUser[]>([]);
    const [loading, setLoading] = useState(true);
    const [query, setQuery] = useState("");
    const [searched, setSearched] = useState("");
    const [pending, setPending] = useState<{ user: DeveloperUser; action: UserAction } | null>(null);
    const [reason, setReason] = useState("");
    const [submitting, setSubmitting] = useState(false);

    const load = useCallback(async (q: string) => {
        setLoading(true);
        try {
            const token = await getAccessToken();
            const res = await listDeveloperUsersApiV1DeveloperUsersGet({
                headers: { Authorization: `Bearer ${token}` },
                query: q ? { q } : undefined,
            });
            if (res.error) {
                toast.error(errorMessage(res.error, "Failed to load users"));
                return;
            }
            setUsers(res.data ?? []);
            setSearched(q);
        } catch (err) {
            toast.error(errorMessage(err, "Failed to load users"));
        } finally {
            setLoading(false);
        }
    }, [getAccessToken]);

    useEffect(() => {
        void load("");
    }, [load]);

    const confirm = async () => {
        if (!pending) return;
        const trimmed = reason.trim();
        if (!trimmed) return;
        setSubmitting(true);
        try {
            const token = await getAccessToken();
            const headers = { Authorization: `Bearer ${token}` };
            const path = { user_id: pending.user.id };
            const { action } = pending;
            const res =
                action === "grant_super" || action === "revoke_super"
                    ? await setDeveloperSuperuserApiV1DeveloperUsersUserIdSuperuserPost({ headers, path, body: { grant: action === "grant_super", reason: trimmed } })
                    : action === "grant_dev" || action === "revoke_dev"
                        ? await setDeveloperDeveloperApiV1DeveloperUsersUserIdDeveloperPost({ headers, path, body: { grant: action === "grant_dev", reason: trimmed } })
                        : await setDeveloperUserStatusApiV1DeveloperUsersUserIdStatusPut({ headers, path, body: { is_active: action === "enable", reason: trimmed } });
            if (res.error) {
                toast.error(errorMessage(res.error, "Action failed"));
                return;
            }
            toast.success(`${ACTION_COPY[action].verb}: done`);
            setPending(null);
            setReason("");
            await load(searched);
        } catch (err) {
            toast.error(errorMessage(err, "Action failed"));
        } finally {
            setSubmitting(false);
        }
    };

    const open = (user: DeveloperUser, action: UserAction) => {
        setReason("");
        setPending({ user, action });
    };

    return (
        <div className="space-y-4">
            <form
                className="flex max-w-md gap-2"
                onSubmit={(e) => {
                    e.preventDefault();
                    void load(query.trim());
                }}
            >
                <Input placeholder="Search any user by email or name" value={query} onChange={(e) => setQuery(e.target.value)} />
                <Button type="submit" variant="outline" className={BTN}><Search className="h-4 w-4" /> Search</Button>
                {searched && (
                    <Button type="button" variant="ghost" className={BTN} onClick={() => { setQuery(""); void load(""); }}>Clear</Button>
                )}
            </form>
            <p className="text-sm text-muted-foreground">
                {searched ? `Search results for "${searched}" (max 25).` : "Super-admins and developers."}
            </p>
            <div className="rounded-md border">
                <Table>
                    <TableHeader>
                        <TableRow>
                            <TableHead>Email</TableHead>
                            <TableHead>Name</TableHead>
                            <TableHead>Status</TableHead>
                            <TableHead className="text-right">Actions</TableHead>
                        </TableRow>
                    </TableHeader>
                    <TableBody>
                        {loading ? (
                            <TableRow><TableCell colSpan={4} className="text-center"><Loader2 className="mx-auto h-4 w-4 animate-spin" /></TableCell></TableRow>
                        ) : users.length === 0 ? (
                            <TableRow><TableCell colSpan={4} className="text-center text-muted-foreground">No users found.</TableCell></TableRow>
                        ) : users.map((u) => (
                            <TableRow key={u.id}>
                                <TableCell>{u.email ?? "-"}</TableCell>
                                <TableCell>{u.name ?? "-"}</TableCell>
                                <TableCell className="space-x-1">
                                    {u.is_superuser && <span className={`${PILL} bg-blue-100 text-blue-800 dark:bg-blue-900/40 dark:text-blue-300`}>Super admin</span>}
                                    {u.is_developer && <span className={`${PILL} bg-purple-100 text-purple-800 dark:bg-purple-900/40 dark:text-purple-300`}>Developer</span>}
                                    {!u.is_active && <span className={`${PILL} bg-zinc-200 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300`}>Disabled</span>}
                                    {!u.is_superuser && !u.is_developer && u.is_active && <span className="text-xs text-muted-foreground">{u.role}</span>}
                                </TableCell>
                                <TableCell className="space-x-2 text-right">
                                    {!u.is_superuser && <Button variant="outline" className={BTN} onClick={() => open(u, "grant_super")}>Grant super-admin</Button>}
                                    {u.is_superuser && !u.is_developer && (
                                        <>
                                            <Button variant="outline" className={BTN} onClick={() => open(u, "revoke_super")}>Revoke super-admin</Button>
                                            <Button variant="outline" className={BTN} onClick={() => open(u, u.is_active ? "disable" : "enable")}>{u.is_active ? "Disable" : "Enable"}</Button>
                                        </>
                                    )}
                                    {u.is_superuser && (
                                        <Button variant="outline" className={BTN} onClick={() => open(u, u.is_developer ? "revoke_dev" : "grant_dev")}>
                                            {u.is_developer ? "Revoke developer" : "Grant developer"}
                                        </Button>
                                    )}
                                </TableCell>
                            </TableRow>
                        ))}
                    </TableBody>
                </Table>
            </div>

            <Dialog open={!!pending} onOpenChange={(o) => { if (!o && !submitting) setPending(null); }}>
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle>{pending ? ACTION_COPY[pending.action].title : ""}</DialogTitle>
                        <DialogDescription>{pending?.user.email ?? pending?.user.name}. This is recorded in the audit log.</DialogDescription>
                    </DialogHeader>
                    <div className="space-y-2">
                        <Label htmlFor="dev-reason">Reason</Label>
                        <Textarea id="dev-reason" value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} placeholder="Why are you doing this? (required)" />
                    </div>
                    <DialogFooter>
                        <Button variant="outline" onClick={() => setPending(null)} disabled={submitting}>Cancel</Button>
                        <Button onClick={() => void confirm()} disabled={submitting || !reason.trim()}>
                            {submitting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                            {pending ? ACTION_COPY[pending.action].verb : "Confirm"}
                        </Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>
        </div>
    );
}

// ----------------------------------------------------------- Maintenance

function MaintenanceTab() {
    const { getAccessToken } = useAuth();
    const [state, setState] = useState<MaintenanceState | null>(null);
    const [enabled, setEnabled] = useState(false);
    const [message, setMessage] = useState("");
    const [features, setFeatures] = useState<Record<string, { disabled: boolean; message: string }>>({});
    const [reason, setReason] = useState("");
    const [loading, setLoading] = useState(true);
    const [saving, setSaving] = useState(false);

    const apply = (s: MaintenanceState) => {
        setState(s);
        setEnabled(s.enabled);
        setMessage(s.message ?? "");
        setFeatures(Object.fromEntries(s.features.map((f) => [f.key, { disabled: f.disabled, message: f.message ?? "" }])));
    };

    const load = useCallback(async () => {
        setLoading(true);
        try {
            const token = await getAccessToken();
            const res = await getMaintenanceApiV1DeveloperMaintenanceGet({ headers: { Authorization: `Bearer ${token}` } });
            if (res.error) {
                toast.error(errorMessage(res.error, "Failed to load maintenance state"));
                return;
            }
            if (res.data) apply(res.data);
        } catch (err) {
            toast.error(errorMessage(err, "Failed to load maintenance state"));
        } finally {
            setLoading(false);
        }
    }, [getAccessToken]);

    useEffect(() => {
        void load();
    }, [load]);

    const save = async () => {
        setSaving(true);
        try {
            const token = await getAccessToken();
            const res = await putMaintenanceApiV1DeveloperMaintenancePut({
                headers: { Authorization: `Bearer ${token}` },
                body: {
                    enabled,
                    message: message.trim() || null,
                    features: Object.fromEntries(
                        Object.entries(features).map(([k, v]) => [k, { disabled: v.disabled, message: v.message.trim() || null }]),
                    ),
                    reason: reason.trim() || null,
                },
            });
            if (res.error) {
                toast.error(errorMessage(res.error, "Failed to save"));
                return;
            }
            if (res.data) apply(res.data);
            setReason("");
            toast.success("Maintenance settings saved");
        } catch (err) {
            toast.error(errorMessage(err, "Failed to save"));
        } finally {
            setSaving(false);
        }
    };

    if (loading || !state) {
        return <div className="flex justify-center p-8"><Loader2 className="h-5 w-5 animate-spin text-muted-foreground" /></div>;
    }

    return (
        <div className="max-w-3xl space-y-6">
            <div className="space-y-3 rounded-md border p-4">
                <div className="flex items-center justify-between gap-4">
                    <div>
                        <p className="font-medium">Whole-platform maintenance</p>
                        <p className="text-sm text-muted-foreground">
                            When on, everyone except developers sees a maintenance screen and API calls are refused. Developers keep full access while it is on.
                        </p>
                    </div>
                    <Switch checked={enabled} onCheckedChange={setEnabled} aria-label="Maintenance mode" />
                </div>
                <Textarea value={message} onChange={(e) => setMessage(e.target.value)} placeholder="Message shown to users (optional)" />
            </div>

            <div className="space-y-3 rounded-md border p-4">
                <div>
                    <p className="font-medium">Individual features</p>
                    <p className="text-sm text-muted-foreground">Switch on to disable a single feature for everyone except developers.</p>
                </div>
                {state.features.map((f) => {
                    const cur = features[f.key] ?? { disabled: false, message: "" };
                    return (
                        <div key={f.key} className="space-y-2 border-t pt-3 first:border-t-0 first:pt-0">
                            <div className="flex items-center justify-between gap-4">
                                <div>
                                    <p className="text-sm font-medium">{f.label}</p>
                                    <p className="text-xs text-muted-foreground">{f.description}</p>
                                </div>
                                <Switch
                                    checked={cur.disabled}
                                    onCheckedChange={(v) => setFeatures((p) => ({ ...p, [f.key]: { ...cur, disabled: v } }))}
                                    aria-label={`Disable ${f.label}`}
                                />
                            </div>
                            {cur.disabled && (
                                <Input
                                    value={cur.message}
                                    onChange={(e) => setFeatures((p) => ({ ...p, [f.key]: { ...cur, message: e.target.value } }))}
                                    placeholder="Message for this feature (optional)"
                                />
                            )}
                        </div>
                    );
                })}
            </div>

            <div className="space-y-2">
                <Label htmlFor="maint-reason">Reason (optional, recorded in the audit log)</Label>
                <Input id="maint-reason" value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} />
            </div>
            <div className="flex items-center gap-4">
                <Button onClick={() => void save()} disabled={saving}>
                    {saving && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                    Save
                </Button>
                {state.updated_at && (
                    <span className="text-xs text-muted-foreground">
                        Last updated {fmt(state.updated_at)}{state.updated_by_user_id != null ? ` by user #${state.updated_by_user_id}` : ""}
                    </span>
                )}
            </div>
        </div>
    );
}

// ------------------------------------------------------------- Audit log

const PAGE_SIZE = 50;

function AuditTab() {
    const { getAccessToken } = useAuth();
    const [items, setItems] = useState<DeveloperAuditLogItem[]>([]);
    const [total, setTotal] = useState(0);
    const [offset, setOffset] = useState(0);
    const [loading, setLoading] = useState(true);
    const [expanded, setExpanded] = useState<number | null>(null);

    const load = useCallback(async (off: number) => {
        setLoading(true);
        try {
            const token = await getAccessToken();
            const res = await listDeveloperAuditLogsApiV1DeveloperAuditLogsGet({
                headers: { Authorization: `Bearer ${token}` },
                query: { limit: PAGE_SIZE, offset: off },
            });
            if (res.error) {
                toast.error(errorMessage(res.error, "Failed to load audit log"));
                return;
            }
            setItems(res.data?.items ?? []);
            setTotal(res.data?.total ?? 0);
            setOffset(off);
            setExpanded(null);
        } catch (err) {
            toast.error(errorMessage(err, "Failed to load audit log"));
        } finally {
            setLoading(false);
        }
    }, [getAccessToken]);

    useEffect(() => {
        void load(0);
    }, [load]);

    return (
        <div className="space-y-4">
            <div className="rounded-md border">
                <Table>
                    <TableHeader>
                        <TableRow>
                            <TableHead className="w-8" />
                            <TableHead>When</TableHead>
                            <TableHead>Actor</TableHead>
                            <TableHead>Action</TableHead>
                            <TableHead>Target</TableHead>
                            <TableHead>Reason</TableHead>
                        </TableRow>
                    </TableHeader>
                    <TableBody>
                        {loading ? (
                            <TableRow><TableCell colSpan={6} className="text-center"><Loader2 className="mx-auto h-4 w-4 animate-spin" /></TableCell></TableRow>
                        ) : items.length === 0 ? (
                            <TableRow><TableCell colSpan={6} className="text-center text-muted-foreground">No audit entries.</TableCell></TableRow>
                        ) : items.map((it) => (
                            <Fragment key={it.id}>
                                <TableRow className="cursor-pointer" onClick={() => setExpanded(expanded === it.id ? null : it.id)}>
                                    <TableCell>{expanded === it.id ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}</TableCell>
                                    <TableCell className="whitespace-nowrap">{fmt(it.occurred_at)}</TableCell>
                                    <TableCell>{it.actor_email ?? `#${it.actor_user_id}`}{it.actor_role ? ` (${it.actor_role})` : ""}</TableCell>
                                    <TableCell className="font-mono text-xs">{it.action}</TableCell>
                                    <TableCell>{it.target_email ?? `${it.target_type} #${it.target_id}`}</TableCell>
                                    <TableCell className="max-w-xs truncate">{it.reason ?? "-"}</TableCell>
                                </TableRow>
                                {expanded === it.id && (
                                    <TableRow>
                                        <TableCell />
                                        <TableCell colSpan={5}>
                                            <div className="grid gap-3 md:grid-cols-2">
                                                <div>
                                                    <p className="mb-1 text-xs font-medium text-muted-foreground">Before</p>
                                                    <pre className="max-h-64 overflow-auto rounded bg-muted p-2 text-xs">{JSON.stringify(it.before, null, 2)}</pre>
                                                </div>
                                                <div>
                                                    <p className="mb-1 text-xs font-medium text-muted-foreground">After</p>
                                                    <pre className="max-h-64 overflow-auto rounded bg-muted p-2 text-xs">{JSON.stringify(it.after, null, 2)}</pre>
                                                </div>
                                            </div>
                                            {it.ip && <p className="mt-2 text-xs text-muted-foreground">IP {it.ip}</p>}
                                        </TableCell>
                                    </TableRow>
                                )}
                            </Fragment>
                        ))}
                    </TableBody>
                </Table>
            </div>
            <div className="flex items-center justify-between text-sm text-muted-foreground">
                <span>{total === 0 ? "0" : `${offset + 1}-${Math.min(offset + PAGE_SIZE, total)}`} of {total}</span>
                <div className="space-x-2">
                    <Button variant="outline" className={BTN} disabled={loading || offset === 0} onClick={() => void load(Math.max(0, offset - PAGE_SIZE))}>Newer</Button>
                    <Button variant="outline" className={BTN} disabled={loading || offset + PAGE_SIZE >= total} onClick={() => void load(offset + PAGE_SIZE)}>Older</Button>
                </div>
            </div>
        </div>
    );
}

// ------------------------------------------------------------------ Logs

function LogsTab() {
    const { getAccessToken } = useAuth();
    const [level, setLevel] = useState("WARNING");
    const [items, setItems] = useState<DeveloperLogItem[]>([]);
    const [loading, setLoading] = useState(true);

    const load = useCallback(async (lvl: string) => {
        setLoading(true);
        try {
            const token = await getAccessToken();
            const res = await listDeveloperLogsApiV1DeveloperLogsGet({
                headers: { Authorization: `Bearer ${token}` },
                query: { level: lvl, limit: 200 },
            });
            if (res.error) {
                toast.error(errorMessage(res.error, "Failed to load logs"));
                return;
            }
            setItems(res.data?.items ?? []);
        } catch (err) {
            toast.error(errorMessage(err, "Failed to load logs"));
        } finally {
            setLoading(false);
        }
    }, [getAccessToken]);

    useEffect(() => {
        void load(level);
    }, [load, level]);

    return (
        <div className="space-y-4">
            <div className="flex items-center gap-2">
                <Select value={level} onValueChange={setLevel}>
                    <SelectTrigger className="w-56"><SelectValue /></SelectTrigger>
                    <SelectContent>
                        <SelectItem value="WARNING">Warnings and errors</SelectItem>
                        <SelectItem value="ERROR">Errors only</SelectItem>
                    </SelectContent>
                </Select>
                <Button variant="outline" className={BTN} onClick={() => void load(level)} disabled={loading}>
                    <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} /> Refresh
                </Button>
            </div>
            <div className="max-h-[600px] overflow-auto rounded-md border bg-muted/30 p-3 font-mono text-xs">
                {items.length === 0 ? (
                    <p className="text-muted-foreground">{loading ? "Loading..." : "No recent log lines."}</p>
                ) : items.map((it, i) => (
                    <div key={i} className="border-b border-border/40 py-1.5 last:border-b-0">
                        <span className="text-muted-foreground">{fmt(it.ts)}</span>{" "}
                        <span className={it.level === "ERROR" || it.level === "CRITICAL" ? "font-semibold text-red-600 dark:text-red-400" : "font-semibold text-amber-600 dark:text-amber-400"}>{it.level}</span>{" "}
                        {it.source && <span className="text-muted-foreground">[{it.source}]</span>}{" "}
                        {it.run_id && <span className="text-muted-foreground">run {it.run_id}</span>}
                        <div className="whitespace-pre-wrap break-words">{it.message}</div>
                        {it.exception && <pre className="mt-1 overflow-auto whitespace-pre-wrap text-red-700 dark:text-red-300">{it.exception}</pre>}
                    </div>
                ))}
            </div>
        </div>
    );
}
