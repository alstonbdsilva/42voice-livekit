"use client";

import { ArrowLeft, KeyRound, Loader2, Pencil, RefreshCw, UserCog } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { use, useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import { getUserHistoryApiV1SuperuserUsersUserIdHistoryGet } from "@/client/sdk.gen";
import type { UserHistoryResponse } from "@/client/types.gen";
import { ActiveBadge } from "@/components/admin/AccountStatus";
import { ChangePasswordDialog } from "@/components/admin/ChangePasswordDialog";
import { PartnerChangeDialog } from "@/components/admin/PartnerChangeDialog";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { detailFromError } from "@/lib/apiError";
import { useAuth } from "@/lib/auth";
import { withReturnTo } from "@/lib/returnTo";

const BTN =
    "h-8 rounded-sm text-xs font-medium border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-100 dark:hover:bg-zinc-800 flex items-center gap-1.5";

const fmt = (d?: string | null) => (d ? new Date(d).toLocaleString() : "—");

export default function UserDetailPage({ params }: { params: Promise<{ id: string }> }) {
    const { id } = use(params);
    const userId = parseInt(id, 10);
    const router = useRouter();
    const { user, getAccessToken, loading: authLoading } = useAuth();

    const [data, setData] = useState<UserHistoryResponse | null>(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [changingPassword, setChangingPassword] = useState(false);
    const [promoting, setPromoting] = useState(false);
    // Only super admins can set another user's password.
    const isSuperAdmin = Boolean((user as { is_superuser?: boolean } | null)?.is_superuser);

    const fetchHistory = useCallback(async () => {
        if (authLoading || !user || isNaN(userId)) return;
        setLoading(true);
        setError(null);
        try {
            const token = await getAccessToken();
            const res = await getUserHistoryApiV1SuperuserUsersUserIdHistoryGet({
                path: { user_id: userId },
                headers: { Authorization: `Bearer ${token}` },
            });
            if (res.error || !res.data) {
                const msg = detailFromError(res.error, `Failed to load user #${userId}`);
                setError(msg);
                toast.error(msg);
                return;
            }
            setData(res.data);
        } catch (err) {
            const msg = detailFromError(err, "Network error loading user history");
            setError(msg);
            toast.error(msg);
        } finally {
            setLoading(false);
        }
    }, [authLoading, user, userId, getAccessToken]);

    useEffect(() => {
        fetchHistory();
    }, [fetchHistory]);

    const back = (
        <Link
            href="/superadmin/users"
            className="inline-flex items-center text-sm text-muted-foreground hover:text-foreground mb-4"
        >
            <ArrowLeft className="h-4 w-4 mr-1.5" /> Back to Clients
        </Link>
    );

    if (loading) {
        return (
            <main className="container mx-auto px-4 py-8 flex justify-center items-center min-h-[400px]">
                <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
            </main>
        );
    }

    if (error || !data) {
        return (
            <main className="container mx-auto px-4 py-8">
                {back}
                <div className="bg-red-50 border border-red-200 text-red-600 p-4 rounded-md text-sm">
                    {error || "User not found"}
                </div>
            </main>
        );
    }

    const u = data.user;
    const displayName =
        u.first_name || u.last_name ? `${u.first_name || ""} ${u.last_name || ""}`.trim() : u.name || "N/A";

    const details: [string, React.ReactNode][] = [
        ["User ID", <span key="id" className="font-mono">#{u.id}</span>],
        ["Email", u.email || "N/A"],
        ["Name", displayName],
        ["Provider ID", <span key="p" className="font-mono text-xs">{u.provider_id}</span>],
        ["Role", <span key="r" className="uppercase font-medium">{u.role}</span>],
        [
            "Attached Partner Org",
            u.organization_id ? (
                <Link
                    key="org"
                    href={`/superadmin/partners/${u.organization_id}`}
                    className="underline underline-offset-2 hover:text-foreground"
                >
                    Org #{u.organization_id}
                    {u.organization_name ? ` (${u.organization_name})` : ""}
                </Link>
            ) : (
                "None"
            ),
        ],
        ["SuperAdmin", u.is_superuser ? "Yes" : "No"],
        ["Status", <ActiveBadge key="status" active={u.is_active !== false} />],
        ["Created", fmt(u.created_at)],
        ["Last activity", fmt(data.last_run_at)],
    ];

    const completionRate = data.total_runs > 0 ? Math.round(((data.completed_runs ?? 0) / data.total_runs) * 100) : null;
    const stats: [string, number, string?][] = [
        ["Total Agents", data.total_workflows],
        ["Total Calls", data.total_runs],
        ["Completed Calls", data.completed_runs ?? 0, completionRate === null ? "No calls yet" : `${completionRate}% completion`],
        ["Campaigns", data.campaigns_total ?? 0],
        ["Appointments", data.appointments_total ?? 0],
    ];
    const connections = data.calendar_connections ?? [];

    return (
        <main className="container mx-auto px-4 py-8">
            {back}

            <div className="flex justify-between items-center mb-6">
                <div>
                    <h1 className="text-2xl font-bold">{u.email || `User #${u.id}`}</h1>
                    <p className="text-sm text-muted-foreground">Complete profile and activity history</p>
                </div>
                <div className="flex gap-2">
                    {isSuperAdmin && u.id !== (user as { id?: number } | null)?.id && (
                        <Button variant="outline" size="sm" onClick={() => setChangingPassword(true)} className={BTN}>
                            <KeyRound className="h-4 w-4 mr-2" /> Change Password
                        </Button>
                    )}
                    {isSuperAdmin && u.role === "normal_user" && !u.is_superuser && (
                        <Button variant="outline" size="sm" onClick={() => setPromoting(true)} className={BTN}>
                            <UserCog className="h-4 w-4 mr-2" /> Promote to Partner
                        </Button>
                    )}
                    <Button variant="outline" size="sm" onClick={fetchHistory} className={BTN}>
                        <RefreshCw className="h-4 w-4 mr-2" /> Refresh
                    </Button>
                </div>
            </div>

            <div className="grid grid-cols-1 lg:grid-cols-3 gap-6 mb-8">
                <Card className="lg:col-span-2">
                    <CardContent className="p-0">
                        <h2 className="text-lg font-semibold px-6 pt-5 pb-3">Profile</h2>
                        <div className="divide-y">
                            {details.map(([label, value]) => (
                                <div key={label} className="flex justify-between px-6 py-2.5 text-sm">
                                    <span className="font-semibold text-muted-foreground">{label}</span>
                                    <span className="text-right">{value}</span>
                                </div>
                            ))}
                        </div>
                    </CardContent>
                </Card>

                <div className="grid grid-cols-2 lg:grid-cols-1 gap-4 content-start">
                    {stats.map(([label, value, hint]) => (
                        <Card key={label}>
                            <CardContent className="p-4">
                                <div className="text-xs text-muted-foreground">{label}</div>
                                <div className="text-2xl font-bold font-mono">{value}</div>
                                {hint && <div className="text-xs text-muted-foreground">{hint}</div>}
                            </CardContent>
                        </Card>
                    ))}
                </div>
            </div>

            <h2 className="text-xl font-semibold mb-4">Connected Calendars ({connections.length})</h2>
            <Card className="overflow-hidden mb-8">
                <CardContent className="p-0">
                    {connections.length === 0 ? (
                        <div className="text-center p-6 text-sm text-muted-foreground">
                            No Google or Microsoft calendar connected. Bookings are saved in 42voice only.
                        </div>
                    ) : (
                        <div className="divide-y">
                            {connections.map((c) => (
                                <div key={c.provider} className="flex flex-wrap items-center justify-between gap-2 px-6 py-3 text-sm">
                                    <div>
                                        <span className="font-semibold capitalize">{c.provider} Calendar</span>
                                        <span className="ml-2 text-muted-foreground">
                                            {c.account_email ?? ""}
                                            {c.calendar_name ? ` (${c.calendar_name})` : ""}
                                        </span>
                                    </div>
                                    <span
                                        className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${
                                            c.status === "active"
                                                ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300"
                                                : "bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300"
                                        }`}
                                    >
                                        {c.status === "active" ? "Connected" : "Needs reconnect"}
                                    </span>
                                </div>
                            ))}
                        </div>
                    )}
                </CardContent>
            </Card>

            <h2 className="text-xl font-semibold mb-4">Agents ({data.workflows.length})</h2>
            <Card className="overflow-hidden mb-8">
                <CardContent className="p-0">
                    {data.workflows.length === 0 ? (
                        <div className="text-center p-8 text-muted-foreground">This user has not created any agents.</div>
                    ) : (
                        <Table>
                            <TableHeader>
                                <TableRow>
                                    <TableHead className="font-semibold">ID</TableHead>
                                    <TableHead className="font-semibold">Agent Name</TableHead>
                                    <TableHead className="font-semibold">Status</TableHead>
                                    <TableHead className="font-semibold">Created At</TableHead>
                                    <TableHead className="font-semibold text-center">Total Runs</TableHead>
                                    <TableHead className="font-semibold text-right">Actions</TableHead>
                                </TableRow>
                            </TableHeader>
                            <TableBody>
                                {data.workflows.map((w) => (
                                    <TableRow key={w.id}>
                                        <TableCell className="font-mono text-xs text-muted-foreground">#{w.id}</TableCell>
                                        <TableCell className="font-semibold text-sm">{w.name}</TableCell>
                                        <TableCell className="text-xs capitalize">{w.status}</TableCell>
                                        <TableCell className="text-muted-foreground text-xs font-mono">{fmt(w.created_at)}</TableCell>
                                        <TableCell className="text-center">
                                            <span className="inline-flex items-center justify-center min-w-[2rem] px-2 py-0.5 text-xs font-mono font-medium bg-zinc-100 dark:bg-zinc-800/80 rounded-sm border border-zinc-200 dark:border-zinc-700">
                                                {w.total_runs}
                                            </span>
                                        </TableCell>
                                        <TableCell className="text-right">
                                            <Button asChild variant="outline" size="sm" className={BTN}>
                                                <Link href={withReturnTo(`/workflow/${w.id}`, `/superadmin/users/${u.id}`)}>
                                                    <Pencil className="h-3.5 w-3.5" /> Edit
                                                </Link>
                                            </Button>
                                        </TableCell>
                                    </TableRow>
                                ))}
                            </TableBody>
                        </Table>
                    )}
                </CardContent>
            </Card>

            <h2 className="text-xl font-semibold mb-4">Run History ({data.runs.length})</h2>
            <Card className="overflow-hidden">
                <CardContent className="p-0">
                    {data.runs.length === 0 ? (
                        <div className="text-center p-8 text-muted-foreground">No runs yet.</div>
                    ) : (
                        <Table>
                            <TableHeader>
                                <TableRow>
                                    <TableHead className="font-semibold">Run ID</TableHead>
                                    <TableHead className="font-semibold">Agent</TableHead>
                                    <TableHead className="font-semibold">Mode</TableHead>
                                    <TableHead className="font-semibold">State</TableHead>
                                    <TableHead className="font-semibold">Completed</TableHead>
                                    <TableHead className="font-semibold">Created At</TableHead>
                                </TableRow>
                            </TableHeader>
                            <TableBody>
                                {data.runs.map((r) => (
                                    <TableRow
                                        key={r.id}
                                        className="cursor-pointer transition-colors"
                                        onClick={() => router.push(`/workflow/${r.workflow_id}/run/${r.id}`)}
                                    >
                                        <TableCell className="font-mono text-xs text-muted-foreground">#{r.id}</TableCell>
                                        <TableCell className="font-semibold text-sm">{r.workflow_name || `#${r.workflow_id}`}</TableCell>
                                        <TableCell className="text-xs">{r.mode}</TableCell>
                                        <TableCell className="text-xs capitalize">{r.state}</TableCell>
                                        <TableCell className="text-xs">{r.is_completed ? "Yes" : "No"}</TableCell>
                                        <TableCell className="text-muted-foreground text-xs font-mono">{fmt(r.created_at)}</TableCell>
                                    </TableRow>
                                ))}
                            </TableBody>
                        </Table>
                    )}
                </CardContent>
            </Card>

            <PartnerChangeDialog
                open={promoting}
                onOpenChange={setPromoting}
                mode="promote"
                userId={u.id}
                userLabel={u.email || `user #${u.id}`}
                onChanged={fetchHistory}
            />

            <ChangePasswordDialog
                open={changingPassword}
                onOpenChange={setChangingPassword}
                userId={u.id}
                userLabel={u.email || `user #${u.id}`}
                userEmail={u.email}
            />
        </main>
    );
}
