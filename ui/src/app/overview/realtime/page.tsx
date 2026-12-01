"use client";

import { ClientRealtime } from "@/components/dashboard/ClientViews";
import { DashboardFrame } from "@/components/dashboard/DashboardFrame";
import { PartnerRealtime } from "@/components/dashboard/PartnerViews";
import { SuperAdminRealtime } from "@/components/dashboard/SuperAdminViews";

export default function RealtimeUsagePage() {
    return (
        <DashboardFrame page="realtime">
            {(role) =>
                role === "superadmin" ? <SuperAdminRealtime /> : role === "partner" ? <PartnerRealtime /> : <ClientRealtime />
            }
        </DashboardFrame>
    );
}
