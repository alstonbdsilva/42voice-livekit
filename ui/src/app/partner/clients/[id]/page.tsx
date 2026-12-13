"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";

import { ClientStatusBadge } from "@/components/partner/ClientStatusBadge";
import { OpenClientButton } from "@/components/partner/OpenClientButton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useAuth } from "@/lib/auth";
import { type ClientUsage, partnerApi, type PartnerClientDetail } from "@/lib/partnerApi";

const iso = (d: Date) => d.toISOString().slice(0, 10);

export default function PartnerClientDetailPage() {
    const id = Number(useParams<{ id: string }>().id);
    const { user, getAccessToken, loading: authLoading } = useAuth();
    const [client, setClient] = useState<PartnerClientDetail | null>(null);
    const [usage, setUsage] = useState<ClientUsage | null>(null);
    const [error, setError] = useState<string | null>(null);

    useEffect(() => {
        if (authLoading || !user) return;
        const to = new Date();
        const from = new Date(to.getTime() - 29 * 86400000);
        Promise.all([partnerApi.get(getAccessToken, id), partnerApi.usage(getAccessToken, id, iso(from), iso(to))])
            .then(([c, u]) => {
                setClient(c);
                setUsage(u);
            })
            .catch((e) => setError(e instanceof Error ? e.message : "Failed to load client"));
    }, [authLoading, user, getAccessToken, id]);

    if (error) return <div className="p-6 text-destructive">{error}</div>;
    if (!client || !usage) return <div className="p-6 text-muted-foreground">Loading...</div>;

    const max = Math.max(1, ...usage.days.map((d) => d.minutes_used));
    return (
        <div className="space-y-4 p-6">
            <Link href="/partner/clients" className="text-sm text-muted-foreground hover:underline">Back to clients</Link>
            <div className="flex items-center justify-between">
                <div>
                    <h1 className="text-xl font-bold">{client.name || client.email}</h1>
                    <div className="mt-1 flex items-center gap-2 text-sm text-muted-foreground">
                        <ClientStatusBadge status={client.billing_status} />
                        <span>{client.plan_name ?? "No plan"}</span>
                    </div>
                </div>
                <OpenClientButton orgId={client.org_id} disabled={!client.is_active} />
            </div>
            <div className="grid grid-cols-2 gap-3 text-sm md:grid-cols-4">
                <Stat label="Minutes available" value={usage.balance_minutes} />
                <Stat label={`Used ${usage.start} to ${usage.end}`} value={usage.total_minutes_used} />
                <Stat label="Calls" value={usage.total_runs} />
                <Stat label="Next expiry" value={usage.next_expiry ? new Date(usage.next_expiry).toLocaleDateString() : "—"} />
            </div>
            <div className="flex h-32 items-end gap-0.5 rounded border p-2" aria-label="Minutes used per day">
                {usage.days.map((d) => (
                    <div
                        key={d.date}
                        title={`${d.date}: ${d.minutes_used} min, ${d.runs} calls`}
                        className="flex-1 rounded-t bg-indigo-500"
                        style={{ height: `${(d.minutes_used / max) * 100}%`, minHeight: d.minutes_used ? 2 : 0 }}
                    />
                ))}
            </div>
            <Table>
                <TableHeader>
                    <TableRow><TableHead>Date</TableHead><TableHead className="text-right">Minutes</TableHead><TableHead className="text-right">Calls</TableHead></TableRow>
                </TableHeader>
                <TableBody>
                    {[...usage.days].reverse().map((d) => (
                        <TableRow key={d.date}>
                            <TableCell>{d.date}</TableCell>
                            <TableCell className="text-right">{d.minutes_used}</TableCell>
                            <TableCell className="text-right">{d.runs}</TableCell>
                        </TableRow>
                    ))}
                </TableBody>
            </Table>
        </div>
    );
}

function Stat({ label, value }: { label: string; value: string | number }) {
    return (
        <div className="rounded border p-3">
            <div className="text-xs text-muted-foreground">{label}</div>
            <div className="text-lg font-semibold">{value}</div>
        </div>
    );
}
