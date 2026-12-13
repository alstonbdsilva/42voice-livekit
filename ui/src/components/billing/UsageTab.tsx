"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { billingApi, type BillingLedgerEntry, formatMins } from "@/lib/billingApi";
import { formatDateTime } from "@/lib/plansFormat";

const kindLabel = (k: string) => k.replaceAll("_", " ").replace(/^\w/, (c) => c.toUpperCase());

/** Minutes ledger history (wallet entries only), newest first. */
export function UsageTab() {
    const [entries, setEntries] = useState<BillingLedgerEntry[] | null>(null);
    const [next, setNext] = useState<number | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [loadingMore, setLoadingMore] = useState(false);
    const loaded = useRef(false);

    const load = useCallback(async (cursor?: number | null) => {
        try {
            const page = await billingApi.ledger(cursor);
            setEntries((prev) => (cursor ? [...(prev ?? []), ...page.entries] : page.entries));
            setNext(page.next_cursor);
            setError(null);
        } catch (e) {
            setError(e instanceof Error ? e.message : "Could not load usage history");
        }
    }, []);

    useEffect(() => {
        if (loaded.current) return;
        loaded.current = true;
        void load();
    }, [load]);

    if (error) return <p className="text-sm text-destructive">{error}</p>;
    if (!entries) return <Skeleton className="h-64 rounded-lg" />;

    return (
        <Card>
            <CardHeader>
                <CardTitle>Usage</CardTitle>
                <CardDescription>Every change to your minutes balance.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
                {entries.length === 0 ? (
                    <p className="text-sm text-muted-foreground">No activity yet.</p>
                ) : (
                    <Table>
                        <TableHeader>
                            <TableRow>
                                <TableHead>When</TableHead>
                                <TableHead>What</TableHead>
                                <TableHead>Note</TableHead>
                                <TableHead className="text-right">Minutes</TableHead>
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {entries.map((e) => (
                                <TableRow key={e.id}>
                                    <TableCell>{formatDateTime(e.created_at)}</TableCell>
                                    <TableCell>{kindLabel(e.kind)}</TableCell>
                                    <TableCell className="text-muted-foreground">{e.memo ?? "-"}</TableCell>
                                    <TableCell className={`text-right ${e.minutes_delta < 0 ? "" : "text-emerald-600"}`}>
                                        {e.minutes_delta > 0 ? "+" : ""}
                                        {formatMins(e.minutes_delta)}
                                    </TableCell>
                                </TableRow>
                            ))}
                        </TableBody>
                    </Table>
                )}
                {next !== null && (
                    <Button
                        variant="outline"
                        disabled={loadingMore}
                        onClick={async () => {
                            setLoadingMore(true);
                            await load(next);
                            setLoadingMore(false);
                        }}
                    >
                        Load more
                    </Button>
                )}
            </CardContent>
        </Card>
    );
}
