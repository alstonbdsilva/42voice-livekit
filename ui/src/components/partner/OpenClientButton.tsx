"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { startActAs } from "@/lib/actAs";
import { useAuth } from "@/lib/auth";
import { partnerApi } from "@/lib/partnerApi";

/** Starts (audited) act-as for a client, then opens their account. */
export function OpenClientButton({ orgId, disabled }: { orgId: number; disabled?: boolean }) {
    const { getAccessToken } = useAuth();
    const router = useRouter();
    const [busy, setBusy] = useState(false);
    return (
        <Button
            size="sm"
            disabled={busy || disabled}
            onClick={async () => {
                setBusy(true);
                try {
                    const r = await partnerApi.startActAs(getAccessToken, orgId);
                    startActAs({ orgId: r.client_org_id, name: r.display_name });
                    router.push("/workflow");
                } catch (e) {
                    toast.error(e instanceof Error ? e.message : "Could not open client");
                    setBusy(false);
                }
            }}
        >
            Open
        </Button>
    );
}
