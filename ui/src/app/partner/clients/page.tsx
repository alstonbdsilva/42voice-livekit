"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import { ClientStatusBadge } from "@/components/partner/ClientStatusBadge";
import { OpenClientButton } from "@/components/partner/OpenClientButton";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useAuth } from "@/lib/auth";
import { partnerApi, type PartnerClient } from "@/lib/partnerApi";

export default function PartnerClientsPage() {
    const { user, getAccessToken, loading: authLoading } = useAuth();
    const [clients, setClients] = useState<PartnerClient[] | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [adding, setAdding] = useState(false);
    const [email, setEmail] = useState("");
    const [name, setName] = useState("");
    const [busy, setBusy] = useState(false);

    const load = useCallback(async () => {
        try {
            setClients(await partnerApi.list(getAccessToken));
        } catch (e) {
            setError(e instanceof Error ? e.message : "Failed to load clients");
        }
    }, [getAccessToken]);

    useEffect(() => {
        if (authLoading || !user) return;
        void load();
    }, [authLoading, user, load]);

    const create = async () => {
        setBusy(true);
        try {
            await partnerApi.createClient(getAccessToken, { email, name: name || undefined });
            toast.success("Client created.");
            setAdding(false);
            setEmail("");
            setName("");
            await load();
        } catch (e) {
            toast.error(e instanceof Error ? e.message : "Could not create client");
        } finally {
            setBusy(false);
        }
    };

    return (
        <div className="space-y-4 p-6">
            <div className="flex items-center justify-between">
                <h1 className="text-xl font-bold">Clients</h1>
                <Button onClick={() => setAdding(true)}>Add client</Button>
            </div>
            {error && <p className="text-sm text-destructive">{error}</p>}
            <Table>
                <TableHeader>
                    <TableRow>
                        <TableHead>Client</TableHead>
                        <TableHead>Status</TableHead>
                        <TableHead className="text-right">Minutes left</TableHead>
                        <TableHead>Trial ends</TableHead>
                        <TableHead className="text-right">Agents</TableHead>
                        <TableHead className="text-right">Used (30d)</TableHead>
                        <TableHead />
                    </TableRow>
                </TableHeader>
                <TableBody>
                    {(clients ?? []).map((c) => (
                        <TableRow key={c.org_id}>
                            <TableCell>
                                <div className="font-medium">{c.name || c.email}</div>
                                <div className="text-xs text-muted-foreground">{c.email}</div>
                            </TableCell>
                            <TableCell><ClientStatusBadge status={c.billing_status} /></TableCell>
                            <TableCell className="text-right">{c.minutes_available}</TableCell>
                            <TableCell>{c.trial_ends_at ? new Date(c.trial_ends_at).toLocaleDateString() : "—"}</TableCell>
                            <TableCell className="text-right">{c.agent_count}</TableCell>
                            <TableCell className="text-right">{c.minutes_used_30d}</TableCell>
                            <TableCell>
                                <div className="flex justify-end gap-2">
                                    <OpenClientButton orgId={c.org_id} disabled={!c.is_active} />
                                    <Button asChild size="sm" variant="outline">
                                        <Link href={`/partner/clients/${c.org_id}`}>Usage</Link>
                                    </Button>
                                </div>
                            </TableCell>
                        </TableRow>
                    ))}
                    {clients?.length === 0 && (
                        <TableRow><TableCell colSpan={7} className="text-center text-muted-foreground">No clients yet.</TableCell></TableRow>
                    )}
                </TableBody>
            </Table>

            <Dialog open={adding} onOpenChange={(o) => !busy && setAdding(o)}>
                <DialogContent>
                    <DialogHeader><DialogTitle>Add client</DialogTitle></DialogHeader>
                    <div className="space-y-3">
                        <div><Label htmlFor="c-email">Email</Label><Input id="c-email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} /></div>
                        <div><Label htmlFor="c-name">Name (optional)</Label><Input id="c-name" value={name} onChange={(e) => setName(e.target.value)} /></div>
                    </div>
                    <DialogFooter>
                        <Button variant="outline" disabled={busy} onClick={() => setAdding(false)}>Cancel</Button>
                        <Button disabled={busy || !email.includes("@")} onClick={create}>Create</Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>
        </div>
    );
}
