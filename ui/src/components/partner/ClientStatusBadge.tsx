import { Badge } from "@/components/ui/badge";
import type { ClientBillingStatus } from "@/lib/partnerApi";

const LABEL: Record<ClientBillingStatus, string> = {
    trialing: "Trial",
    active: "Active",
    past_due: "Past due",
    read_only: "Read-only",
};

export function ClientStatusBadge({ status }: { status: ClientBillingStatus }) {
    const variant = status === "active" ? "success" : status === "read_only" ? "destructive" : "secondary";
    return <Badge variant={variant}>{LABEL[status] ?? status}</Badge>;
}
