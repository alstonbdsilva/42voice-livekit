"use client";

import { AlertTriangle, Check, Copy, KeyRound, Loader2, Mail } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { adminSetUserPasswordApiV1SuperuserUsersUserIdPasswordPost } from "@/client/sdk.gen";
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

interface ChangePasswordDialogProps {
    open: boolean;
    onOpenChange: (open: boolean) => void;
    userId: number;
    /** Shown to the admin: who is getting the new password. */
    userLabel: string;
    /** The address the new password is emailed to (if known). */
    userEmail?: string | null;
}

export function ChangePasswordDialog({ open, onOpenChange, userId, userLabel, userEmail }: ChangePasswordDialogProps) {
    const { getAccessToken } = useAuth();
    const [generate, setGenerate] = useState(true);
    const [password, setPassword] = useState("");
    const [submitting, setSubmitting] = useState(false);
    // Set only when the email could not be sent, so the admin can pass it on.
    const [fallbackPassword, setFallbackPassword] = useState<string | null>(null);
    const [copied, setCopied] = useState(false);

    useEffect(() => {
        if (open) {
            setGenerate(true);
            setPassword("");
            setFallbackPassword(null);
            setCopied(false);
        }
    }, [open]);

    const tooShort = !generate && password.length < 8;

    const submit = async (e: React.FormEvent) => {
        e.preventDefault();
        if (tooShort) return;
        setSubmitting(true);
        try {
            const token = await getAccessToken();
            const res = await adminSetUserPasswordApiV1SuperuserUsersUserIdPasswordPost({
                path: { user_id: userId },
                headers: { Authorization: `Bearer ${token}` },
                body: { password: generate ? null : password },
            });
            if (res.error || !res.data) {
                toast.error(detailFromError(res.error, "Could not change the password"));
                return;
            }
            if (res.data.email_sent) {
                toast.success(res.data.message);
                onOpenChange(false);
            } else {
                toast.warning("Password changed, but the email could not be sent.");
                setFallbackPassword(res.data.temporary_password ?? password);
            }
        } catch (err) {
            toast.error(detailFromError(err, "Could not change the password"));
        } finally {
            setSubmitting(false);
        }
    };

    const copyPassword = async () => {
        if (!fallbackPassword) return;
        try {
            await navigator.clipboard.writeText(fallbackPassword);
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
        } catch {
            toast.error("Could not copy. Select the password and copy it manually.");
        }
    };

    return (
        <Dialog open={open} onOpenChange={onOpenChange}>
            <DialogContent>
                <DialogHeader>
                    <DialogTitle className="flex items-center gap-2">
                        <KeyRound className="h-5 w-5" /> Change password
                    </DialogTitle>
                    <DialogDescription>Set a new password for {userLabel}.</DialogDescription>
                </DialogHeader>

                {fallbackPassword ? (
                    <div className="space-y-4 py-2">
                        <div className="flex items-start gap-2.5 rounded-md border border-amber-200/80 bg-amber-50/60 p-3.5 text-sm text-amber-900 dark:border-amber-900/60 dark:bg-amber-950/20 dark:text-amber-200">
                            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" />
                            <div>
                                <p className="font-semibold">The password was changed, but the email was not sent</p>
                                <p className="mt-0.5">Share this password with the user yourself. It is shown only now.</p>
                            </div>
                        </div>
                        <div className="flex items-center gap-2">
                            <code className="min-w-0 flex-1 truncate rounded-md border bg-muted px-3 py-2 font-mono text-sm">
                                {fallbackPassword}
                            </code>
                            <Button type="button" variant="outline" size="sm" onClick={copyPassword} aria-label="Copy password">
                                {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
                            </Button>
                        </div>
                        <DialogFooter>
                            <Button type="button" onClick={() => onOpenChange(false)}>
                                Done
                            </Button>
                        </DialogFooter>
                    </div>
                ) : (
                    <form onSubmit={submit} className="space-y-4 py-2">
                        <div className="grid grid-cols-2 gap-2">
                            <Button
                                type="button"
                                variant={generate ? "default" : "outline"}
                                size="sm"
                                onClick={() => setGenerate(true)}
                            >
                                Generate for me
                            </Button>
                            <Button
                                type="button"
                                variant={generate ? "outline" : "default"}
                                size="sm"
                                onClick={() => setGenerate(false)}
                            >
                                I will type one
                            </Button>
                        </div>

                        {!generate && (
                            <div className="space-y-1.5">
                                <Label htmlFor="admin-new-password">New password</Label>
                                <Input
                                    id="admin-new-password"
                                    type="text"
                                    autoComplete="off"
                                    value={password}
                                    onChange={(e) => setPassword(e.target.value)}
                                    placeholder="At least 8 characters"
                                />
                                {password.length > 0 && tooShort && (
                                    <p className="text-xs text-red-600">Use at least 8 characters.</p>
                                )}
                            </div>
                        )}

                        <div className="flex items-start gap-2.5 rounded-md border border-blue-200/80 bg-blue-50/60 p-3 text-xs text-blue-900 dark:border-blue-900/60 dark:bg-blue-950/20 dark:text-blue-200">
                            <Mail className="mt-0.5 h-4 w-4 shrink-0 text-blue-600 dark:text-blue-400" />
                            <p>
                                The new password is emailed to <strong>{userEmail || "the user"}</strong>. They will be asked to
                                choose their own password the next time they sign in.
                            </p>
                        </div>

                        <DialogFooter>
                            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
                                Cancel
                            </Button>
                            <Button type="submit" disabled={submitting || tooShort}>
                                {submitting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                                Change &amp; email password
                            </Button>
                        </DialogFooter>
                    </form>
                )}
            </DialogContent>
        </Dialog>
    );
}
