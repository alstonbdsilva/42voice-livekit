"use client";

import { Bot, Megaphone, Pencil, PhoneCall, PhoneForwarded, Timer, TrendingUp } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";

import type { PartnerOverviewResponse, PartnerStats } from "@/client/types.gen";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { withReturnTo } from "@/lib/returnTo";

export function formatDuration(totalSeconds: number | undefined): string {
    const seconds = Math.max(0, Math.round(totalSeconds ?? 0));
    if (seconds < 60) return `${seconds}s`;
    const minutes = Math.floor(seconds / 60);
    if (minutes < 60) return `${minutes}m`;
    const hours = Math.floor(minutes / 60);
    return `${hours}h ${minutes % 60}m`;
}

export function formatDateTime(value: string | null | undefined): string {
    if (!value) return "Never";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? "Never" : date.toLocaleString();
}

function formatDate(value: string | null | undefined): string {
    if (!value) return "N/A";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? "N/A" : date.toLocaleDateString();
}

const PILL_TONES: Record<string, string> = {
    ok: "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300",
    warn: "bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300",
    bad: "bg-red-100 text-red-800 dark:bg-red-900/40 dark:text-red-300",
    off: "bg-zinc-200 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300",
};

const STATE_TONES: Record<string, string> = {
    active: "ok",
    completed: "ok",
    running: "ok",
    created: "off",
    initialized: "off",
    paused: "warn",
    syncing: "warn",
    failed: "bad",
    archived: "off",
};

function Pill({ value, label }: { value: string; label?: string }) {
    return (
        <span
            className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium capitalize ${PILL_TONES[STATE_TONES[value] ?? "off"]}`}
        >
            {label ?? value.replace(/_/g, " ")}
        </span>
    );
}

function StatCard({ icon, label, value, hint }: { icon: ReactNode; label: string; value: ReactNode; hint?: ReactNode }) {
    return (
        <Card>
            <CardHeader className="pb-2">
                <CardDescription className="flex items-center gap-1.5 text-xs">
                    {icon}
                    {label}
                </CardDescription>
                <CardTitle className="text-2xl font-bold">{value}</CardTitle>
            </CardHeader>
            {hint && <CardContent className="pt-0 text-xs text-muted-foreground">{hint}</CardContent>}
        </Card>
    );
}

export function PartnerStatsGrid({ stats }: { stats: PartnerStats }) {
    const total = stats.calls_total ?? 0;
    const completed = stats.calls_completed ?? 0;
    const rate = total > 0 ? Math.round((completed / total) * 100) : 0;
    return (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
            <StatCard
                icon={<Bot className="h-3.5 w-3.5" />}
                label="Voice agents"
                value={
                    <>
                        {stats.agents_active ?? 0}
                        <span className="text-base font-medium text-muted-foreground"> / {stats.agents_total ?? 0}</span>
                    </>
                }
                hint="Active / total agents"
            />
            <StatCard
                icon={<PhoneCall className="h-3.5 w-3.5" />}
                label="Total calls"
                value={total}
                hint={`${stats.calls_7d ?? 0} in the last 7 days, ${stats.calls_30d ?? 0} in 30 days`}
            />
            <StatCard
                icon={<TrendingUp className="h-3.5 w-3.5" />}
                label="Completed calls"
                value={completed}
                hint={total > 0 ? `${rate}% completion rate` : "No calls yet"}
            />
            <StatCard
                icon={<Megaphone className="h-3.5 w-3.5" />}
                label="Campaigns"
                value={stats.campaigns_total ?? 0}
                hint={`${stats.campaigns_running ?? 0} running now`}
            />
            <StatCard
                icon={<PhoneForwarded className="h-3.5 w-3.5" />}
                label="Phone numbers"
                value={stats.phone_numbers_total ?? 0}
                hint={`${stats.telephony_configs_total ?? 0} telephony configuration(s)`}
            />
            <StatCard
                icon={<Timer className="h-3.5 w-3.5" />}
                label="Talk time"
                value={formatDuration(stats.total_duration_seconds)}
                hint={`Last activity: ${formatDateTime(stats.last_activity_at)}`}
            />
        </div>
    );
}

function Empty({ children }: { children: ReactNode }) {
    return <div className="py-8 text-center text-sm text-muted-foreground">{children}</div>;
}

export function PartnerActivityTabs({
    overview,
    returnTo,
}: {
    overview: PartnerOverviewResponse;
    /** Where the editor's back arrow should return to (e.g. this partner's page). */
    returnTo?: string;
}) {
    const { agents, recent_runs: runs, campaigns, phone_numbers: numbers } = overview;
    return (
        <Card>
            <CardHeader>
                <CardTitle>Agents &amp; activity</CardTitle>
                <CardDescription>What this partner organization has built and run.</CardDescription>
            </CardHeader>
            <CardContent>
                <Tabs defaultValue="agents" className="space-y-4">
                    <TabsList>
                        <TabsTrigger value="agents">Agents ({agents.length})</TabsTrigger>
                        <TabsTrigger value="calls">Recent calls ({runs.length})</TabsTrigger>
                        <TabsTrigger value="campaigns">Campaigns ({campaigns.length})</TabsTrigger>
                        <TabsTrigger value="numbers">Phone numbers ({numbers.length})</TabsTrigger>
                    </TabsList>

                    <TabsContent value="agents" className="mt-0">
                        {agents.length === 0 ? (
                            <Empty>No voice agents created yet.</Empty>
                        ) : (
                            <Table>
                                <TableHeader>
                                    <TableRow>
                                        <TableHead>Agent</TableHead>
                                        <TableHead>Status</TableHead>
                                        <TableHead>Owner</TableHead>
                                        <TableHead>Calls (done / total)</TableHead>
                                        <TableHead>Last call</TableHead>
                                        <TableHead>Created</TableHead>
                                        <TableHead className="text-right">Actions</TableHead>
                                    </TableRow>
                                </TableHeader>
                                <TableBody>
                                    {agents.map((a) => (
                                        <TableRow key={a.id}>
                                            <TableCell className="max-w-xs">
                                                <div className="truncate font-medium" title={a.name}>
                                                    {a.name}
                                                </div>
                                                <div className="font-mono text-xs text-muted-foreground">#{a.id}</div>
                                            </TableCell>
                                            <TableCell>
                                                <Pill value={a.status} />
                                            </TableCell>
                                            <TableCell className="text-sm">{a.owner_email ?? "N/A"}</TableCell>
                                            <TableCell className="text-sm">
                                                {a.completed_runs ?? 0} / {a.total_runs ?? 0}
                                            </TableCell>
                                            <TableCell className="text-sm text-muted-foreground">
                                                {formatDateTime(a.last_run_at)}
                                            </TableCell>
                                            <TableCell className="text-sm text-muted-foreground">
                                                {formatDate(a.created_at)}
                                            </TableCell>
                                            <TableCell className="text-right">
                                                <Button asChild variant="outline" size="sm">
                                                    <Link href={withReturnTo(`/workflow/${a.id}`, returnTo)}>
                                                        <Pencil className="mr-1.5 h-3.5 w-3.5" /> Edit
                                                    </Link>
                                                </Button>
                                            </TableCell>
                                        </TableRow>
                                    ))}
                                </TableBody>
                            </Table>
                        )}
                    </TabsContent>

                    <TabsContent value="calls" className="mt-0">
                        {runs.length === 0 ? (
                            <Empty>No calls yet.</Empty>
                        ) : (
                            <Table>
                                <TableHeader>
                                    <TableRow>
                                        <TableHead>Call</TableHead>
                                        <TableHead>Agent</TableHead>
                                        <TableHead>Mode</TableHead>
                                        <TableHead>Status</TableHead>
                                        <TableHead>When</TableHead>
                                    </TableRow>
                                </TableHeader>
                                <TableBody>
                                    {runs.map((r) => (
                                        <TableRow key={r.id}>
                                            <TableCell className="font-mono text-sm">{r.name}</TableCell>
                                            <TableCell className="max-w-xs truncate text-sm" title={r.workflow_name ?? undefined}>
                                                {r.workflow_name ?? `Agent #${r.workflow_id}`}
                                            </TableCell>
                                            <TableCell className="text-sm text-muted-foreground">{r.mode}</TableCell>
                                            <TableCell>
                                                <Pill value={r.state} />
                                            </TableCell>
                                            <TableCell className="text-sm text-muted-foreground">
                                                {formatDateTime(r.created_at)}
                                            </TableCell>
                                        </TableRow>
                                    ))}
                                </TableBody>
                            </Table>
                        )}
                    </TabsContent>

                    <TabsContent value="campaigns" className="mt-0">
                        {campaigns.length === 0 ? (
                            <Empty>No campaigns yet.</Empty>
                        ) : (
                            <Table>
                                <TableHeader>
                                    <TableRow>
                                        <TableHead>Campaign</TableHead>
                                        <TableHead>Agent</TableHead>
                                        <TableHead>Status</TableHead>
                                        <TableHead>Progress</TableHead>
                                        <TableHead>Failed</TableHead>
                                    </TableRow>
                                </TableHeader>
                                <TableBody>
                                    {campaigns.map((c) => (
                                        <TableRow key={c.id}>
                                            <TableCell className="font-medium">{c.name}</TableCell>
                                            <TableCell className="text-sm">{c.agent_name ?? "N/A"}</TableCell>
                                            <TableCell>
                                                <Pill value={c.state} />
                                            </TableCell>
                                            <TableCell className="text-sm">
                                                {c.processed_rows ?? 0} / {c.total_rows ?? "?"}
                                            </TableCell>
                                            <TableCell className="text-sm">{c.failed_rows ?? 0}</TableCell>
                                        </TableRow>
                                    ))}
                                </TableBody>
                            </Table>
                        )}
                    </TabsContent>

                    <TabsContent value="numbers" className="mt-0">
                        {numbers.length === 0 ? (
                            <Empty>No phone numbers connected.</Empty>
                        ) : (
                            <Table>
                                <TableHeader>
                                    <TableRow>
                                        <TableHead>Number</TableHead>
                                        <TableHead>Label</TableHead>
                                        <TableHead>Provider</TableHead>
                                        <TableHead>Inbound agent</TableHead>
                                        <TableHead>Status</TableHead>
                                    </TableRow>
                                </TableHeader>
                                <TableBody>
                                    {numbers.map((n) => (
                                        <TableRow key={n.id}>
                                            <TableCell className="font-mono text-sm">{n.address}</TableCell>
                                            <TableCell className="text-sm">{n.label ?? "N/A"}</TableCell>
                                            <TableCell className="text-sm capitalize">{n.provider ?? "N/A"}</TableCell>
                                            <TableCell className="text-sm">{n.inbound_agent_name ?? "Not set"}</TableCell>
                                            <TableCell>
                                                <Pill
                                                    value={n.is_active === false ? "archived" : "active"}
                                                    label={n.is_active === false ? "Inactive" : "Active"}
                                                />
                                            </TableCell>
                                        </TableRow>
                                    ))}
                                </TableBody>
                            </Table>
                        )}
                    </TabsContent>
                </Tabs>
            </CardContent>
        </Card>
    );
}
