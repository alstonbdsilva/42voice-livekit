"use client";

import { PhoneOff } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog";
import { getActAs } from "@/lib/actAs";
import { PLAN_REQUIRED_EVENT, type PlanRequiredDetail } from "@/lib/planRequired";

/** Small popup shown when a call or test is refused for lack of plan minutes. */
export function PlanRequiredDialog() {
    const router = useRouter();
    const [refusal, setRefusal] = useState<{ message: string; code?: string } | null>(null);

    useEffect(() => {
        const show = (event: Event) => {
            const detail = (event as CustomEvent<PlanRequiredDetail>).detail;
            setRefusal(typeof detail === "string" ? { message: detail } : detail);
        };
        window.addEventListener(PLAN_REQUIRED_EVENT, show);
        return () => window.removeEventListener(PLAN_REQUIRED_EVENT, show);
    }, []);

    if (!refusal) return null;

    const code = refusal.code;
    const usedUp = code === "minutes_exhausted" || refusal.message.startsWith("You have used all");
    const readOnly = code === "billing_read_only";
    const trialEnded = code === "trial_expired";

    return (
        <Dialog open onOpenChange={(open) => !open && setRefusal(null)}>
            <DialogContent className="max-w-sm text-center">
                <DialogHeader className="items-center gap-3">
                    <div className="flex h-14 w-14 items-center justify-center rounded-full bg-amber-500/15 text-amber-600">
                        <PhoneOff className="h-7 w-7" />
                    </div>
                    <DialogTitle className="text-center">
                        {readOnly
                            ? "Your account is read-only"
                            : trialEnded
                                ? "Your free trial has ended"
                                : usedUp
                                    ? "Your minutes are finished"
                                    : "You need a plan to make calls"}
                    </DialogTitle>
                    <DialogDescription className="text-center">
                        {readOnly || trialEnded
                            ? "Your agents, calls and recordings are safe and viewable. Choose a plan to create, edit and call again."
                            : usedUp
                            ? "Your plan minutes are used up or your plan has expired, so this call did not start. Buy a plan to start calling again."
                            : "This call did not start because you have not bought a plan yet. Choose a plan to get call minutes."}
                    </DialogDescription>
                    {getActAs() && (
                        <p className="text-sm text-muted-foreground">
                            This is {getActAs()?.name}&apos;s account. The client must buy a plan; you cannot buy one on their behalf.
                        </p>
                    )}
                </DialogHeader>
                <DialogFooter className="gap-2 sm:justify-center">
                    <Button variant="outline" onClick={() => setRefusal(null)}>
                        Not now
                    </Button>
                    {!getActAs() && (
                        <Button
                            onClick={() => {
                                setRefusal(null);
                                router.push("/plans");
                            }}
                        >
                            View plans
                        </Button>
                    )}
                </DialogFooter>
            </DialogContent>
        </Dialog>
    );
}
