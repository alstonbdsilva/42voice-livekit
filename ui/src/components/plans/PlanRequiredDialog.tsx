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
import { PLAN_REQUIRED_EVENT } from "@/lib/planRequired";

/** Small popup shown when a call or test is refused for lack of plan minutes. */
export function PlanRequiredDialog() {
    const router = useRouter();
    const [message, setMessage] = useState<string | null>(null);

    useEffect(() => {
        const show = (event: Event) => setMessage((event as CustomEvent<string>).detail);
        window.addEventListener(PLAN_REQUIRED_EVENT, show);
        return () => window.removeEventListener(PLAN_REQUIRED_EVENT, show);
    }, []);

    if (!message) return null;

    const usedUp = message.startsWith("You have used all");

    return (
        <Dialog open onOpenChange={(open) => !open && setMessage(null)}>
            <DialogContent className="max-w-sm text-center">
                <DialogHeader className="items-center gap-3">
                    <div className="flex h-14 w-14 items-center justify-center rounded-full bg-amber-500/15 text-amber-600">
                        <PhoneOff className="h-7 w-7" />
                    </div>
                    <DialogTitle className="text-center">
                        {usedUp ? "Your minutes are finished" : "You need a plan to make calls"}
                    </DialogTitle>
                    <DialogDescription className="text-center">
                        {usedUp
                            ? "Your plan minutes are used up or your plan has expired, so this call did not start. Buy a plan to start calling again."
                            : "This call did not start because you have not bought a plan yet. Choose a plan to get call minutes."}
                    </DialogDescription>
                </DialogHeader>
                <DialogFooter className="gap-2 sm:justify-center">
                    <Button variant="outline" onClick={() => setMessage(null)}>
                        Not now
                    </Button>
                    <Button
                        onClick={() => {
                            setMessage(null);
                            router.push("/plans");
                        }}
                    >
                        View plans
                    </Button>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    );
}
