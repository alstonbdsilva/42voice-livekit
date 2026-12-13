"use client";

import { AlertCircle, ArrowLeft, Ban, Building2, CircleCheck, Edit, Eye, KeyRound, Loader2, Mail,Plus, RefreshCw, Search, Trash2, UserCog, Users } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { use,useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import { PartnerCommissionCard } from "@/app/superadmin/commission/PartnerCommissionCard";
import {
    createNormalUserBySuperadminApiV1SuperuserUsersPost,
    deletePartnerApiV1SuperuserPartnersPartnerIdDelete,
    getPartnerDetailApiV1SuperuserPartnersPartnerIdGet,
    getPartnerOverviewApiV1SuperuserPartnersPartnerIdOverviewGet,
    setPartnerStatusApiV1SuperuserPartnersPartnerIdStatusPut,
    updatePartnerApiV1SuperuserPartnersPartnerIdPut,
} from "@/client/sdk.gen";
import type { PartnerOverviewResponse, PartnerResponse, UserDetailResponse } from "@/client/types.gen";
import { ActiveBadge, ToggleStatusDialog } from "@/components/admin/AccountStatus";
import { ChangePasswordDialog } from "@/components/admin/ChangePasswordDialog";
import { PartnerChangeDialog } from "@/components/admin/PartnerChangeDialog";
import { PartnerActivityTabs, PartnerStatsGrid } from "@/components/admin/PartnerOverview";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { detailFromError } from "@/lib/apiError";
import { useAuth } from "@/lib/auth";

export default function PartnerDetailPage({ params }: { params: Promise<{ id: string }> }) {
    const resolvedParams = use(params);
    const partnerId = parseInt(resolvedParams.id, 10);
    const router = useRouter();
    const { user, getAccessToken, loading: authLoading } = useAuth();

    const [partner, setPartner] = useState<PartnerResponse | null>(null);
    const [clients, setClients] = useState<UserDetailResponse[]>([]);
    const [overview, setOverview] = useState<PartnerOverviewResponse | null>(null);
    const [overviewError, setOverviewError] = useState<string | null>(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [searchQuery, setSearchQuery] = useState("");

    // Create Client Modal State
    const [createClientOpen, setCreateClientOpen] = useState(false);
    const [clientEmail, setClientEmail] = useState("");
    const [clientFirstName, setClientFirstName] = useState("");
    const [clientLastName, setClientLastName] = useState("");
    const [submitting, setSubmitting] = useState(false);

    // Edit Partner Modal State
    const [editingPartner, setEditingPartner] = useState(false);
    const [editAdminFirstName, setEditAdminFirstName] = useState("");
    const [editAdminLastName, setEditAdminLastName] = useState("");
    const [editAdminEmail, setEditAdminEmail] = useState("");

    // Delete Partner Modal State
    const [deletingPartner, setDeletingPartner] = useState(false);

    // Disable / Enable Partner Modal State
    const [togglingStatus, setTogglingStatus] = useState(false);

    // Change the partner admin's password
    const [changingAdminPassword, setChangingAdminPassword] = useState(false);

    // Demote the partner admin back to a client (super admin only)
    const [demoting, setDemoting] = useState(false);
    const isSuperAdmin = Boolean((user as { is_superuser?: boolean } | null)?.is_superuser);

    // Selected Client Details Modal State
    const [selectedClientDetails, setSelectedClientDetails] = useState<UserDetailResponse | null>(null);

    const fetchPartnerDetails = useCallback(async () => {
        if (authLoading || !user || isNaN(partnerId)) return;
        setLoading(true);
        setError(null);

        try {
            const token = await getAccessToken();
            const res = await getPartnerDetailApiV1SuperuserPartnersPartnerIdGet({
                path: { partner_id: partnerId },
                headers: { Authorization: `Bearer ${token}` },
            });

            if (res.error || !res.data) {
                const errMsg = detailFromError(res.error, `Failed to load Partner #${partnerId}`);
                setError(errMsg);
                toast.error(errMsg);
                return;
            }

            setPartner(res.data.partner);
            setClients(res.data.clients);
            setEditAdminFirstName(res.data.partner.admin_first_name || "");
            setEditAdminLastName(res.data.partner.admin_last_name || "");
            setEditAdminEmail(res.data.partner.admin_email || "");

            // Agents, calls, campaigns, numbers and usage. Best effort: the page still
            // works (details + clients) if this part cannot be loaded.
            try {
                const ov = await getPartnerOverviewApiV1SuperuserPartnersPartnerIdOverviewGet({
                    path: { partner_id: partnerId },
                    headers: { Authorization: `Bearer ${token}` },
                });
                if (ov.error || !ov.data) {
                    setOverview(null);
                    setOverviewError(detailFromError(ov.error, "Could not load agents and activity"));
                } else {
                    setOverview(ov.data);
                    setOverviewError(null);
                }
            } catch (ovErr) {
                setOverview(null);
                setOverviewError(detailFromError(ovErr, "Could not load agents and activity"));
            }
        } catch (err) {
            const errMsg = detailFromError(err, "Network error loading partner details");
            setError(errMsg);
            toast.error(errMsg);
        } finally {
            setLoading(false);
        }
    }, [authLoading, user, partnerId, getAccessToken]);

    useEffect(() => {
        fetchPartnerDetails();
    }, [fetchPartnerDetails]);

    const handleCreateClient = async (e: React.FormEvent) => {
        e.preventDefault();
        setSubmitting(true);

        try {
            const token = await getAccessToken();
            const res = await createNormalUserBySuperadminApiV1SuperuserUsersPost({
                headers: { Authorization: `Bearer ${token}` },
                body: {
                    email: clientEmail,
                    first_name: clientFirstName || undefined,
                    last_name: clientLastName || undefined,
                    name: `${clientFirstName} ${clientLastName}`.trim() || undefined,
                    partner_organization_id: partnerId,
                },
            });

            if (res.error) {
                const errMsg = detailFromError(res.error, "Failed to create client");
                toast.error(errMsg);
                return;
            }

            toast.success(`Client '${clientEmail}' added! Credentials sent to email.`);
            setCreateClientOpen(false);
            setClientEmail("");
            setClientFirstName("");
            setClientLastName("");
            await fetchPartnerDetails();
        } catch (err) {
            const errMsg = detailFromError(err, "Error creating client");
            toast.error(errMsg);
        } finally {
            setSubmitting(false);
        }
    };

    const handleUpdatePartner = async (e: React.FormEvent) => {
        e.preventDefault();
        setSubmitting(true);

        try {
            const token = await getAccessToken();
            const res = await updatePartnerApiV1SuperuserPartnersPartnerIdPut({
                path: { partner_id: partnerId },
                headers: { Authorization: `Bearer ${token}` },
                body: {
                    admin_first_name: editAdminFirstName || undefined,
                    admin_last_name: editAdminLastName || undefined,
                    admin_name: `${editAdminFirstName} ${editAdminLastName}`.trim() || undefined,
                    admin_email: editAdminEmail || undefined,
                },
            });

            if (res.error) {
                const errMsg = detailFromError(res.error, "Failed to update partner");
                toast.error(errMsg);
                return;
            }

            toast.success("Partner details updated!");
            setEditingPartner(false);
            await fetchPartnerDetails();
        } catch (err) {
            const errMsg = detailFromError(err, "Error updating partner");
            toast.error(errMsg);
        } finally {
            setSubmitting(false);
        }
    };

    const handleToggleStatus = async () => {
        if (!partner) return;
        const enable = partner.is_active === false;
        setSubmitting(true);
        try {
            const token = await getAccessToken();
            const res = await setPartnerStatusApiV1SuperuserPartnersPartnerIdStatusPut({
                path: { partner_id: partnerId },
                headers: { Authorization: `Bearer ${token}` },
                body: { is_active: enable },
            });
            if (res.error) {
                toast.error(detailFromError(res.error, "Failed to update partner status"));
                return;
            }
            toast.success(`Partner #${partnerId} ${enable ? "enabled" : "disabled"}.`);
            setTogglingStatus(false);
            await fetchPartnerDetails();
        } catch (err) {
            toast.error(detailFromError(err, "Error updating partner status"));
        } finally {
            setSubmitting(false);
        }
    };

    const handleDeletePartner = async () => {
        setSubmitting(true);

        try {
            const token = await getAccessToken();
            const res = await deletePartnerApiV1SuperuserPartnersPartnerIdDelete({
                path: { partner_id: partnerId },
                headers: { Authorization: `Bearer ${token}` },
            });

            if (res.error) {
                const errMsg = detailFromError(res.error, "Failed to delete partner");
                toast.error(errMsg);
                return;
            }

            toast.success(`Partner #${partnerId} deleted successfully!`);
            router.push("/superadmin/partners");
        } catch (err) {
            const errMsg = detailFromError(err, "Error deleting partner");
            toast.error(errMsg);
        } finally {
            setSubmitting(false);
        }
    };

    // Agents and calls per user, for the clients table.
    const usageByUser = new Map((overview?.client_usage ?? []).map((u) => [u.user_id, u]));

    const filteredClients = clients.filter((c) => {
        const query = searchQuery.toLowerCase();
        return (
            (c.email || "").toLowerCase().includes(query) ||
            c.provider_id.toLowerCase().includes(query) ||
            c.id.toString().includes(query)
        );
    });

    if (loading) {
        return (
            <main className="container mx-auto p-6 flex justify-center items-center min-h-[400px]">
                <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
            </main>
        );
    }

    if (error || !partner) {
        return (
            <main className="container mx-auto p-6 max-w-4xl space-y-4">
                <Link href="/superadmin/partners" className="inline-flex items-center text-sm text-muted-foreground hover:text-foreground">
                    <ArrowLeft className="h-4 w-4 mr-1" /> Back to Partners
                </Link>
                <div className="bg-red-50 border border-red-200 text-red-600 p-4 rounded-md text-sm">
                    {error || "Partner Organization not found"}
                </div>
            </main>
        );
    }

    return (
        <main className="container mx-auto p-6 space-y-6 max-w-6xl">
            {/* Navigation Header */}
            <div className="space-y-2">
                <Link href="/superadmin/partners" className="inline-flex items-center text-sm text-muted-foreground hover:text-foreground">
                    <ArrowLeft className="h-4 w-4 mr-1.5" /> Back to Partner Organizations
                </Link>

                <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
                    <div>
                        <h1 className="text-3xl font-bold flex items-center gap-2">
                            <Building2 className="h-7 w-7 text-zinc-700 dark:text-zinc-300" />
                            {partner.name}
                            {(partner.is_superuser || partner.id === 1) && (
                                <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-semibold bg-purple-500/10 text-purple-400 border border-purple-500/20">
                                    Superuser Partner
                                </span>
                            )}
                            <ActiveBadge active={partner.is_active !== false} />
                        </h1>
                        <p className="text-sm text-muted-foreground font-mono">
                            Provider ID: {partner.provider_id} (Org #{partner.id})
                        </p>
                    </div>

                    <div className="flex gap-2">
                        <Button variant="outline" size="sm" onClick={fetchPartnerDetails}>
                            <RefreshCw className="h-4 w-4 mr-2" /> Refresh
                        </Button>

                        <Button variant="outline" size="sm" onClick={() => setEditingPartner(true)}>
                            <Edit className="h-4 w-4 mr-2" /> Edit Partner
                        </Button>

                        {partner.admin_user_id && partner.admin_email && partner.admin_user_id !== (user as { id?: number } | null)?.id && (
                            <Button variant="outline" size="sm" onClick={() => setChangingAdminPassword(true)}>
                                <KeyRound className="h-4 w-4 mr-2" /> Change Admin Password
                            </Button>
                        )}

                        {isSuperAdmin && partner.admin_user_id && !partner.is_superuser && partner.id !== 1 &&
                            partner.admin_user_id !== (user as { id?: number } | null)?.id && (
                            <Button variant="outline" size="sm" onClick={() => setDemoting(true)}>
                                <UserCog className="h-4 w-4 mr-2" /> Demote to client
                            </Button>
                        )}

                        <Button
                            variant="outline"
                            size="sm"
                            disabled={partner.is_superuser || partner.id === 1}
                            title={partner.is_superuser || partner.id === 1 ? "Superuser partner cannot be disabled" : undefined}
                            className={
                                partner.is_superuser || partner.id === 1
                                    ? "opacity-30 cursor-not-allowed"
                                    : partner.is_active === false
                                    ? "text-emerald-600 hover:text-emerald-700"
                                    : "text-amber-600 hover:text-amber-700"
                            }
                            onClick={() => setTogglingStatus(true)}
                        >
                            {partner.is_active === false ? (
                                <><CircleCheck className="h-4 w-4 mr-2" /> Enable Partner</>
                            ) : (
                                <><Ban className="h-4 w-4 mr-2" /> Disable Partner</>
                            )}
                        </Button>

                        {/* Permanent delete is only offered once the partner is disabled. */}
                        {partner.is_active === false && !(partner.is_superuser || partner.id === 1) && (
                            <Button
                                variant="destructive"
                                size="sm"
                                title="Delete permanently"
                                onClick={() => setDeletingPartner(true)}
                            >
                                <Trash2 className="h-4 w-4 mr-2" /> Delete Permanently
                            </Button>
                        )}
                    </div>
                </div>
            </div>

            {/* Partner Details Overview Cards */}
            <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
                <Card>
                    <CardHeader className="pb-2">
                        <CardDescription className="text-xs">Partner Admin Email</CardDescription>
                        <CardTitle className="text-base font-semibold truncate">
                            {partner.admin_email || "N/A"}
                        </CardTitle>
                    </CardHeader>
                </Card>
                <Card>
                    <CardHeader className="pb-2">
                        <CardDescription className="text-xs">Partner Admin Name</CardDescription>
                        <CardTitle className="text-base font-semibold truncate">
                            {partner.admin_name || "N/A"}
                        </CardTitle>
                    </CardHeader>
                </Card>
                <Card>
                    <CardHeader className="pb-2">
                        <CardDescription className="text-xs">Total Clients</CardDescription>
                        <CardTitle className="text-2xl font-bold text-blue-600 dark:text-blue-400">
                            {clients.length}
                        </CardTitle>
                    </CardHeader>
                </Card>
                <Card>
                    <CardHeader className="pb-2">
                        <CardDescription className="text-xs">Created Date</CardDescription>
                        <CardTitle className="text-sm font-medium">
                            {new Date(partner.created_at).toLocaleDateString()}
                        </CardTitle>
                    </CardHeader>
                </Card>
            </div>

            {/* Usage totals: agents, calls, campaigns, numbers, talk time */}
            {overview && <PartnerStatsGrid stats={overview.stats} />}
            {overviewError && (
                <div className="rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/20 dark:text-amber-300">
                    {overviewError}
                </div>
            )}

            {isSuperAdmin && <PartnerCommissionCard partnerId={partnerId} />}

            {/* Clients Table for this Partner */}
            <Card>
                <CardHeader className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
                    <div>
                        <CardTitle className="flex items-center gap-2">
                            <Users className="h-5 w-5 text-zinc-600 dark:text-zinc-300" />
                            Clients under {partner.name} ({filteredClients.length})
                        </CardTitle>
                        <CardDescription>
                            All normal end-user clients registered under this Partner Organization.
                        </CardDescription>
                    </div>

                    <div className="flex flex-col sm:flex-row items-center gap-2 w-full sm:w-auto">
                        <div className="relative w-full sm:w-64">
                            <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                            <Input
                                type="search"
                                placeholder="Search clients..."
                                value={searchQuery}
                                onChange={(e) => setSearchQuery(e.target.value)}
                                className="pl-9 text-sm h-9"
                            />
                        </div>

                        <Dialog open={createClientOpen} onOpenChange={setCreateClientOpen}>
                            <DialogTrigger asChild>
                                <Button size="sm" className="w-full sm:w-auto whitespace-nowrap">
                                    <Plus className="h-4 w-4 mr-2" /> Add Client
                                </Button>
                            </DialogTrigger>
                            <DialogContent>
                                <DialogHeader>
                                    <DialogTitle>Add Client to {partner.name}</DialogTitle>
                                    <DialogDescription>
                                        Create a new client user attached to Partner #{partner.id}.
                                    </DialogDescription>
                                </DialogHeader>

                                <form onSubmit={handleCreateClient} className="space-y-4 py-2">
                                    <div className="space-y-2">
                                        <Label htmlFor="clientEmail">Client Email *</Label>
                                        <Input
                                            id="clientEmail"
                                            type="email"
                                            value={clientEmail}
                                            onChange={(e) => setClientEmail(e.target.value)}
                                            placeholder="client@example.com"
                                            required
                                        />
                                    </div>

                                    <div className="rounded-md border border-blue-200/80 bg-blue-50/60 p-3 text-xs text-blue-900 dark:border-blue-900/60 dark:bg-blue-950/20 dark:text-blue-200 flex items-start gap-2.5">
                                        <Mail className="h-4 w-4 text-blue-600 dark:text-blue-400 mt-0.5 shrink-0" />
                                        <div>
                                            <span className="font-semibold">Auto-Generated Credentials</span>
                                            <p className="mt-0.5 text-blue-700 dark:text-blue-300">
                                                A secure temporary password will be automatically generated and emailed to the client. They will be required to change their password upon their first login.
                                            </p>
                                        </div>
                                    </div>

                                    <div className="grid grid-cols-2 gap-4">
                                        <div className="space-y-2">
                                            <Label htmlFor="clientFirstName">First Name</Label>
                                            <Input
                                                id="clientFirstName"
                                                value={clientFirstName}
                                                onChange={(e) => setClientFirstName(e.target.value)}
                                                placeholder="First Name"
                                            />
                                        </div>
                                        <div className="space-y-2">
                                            <Label htmlFor="clientLastName">Last Name</Label>
                                            <Input
                                                id="clientLastName"
                                                value={clientLastName}
                                                onChange={(e) => setClientLastName(e.target.value)}
                                                placeholder="Last Name"
                                            />
                                        </div>
                                    </div>

                                    <div className="p-3 bg-muted/40 rounded-md border text-xs text-muted-foreground flex items-center gap-2">
                                        <AlertCircle className="h-4 w-4 shrink-0 text-blue-500" />
                                        This client will be automatically linked to <strong>{partner.name}</strong> (ID: {partner.id}).
                                    </div>

                                    <DialogFooter>
                                        <Button type="button" variant="ghost" onClick={() => setCreateClientOpen(false)}>
                                            Cancel
                                        </Button>
                                        <Button type="submit" disabled={submitting}>
                                            {submitting ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : null}
                                            Create Client
                                        </Button>
                                    </DialogFooter>
                                </form>
                            </DialogContent>
                        </Dialog>
                    </div>
                </CardHeader>
                <CardContent>
                    {filteredClients.length === 0 ? (
                        <div className="text-center py-8 text-muted-foreground">
                            {searchQuery
                                ? "No matching clients found."
                                : `No clients registered under ${partner.name}. Click "+ Add Client" to create one.`}
                        </div>
                    ) : (
                        <Table>
                            <TableHeader>
                                <TableRow>
                                    <TableHead>User ID</TableHead>
                                    <TableHead>Email / Provider ID</TableHead>
                                    <TableHead>Role</TableHead>
                                    <TableHead>Status</TableHead>
                                    {overview && <TableHead>Agents</TableHead>}
                                    {overview && <TableHead>Calls</TableHead>}
                                    <TableHead>Created At</TableHead>
                                    <TableHead className="text-right">Actions</TableHead>
                                </TableRow>
                            </TableHeader>
                            <TableBody>
                                {filteredClients.map((client) => (
                                    <TableRow key={client.id}>
                                        <TableCell className="font-mono">{client.id}</TableCell>
                                        <TableCell>
                                            <div className="font-medium">{client.email || "No Email"}</div>
                                            {(client.first_name || client.last_name || client.name) && (
                                                <div className="text-xs text-muted-foreground">
                                                    {client.first_name || client.last_name
                                                        ? `${client.first_name || ""} ${client.last_name || ""}`.trim()
                                                        : client.name}
                                                </div>
                                            )}
                                            <div className="text-xs text-muted-foreground font-mono">
                                                {client.provider_id}
                                            </div>
                                        </TableCell>
                                        <TableCell>
                                            <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium bg-green-100 text-green-800 dark:bg-green-900/40 dark:text-green-300">
                                                {client.role}
                                            </span>
                                        </TableCell>
                                        <TableCell>
                                            <ActiveBadge active={client.is_active !== false} />
                                        </TableCell>
                                        {overview && (
                                            <TableCell className="text-sm">{usageByUser.get(client.id)?.agents ?? 0}</TableCell>
                                        )}
                                        {overview && (
                                            <TableCell className="text-sm">{usageByUser.get(client.id)?.runs ?? 0}</TableCell>
                                        )}
                                        <TableCell className="text-sm text-muted-foreground">
                                            {new Date(client.created_at).toLocaleDateString()}
                                        </TableCell>
                                        <TableCell className="text-right">
                                            <Button
                                                variant="ghost"
                                                size="sm"
                                                onClick={() => router.push(`/superadmin/users/${client.id}`)}
                                            >
                                                <Eye className="h-4 w-4 mr-1" /> View Details
                                            </Button>
                                        </TableCell>
                                    </TableRow>
                                ))}
                            </TableBody>
                        </Table>
                    )}
                </CardContent>
            </Card>

            {/* Agents, recent calls, campaigns, phone numbers */}
            {overview && <PartnerActivityTabs overview={overview} returnTo={`/superadmin/partners/${partnerId}`} />}

            {/* Edit Partner Modal */}
            <Dialog open={editingPartner} onOpenChange={setEditingPartner}>
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle>Edit Partner Organization</DialogTitle>
                        <DialogDescription>Update admin details for {partner.name}</DialogDescription>
                    </DialogHeader>

                    <form onSubmit={handleUpdatePartner} className="space-y-4 py-2">
                        <div className="space-y-2">
                            <Label htmlFor="editEmail">Partner Admin Email</Label>
                            <Input
                                id="editEmail"
                                type="email"
                                value={editAdminEmail}
                                onChange={(e) => setEditAdminEmail(e.target.value)}
                            />
                        </div>
                        <div className="grid grid-cols-2 gap-4">
                            <div className="space-y-2">
                                <Label htmlFor="editAdminFirstName">Admin First Name</Label>
                                <Input
                                    id="editAdminFirstName"
                                    value={editAdminFirstName}
                                    onChange={(e) => setEditAdminFirstName(e.target.value)}
                                />
                            </div>
                            <div className="space-y-2">
                                <Label htmlFor="editAdminLastName">Admin Last Name</Label>
                                <Input
                                    id="editAdminLastName"
                                    value={editAdminLastName}
                                    onChange={(e) => setEditAdminLastName(e.target.value)}
                                />
                            </div>
                        </div>

                        <DialogFooter>
                            <Button type="button" variant="ghost" onClick={() => setEditingPartner(false)}>
                                Cancel
                            </Button>
                            <Button type="submit" disabled={submitting}>
                                {submitting ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : null}
                                Save Changes
                            </Button>
                        </DialogFooter>
                    </form>
                </DialogContent>
            </Dialog>

            {partner.admin_user_id && (
                <ChangePasswordDialog
                    open={changingAdminPassword}
                    onOpenChange={setChangingAdminPassword}
                    userId={partner.admin_user_id}
                    userLabel={`${partner.name} (partner admin)`}
                    userEmail={partner.admin_email}
                />
            )}

            {partner.admin_user_id && (
                <PartnerChangeDialog
                    open={demoting}
                    onOpenChange={setDemoting}
                    mode="demote"
                    userId={partner.admin_user_id}
                    userLabel={partner.admin_email || `${partner.name} (partner admin)`}
                    onChanged={fetchPartnerDetails}
                />
            )}

            {/* Disable / Enable confirmation */}
            <ToggleStatusDialog
                open={togglingStatus}
                onOpenChange={setTogglingStatus}
                kind="partner"
                name={partner.name}
                isActive={partner.is_active !== false}
                busy={submitting}
                onConfirm={handleToggleStatus}
            />

            {/* Permanent delete (disabled partners only) */}
            <Dialog open={deletingPartner} onOpenChange={setDeletingPartner}>
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle className="text-red-600">Delete Partner Permanently</DialogTitle>
                        <DialogDescription>
                            Delete Partner Organization #{partner.id} ({partner.name}) permanently? Its agents, call history, campaigns, phone numbers and all of its users are removed. This cannot be undone.
                        </DialogDescription>
                    </DialogHeader>

                    <DialogFooter>
                        <Button variant="ghost" onClick={() => setDeletingPartner(false)}>
                            Cancel
                        </Button>
                        <Button variant="destructive" onClick={handleDeletePartner} disabled={submitting}>
                            {submitting ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : null}
                            Delete Permanently
                        </Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>

            {/* View Client Details Modal */}
            <Dialog open={!!selectedClientDetails} onOpenChange={(open) => !open && setSelectedClientDetails(null)}>
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle className="flex items-center gap-2">
                            <Users className="h-5 w-5" /> Client Details
                        </DialogTitle>
                        <DialogDescription>
                            Details for client user {selectedClientDetails?.email || `ID #${selectedClientDetails?.id}`}
                        </DialogDescription>
                    </DialogHeader>

                    {selectedClientDetails && (
                        <div className="space-y-3 py-2 text-sm">
                            <div className="flex justify-between border-b pb-2">
                                <span className="font-semibold text-muted-foreground">User ID:</span>
                                <span className="font-mono">{selectedClientDetails.id}</span>
                            </div>
                            <div className="flex justify-between border-b pb-2">
                                <span className="font-semibold text-muted-foreground">Email:</span>
                                <span>{selectedClientDetails.email || "N/A"}</span>
                            </div>
                            <div className="flex justify-between border-b pb-2">
                                <span className="font-semibold text-muted-foreground">Name:</span>
                                <span>
                                    {selectedClientDetails.first_name || selectedClientDetails.last_name
                                        ? `${selectedClientDetails.first_name || ""} ${selectedClientDetails.last_name || ""}`.trim()
                                        : selectedClientDetails.name || "N/A"}
                                </span>
                            </div>
                            <div className="flex justify-between border-b pb-2">
                                <span className="font-semibold text-muted-foreground">Provider ID:</span>
                                <span className="font-mono text-xs">{selectedClientDetails.provider_id}</span>
                            </div>
                            <div className="flex justify-between border-b pb-2">
                                <span className="font-semibold text-muted-foreground">Attached Partner Org:</span>
                                <span>{partner.name} (Org #{partner.id})</span>
                            </div>
                            <div className="flex justify-between pb-2">
                                <span className="font-semibold text-muted-foreground">Created Date:</span>
                                <span>{new Date(selectedClientDetails.created_at).toLocaleString()}</span>
                            </div>
                        </div>
                    )}

                    <DialogFooter>
                        <Button variant="outline" onClick={() => setSelectedClientDetails(null)}>
                            Close
                        </Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>
        </main>
    );
}
