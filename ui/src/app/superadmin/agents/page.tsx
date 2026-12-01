"use client";

import { ChevronLeft, ChevronRight, Loader2, Pencil, RefreshCw, Search } from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import { listAllAgentsApiV1SuperuserAgentsGet } from "@/client/sdk.gen";
import type { AdminAgentSummary } from "@/client/types.gen";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useOrganizationTimezone } from "@/hooks/useOrganizationTimezone";
import { detailFromError } from "@/lib/apiError";
import { useAuth } from "@/lib/auth";
import { formatDate } from "@/lib/dateTime";
import { withReturnTo } from "@/lib/returnTo";

const PAGE_SIZE = 25;
const AGENTS_PATH = "/superadmin/agents";

// Same button look as the Voice Agents table.
const BTN =
    "h-8 rounded-sm text-xs font-medium border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-100 dark:hover:bg-zinc-800 flex items-center gap-1.5";

export default function AllAgentsPage() {
    const router = useRouter();
    const organizationTimezone = useOrganizationTimezone();
    const { user, getAccessToken, loading: authLoading } = useAuth();
    const isSuperAdmin = Boolean((user as { is_superuser?: boolean } | null)?.is_superuser);

    const [agents, setAgents] = useState<AdminAgentSummary[]>([]);
    const [total, setTotal] = useState(0);
    const [page, setPage] = useState(0);
    const [search, setSearch] = useState("");
    const [query, setQuery] = useState("");
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);

    // Wait a moment after typing before asking the server.
    useEffect(() => {
        const timer = setTimeout(() => {
            setQuery(search.trim());
            setPage(0);
        }, 300);
        return () => clearTimeout(timer);
    }, [search]);

    const load = useCallback(async () => {
        if (authLoading || !user || !isSuperAdmin) return;
        setLoading(true);
        setError(null);
        try {
            const token = await getAccessToken();
            const res = await listAllAgentsApiV1SuperuserAgentsGet({
                query: { q: query || undefined, limit: PAGE_SIZE, offset: page * PAGE_SIZE },
                headers: { Authorization: `Bearer ${token}` },
            });
            if (res.error || !res.data) {
                const msg = detailFromError(res.error, "Failed to load agents");
                setError(msg);
                toast.error(msg);
                return;
            }
            setAgents(res.data.agents);
            setTotal(res.data.total);
        } catch (err) {
            const msg = detailFromError(err, "Network error loading agents");
            setError(msg);
            toast.error(msg);
        } finally {
            setLoading(false);
        }
    }, [authLoading, user, isSuperAdmin, getAccessToken, query, page]);

    useEffect(() => {
        load();
    }, [load]);

    const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));

    if (!authLoading && user && !isSuperAdmin) {
        return (
            <main className="container mx-auto px-4 py-8">
                <div className="rounded-md border border-red-200 bg-red-50 p-4 text-sm text-red-600">
                    Only super admins can see all agents.
                </div>
            </main>
        );
    }

    return (
        <main className="container mx-auto px-4 py-8">
            <div className="mb-3 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div className="flex items-center gap-2.5 px-2">
                    <span className="font-medium">Agents</span>
                    <Badge variant="secondary" className="font-normal">
                        {total}
                    </Badge>
                </div>
                <div className="flex items-center gap-2">
                    <div className="relative w-full sm:w-64">
                        <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                        <Input
                            type="search"
                            placeholder="Search agents..."
                            value={search}
                            onChange={(e) => setSearch(e.target.value)}
                            className="h-9 pl-9 text-sm"
                        />
                    </div>
                    <Button variant="outline" size="sm" onClick={load} disabled={loading} className={BTN}>
                        <RefreshCw size={14} className={loading ? "animate-spin" : ""} />
                        Refresh
                    </Button>
                </div>
            </div>

            {loading && agents.length === 0 ? (
                <div className="flex justify-center py-16">
                    <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
                </div>
            ) : error ? (
                <div className="rounded-md border border-red-200 bg-red-50 p-4 text-sm text-red-600">{error}</div>
            ) : agents.length === 0 ? (
                <Card>
                    <CardContent className="p-8 text-center text-muted-foreground">
                        {query ? "No agents match your search." : "No agents yet."}
                    </CardContent>
                </Card>
            ) : (
                <Card className="overflow-hidden">
                    <CardContent className="p-0">
                        <Table>
                            <TableHeader>
                                <TableRow>
                                    <TableHead className="font-semibold">ID</TableHead>
                                    <TableHead className="font-semibold">Agent Name</TableHead>
                                    <TableHead className="font-semibold">Partner</TableHead>
                                    <TableHead className="font-semibold">Owner</TableHead>
                                    <TableHead className="font-semibold">Status</TableHead>
                                    <TableHead className="font-semibold text-center">Total Runs</TableHead>
                                    <TableHead className="font-semibold">Created At</TableHead>
                                    <TableHead className="font-semibold text-right">Actions</TableHead>
                                </TableRow>
                            </TableHeader>
                            <TableBody>
                                {agents.map((a) => (
                                    <TableRow
                                        key={a.id}
                                        className={`transition-colors ${a.status === "archived" ? "opacity-60" : ""}`}
                                    >
                                        <TableCell className="font-mono text-xs text-muted-foreground">#{a.id}</TableCell>
                                        <TableCell className="max-w-[18rem] truncate text-sm font-semibold text-foreground" title={a.name}>
                                            {a.name}
                                        </TableCell>
                                        <TableCell className="text-sm">
                                            {a.partner_label || (a.organization_id === 1 ? "Platform" : `Org #${a.organization_id ?? "?"}`)}
                                        </TableCell>
                                        <TableCell className="max-w-[14rem] truncate text-sm text-muted-foreground" title={a.owner_email ?? undefined}>
                                            {a.owner_email ?? "N/A"}
                                        </TableCell>
                                        <TableCell className="text-xs capitalize">{a.status}</TableCell>
                                        <TableCell className="text-center">
                                            <span className="inline-flex min-w-[2rem] items-center justify-center rounded-sm border border-zinc-200 bg-zinc-100 px-2 py-0.5 font-mono text-xs font-medium text-zinc-900 dark:border-zinc-700 dark:bg-zinc-800/80 dark:text-zinc-100">
                                                {a.total_runs ?? 0}
                                            </span>
                                        </TableCell>
                                        <TableCell className="font-mono text-xs text-muted-foreground">
                                            {a.created_at ? formatDate(a.created_at, organizationTimezone) : "N/A"}
                                        </TableCell>
                                        <TableCell className="text-right">
                                            <div className="flex justify-end gap-1.5">
                                                <Button
                                                    variant="outline"
                                                    size="sm"
                                                    onClick={() => router.push(withReturnTo(`/workflow/${a.id}`, AGENTS_PATH))}
                                                    className={BTN}
                                                >
                                                    <Pencil size={14} />
                                                    Edit
                                                </Button>
                                            </div>
                                        </TableCell>
                                    </TableRow>
                                ))}
                            </TableBody>
                        </Table>

                        {pageCount > 1 && (
                            <div className="flex items-center justify-between border-t px-4 py-3 text-xs text-muted-foreground">
                                <span>
                                    Page {page + 1} of {pageCount}
                                </span>
                                <div className="flex gap-2">
                                    <Button
                                        variant="outline"
                                        size="sm"
                                        className={BTN}
                                        disabled={page === 0 || loading}
                                        onClick={() => setPage((p) => Math.max(0, p - 1))}
                                    >
                                        <ChevronLeft size={14} /> Previous
                                    </Button>
                                    <Button
                                        variant="outline"
                                        size="sm"
                                        className={BTN}
                                        disabled={page + 1 >= pageCount || loading}
                                        onClick={() => setPage((p) => p + 1)}
                                    >
                                        Next <ChevronRight size={14} />
                                    </Button>
                                </div>
                            </div>
                        )}
                    </CardContent>
                </Card>
            )}
        </main>
    );
}
