"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { ACT_AS_EVENT, type ActAs, exitActAs, getActAs } from "@/lib/actAs";

export function useActAs(): ActAs | null {
    const [acting, setActing] = useState<ActAs | null>(null);
    useEffect(() => {
        const sync = () => setActing(getActAs());
        sync();
        window.addEventListener(ACT_AS_EVENT, sync);
        return () => window.removeEventListener(ACT_AS_EVENT, sync);
    }, []);
    return acting;
}

/** Persistent strip while a partner works inside a client's account. */
export function ActAsBanner() {
    const acting = useActAs();
    const router = useRouter();
    if (!acting) return null;
    return (
        <div role="status" className="flex items-center justify-between gap-3 bg-indigo-600 px-4 py-2 text-sm text-white">
            <span>Working in {acting.name}&apos;s account</span>
            <Button
                size="sm"
                variant="secondary"
                className="h-7"
                onClick={() => {
                    exitActAs();
                    router.push("/partner/clients");
                }}
            >
                Exit
            </Button>
        </div>
    );
}
