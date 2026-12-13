import { redirect } from "next/navigation";

// The old plans page is replaced by the Plans tab of the billing page.
export default function PlansPage() {
    redirect("/billing?tab=plans");
}
