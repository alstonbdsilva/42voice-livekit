"use client";

import { Loader2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog";

/** Small "Active" / "Disabled" pill used in the user and partner screens. */
export function ActiveBadge({ active }: { active: boolean }) {
    return (
        <span
            className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium ${
                active
                    ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300"
                    : "bg-zinc-200 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300"
            }`}
        >
            <span className={`size-1.5 rounded-full ${active ? "bg-emerald-500" : "bg-zinc-400"}`} />
            {active ? "Active" : "Disabled"}
        </span>
    );
}

/**
 * Confirmation for disabling / enabling an account.
 * `isActive` is the CURRENT state, so the dialog offers the opposite action.
 */
export function ToggleStatusDialog({
    open,
    onOpenChange,
    kind,
    name,
    isActive,
    busy,
    onConfirm,
}: {
    open: boolean;
    onOpenChange: (open: boolean) => void;
    kind: "user" | "partner";
    name: string;
    isActive: boolean;
    busy: boolean;
    onConfirm: () => void;
}) {
    const disabling = isActive;
    const noun = kind === "partner" ? "partner organization" : "user";
    return (
        <Dialog open={open} onOpenChange={onOpenChange}>
            <DialogContent>
                <DialogHeader>
                    <DialogTitle>{disabling ? `Disable ${noun}` : `Enable ${noun}`}</DialogTitle>
                    <DialogDescription>
                        {disabling ? (
                            <>
                                <span className="font-medium text-foreground">{name}</span> will not be able to sign in
                                {kind === "partner" ? ", and neither will any of their clients" : ""}. Anyone already
                                signed in is blocked on their next action. All data is kept, and you can enable the
                                account again at any time.
                            </>
                        ) : (
                            <>
                                <span className="font-medium text-foreground">{name}</span> will be able to sign in
                                again{kind === "partner" ? ", together with their clients" : ""}.
                            </>
                        )}
                    </DialogDescription>
                </DialogHeader>
                <DialogFooter>
                    <Button variant="ghost" onClick={() => onOpenChange(false)}>
                        Cancel
                    </Button>
                    <Button
                        variant={disabling ? "destructive" : "default"}
                        onClick={onConfirm}
                        disabled={busy}
                    >
                        {busy ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                        {disabling ? "Disable" : "Enable"}
                    </Button>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    );
}
