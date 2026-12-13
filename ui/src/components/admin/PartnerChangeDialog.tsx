"use client";

import { Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import {
    demoteToClientApiV1SuperuserUsersUserIdDemoteToClientPost,
    promoteToPartnerApiV1SuperuserUsersUserIdPromoteToPartnerPost,
} from "@/client/sdk.gen";
import { Button } from "@/components/ui/button";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { detailFromError } from "@/lib/apiError";
import { useAuth } from "@/lib/auth";

const MAX_REASON = 500;

interface PartnerChangeDialogProps {
    open: boolean;
    onOpenChange: (open: boolean) => void;
    mode: "promote" | "demote";
    userId: number;
    userLabel: string;
    /** Called after a successful change so the page can refetch. */
    onChanged: () => void | Promise<void>;
}

export function PartnerChangeDialog({ open, onOpenChange, mode, userId, userLabel, onChanged }: PartnerChangeDialogProps) {
    const { getAccessToken } = useAuth();
    const [reason, setReason] = useState("");
    const [submitting, setSubmitting] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const promote = mode === "promote";

    useEffect(() => {
        if (open) {
            setReason("");
            setError(null);
        }
    }, [open]);

    const trimmed = reason.trim();

    const submit = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!trimmed) return;
        setSubmitting(true);
        setError(null);
        try {
            const token = await getAccessToken();
            const call = promote
                ? promoteToPartnerApiV1SuperuserUsersUserIdPromoteToPartnerPost
                : demoteToClientApiV1SuperuserUsersUserIdDemoteToClientPost;
            const res = await call({
                path: { user_id: userId },
                headers: { Authorization: `Bearer ${token}` },
                body: { reason: trimmed },
            });
            if (res.error || !res.data) {
                // 409 carries {detail: {code, message}}; everything else goes through detailFromError.
                const detail = (res.error as { detail?: { code?: string; message?: string } } | undefined)?.detail;
                if (detail && typeof detail === "object" && !Array.isArray(detail) && detail.message) {
                    setError(
                        detail.code === "partner_has_clients"
                            ? "This partner still has clients. Move or remove them first."
                            : detail.message,
                    );
                } else if (res.response?.status === 403) {
                    setError("Only super admins can do this.");
                } else if (res.response?.status === 404) {
                    setError("User not found. It may have been deleted.");
                } else {
                    setError(detailFromError(res.error, "Could not complete the change"));
                }
                return;
            }
            toast.success(promote ? `${userLabel} is now a partner.` : `${userLabel} is now a client.`);
            onOpenChange(false);
            await onChanged();
        } catch (err) {
            setError(detailFromError(err, "Could not complete the change"));
        } finally {
            setSubmitting(false);
        }
    };

    return (
        <Dialog open={open} onOpenChange={onOpenChange}>
            <DialogContent>
                <DialogHeader>
                    <DialogTitle>{promote ? "Promote to Partner" : "Demote to client"}</DialogTitle>
                    <DialogDescription>
                        {promote ? `Make ${userLabel} a partner admin.` : `Make ${userLabel} a client again.`} The
                        reason is recorded in the audit log.
                    </DialogDescription>
                </DialogHeader>
                <form onSubmit={submit} className="space-y-4 py-2">
                    <div className="space-y-1.5">
                        <Label htmlFor="partner-change-reason">Reason</Label>
                        <Textarea
                            id="partner-change-reason"
                            value={reason}
                            maxLength={MAX_REASON}
                            onChange={(e) => setReason(e.target.value)}
                            placeholder="Why is this change being made?"
                        />
                        <p className="text-xs text-muted-foreground text-right">
                            {reason.length}/{MAX_REASON}
                        </p>
                    </div>
                    {error && (
                        <div role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-600">
                            {error}
                        </div>
                    )}
                    <DialogFooter>
                        <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
                            Cancel
                        </Button>
                        <Button type="submit" disabled={submitting || !trimmed}>
                            {submitting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                            Confirm
                        </Button>
                    </DialogFooter>
                </form>
            </DialogContent>
        </Dialog>
    );
}
