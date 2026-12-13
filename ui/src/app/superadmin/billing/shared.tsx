"use client";

import { Loader2 } from "lucide-react";
import { useCallback, useState } from "react";

import { Button } from "@/components/ui/button";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { detailFromError } from "@/lib/apiError";
import { useAuth } from "@/lib/auth";

export const fmtDate = (d?: string | null) => (d ? new Date(d).toLocaleString() : "—");

/** Prices are shown in major units and sent as integer minor units (x100). */
export const toMinor = (major: string) => Math.round(parseFloat(major) * 100);
export const toMajor = (minor: number) => (minor / 100).toFixed(2);

/** Bearer header for the generated client; throws a readable Error when the API replies with an error. */
export function useBillingAdmin() {
    const { user, getAccessToken, loading } = useAuth();
    const headers = useCallback(async () => ({ Authorization: `Bearer ${await getAccessToken()}` }), [getAccessToken]);
    return { user, ready: !loading && !!user, headers };
}

export function unwrap<T>(res: { data?: T; error?: unknown }, fallback: string): T {
    if (res.error || res.data === undefined) throw new Error(detailFromError(res.error, fallback));
    return res.data;
}

export const errText = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);

/**
 * Confirmation dialog for money- or platform-affecting actions.
 * `phrase` forces the operator to type it exactly; `reason` makes a free-text reason mandatory.
 * `onConfirm` returns an error string to show inline (dialog stays open) or null on success.
 */
export function ConfirmDialog({
    open,
    onClose,
    title,
    description,
    confirmLabel,
    phrase,
    reason,
    destructive,
    onConfirm,
}: {
    open: boolean;
    onClose: () => void;
    title: string;
    description: React.ReactNode;
    confirmLabel: string;
    phrase?: string;
    reason?: boolean;
    destructive?: boolean;
    onConfirm: (reason: string) => Promise<string | null>;
}) {
    const [typed, setTyped] = useState("");
    const [why, setWhy] = useState("");
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const ok = (!phrase || typed === phrase) && (!reason || why.trim().length >= 3);

    const close = () => {
        if (busy) return;
        setTyped("");
        setWhy("");
        setError(null);
        onClose();
    };

    const submit = async () => {
        setBusy(true);
        setError(null);
        const err = await onConfirm(why.trim());
        setBusy(false);
        if (err) {
            setError(err);
            return;
        }
        setTyped("");
        setWhy("");
        onClose();
    };

    return (
        <Dialog open={open} onOpenChange={(o) => !o && close()}>
            <DialogContent>
                <DialogHeader>
                    <DialogTitle>{title}</DialogTitle>
                    <DialogDescription asChild>
                        <div className="space-y-2 text-sm text-muted-foreground">{description}</div>
                    </DialogDescription>
                </DialogHeader>
                {reason && (
                    <div className="space-y-1.5">
                        <Label htmlFor="confirm-reason">Reason (required, saved to the audit log)</Label>
                        <Input id="confirm-reason" value={why} onChange={(e) => setWhy(e.target.value)} />
                    </div>
                )}
                {phrase && (
                    <div className="space-y-1.5">
                        <Label htmlFor="confirm-phrase">
                            Type <span className="font-mono font-semibold">{phrase}</span> to confirm
                        </Label>
                        <Input
                            id="confirm-phrase"
                            value={typed}
                            autoComplete="off"
                            onChange={(e) => setTyped(e.target.value)}
                        />
                    </div>
                )}
                {error && <p className="text-sm text-red-600">{error}</p>}
                <DialogFooter>
                    <Button variant="outline" onClick={close} disabled={busy}>
                        Cancel
                    </Button>
                    <Button
                        variant={destructive ? "destructive" : "default"}
                        onClick={submit}
                        disabled={!ok || busy}
                    >
                        {busy && <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />}
                        {confirmLabel}
                    </Button>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    );
}
