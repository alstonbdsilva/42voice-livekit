"use client";

import { ArrowLeft, Download, Loader2 } from "lucide-react";
import Link from "next/link";
import { use, useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useAuth } from "@/lib/auth";
import { commissionApi, type StatementDetail } from "@/lib/commissionApi";

import { LinesTable, StatementSummary, TotalsTable } from "../../StatementView";

export default function PartnerStatementPage({ params }: { params: Promise<{ id: string }> }) {
    const id = parseInt(use(params).id, 10);
    const { user, getAccessToken, loading: authLoading } = useAuth();
    const [st, setSt] = useState<StatementDetail | null>(null);
    const [error, setError] = useState<string | null>(null);

    useEffect(() => {
        if (authLoading || !user || isNaN(id)) return;
        (async () => {
            try {
                setSt(await commissionApi.statement(await getAccessToken(), id));
            } catch (e) {
                setError(e instanceof Error ? e.message : "Could not load the statement");
            }
        })();
    }, [authLoading, user, id, getAccessToken]);

    const download = async () => {
        if (!st) return;
        try {
            await commissionApi.downloadCsv(await getAccessToken(), st);
        } catch (e) {
            setError(e instanceof Error ? e.message : "Could not download the CSV");
        }
    };

    return (
        <main className="container mx-auto max-w-5xl space-y-6 px-4 py-8">
            <Link href="/partner/commission" className="inline-flex items-center text-sm text-muted-foreground hover:text-foreground">
                <ArrowLeft className="mr-1.5 h-4 w-4" /> Commission
            </Link>
            {error && <div className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-600">{error}</div>}
            {!st && !error && <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />}
            {st && (
                <>
                    <div className="flex items-center justify-between">
                        <h1 className="text-2xl font-semibold">Statement {st.period}</h1>
                        <Button variant="outline" onClick={download}>
                            <Download className="mr-1.5 h-4 w-4" /> Download CSV
                        </Button>
                    </div>
                    <Card>
                        <CardContent className="space-y-4 pt-6">
                            <StatementSummary s={st} />
                            <TotalsTable totals={st.totals} />
                        </CardContent>
                    </Card>
                    <Card>
                        <CardHeader><CardTitle>Lines</CardTitle></CardHeader>
                        <CardContent><LinesTable lines={st.lines} /></CardContent>
                    </Card>
                </>
            )}
        </main>
    );
}
