"use client";

import { DashboardFrame } from "@/components/dashboard/DashboardFrame";
import { OverviewDashboard } from "@/components/dashboard/OverviewDashboards";

export default function OverviewPage() {
    // The server returns the view that matches the signed-in role, so no
    // role switching happens here.
    return <DashboardFrame page="overview">{(_role, range) => <OverviewDashboard range={range} />}</DashboardFrame>;
}
