"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

export default function APIKeysPage() {
    const router = useRouter();

    useEffect(() => {
        router.replace("/settings?tab=developers");
    }, [router]);

    return (
        <div className="p-8 text-sm text-muted-foreground">
            Redirecting to Settings...
        </div>
    );
}
