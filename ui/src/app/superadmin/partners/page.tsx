"use client";

import { Ban, CircleCheck, Edit, Eye, Loader2, Mail,Plus, RefreshCw, Search, Trash2, UserCheck } from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import {
    createPartnerApiV1SuperuserPartnersPost,
    deletePartnerApiV1SuperuserPartnersPartnerIdDelete,
    listPartnersApiV1SuperuserPartnersGet,
    setPartnerStatusApiV1SuperuserPartnersPartnerIdStatusPut,
    updatePartnerApiV1SuperuserPartnersPartnerIdPut,
} from "@/client/sdk.gen";
import type { PartnerResponse } from "@/client/types.gen";
import { ActiveBadge, ToggleStatusDialog } from "@/components/admin/AccountStatus";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { detailFromError } from "@/lib/apiError";
import { useAuth } from "@/lib/auth";

const BTN =
    "h-8 rounded-sm text-xs font-medium border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-100 dark:hover:bg-zinc-800 flex items-center gap-1.5";

const ICON_BTN = `${BTN} w-8 px-0 justify-center`;

export default function SuperadminPartnersPage() {
    const router = useRouter();
    const { user, getAccessToken, loading: authLoading } = useAuth();

    const [partners, setPartners] = useState<PartnerResponse[]>([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [searchQuery, setSearchQuery] = useState("");
    const [dialogOpen, setDialogOpen] = useState(false);
    const [submitting, setSubmitting] = useState(false);

    // Edit modal state
    const [editingPartner, setEditingPartner] = useState<PartnerResponse | null>(null);
    const [editAdminFirstName, setEditAdminFirstName] = useState("");
    const [editAdminLastName, setEditAdminLastName] = useState("");
    const [editAdminEmail, setEditAdminEmail] = useState("");

    // Delete modal state
    const [deletingPartner, setDeletingPartner] = useState<PartnerResponse | null>(null);

    // Disable / enable modal state
    const [statusPartner, setStatusPartner] = useState<PartnerResponse | null>(null);

    // Create Form state
    const [name, setName] = useState("");
    const [email, setEmail] = useState("");
    const [adminFirstName, setAdminFirstName] = useState("");
    const [adminLastName, setAdminLastName] = useState("");

    const fetchPartners = useCallback(async () => {
        if (authLoading || !user) return;
        setLoading(true);
        setError(null);
        try {
            const token = await getAccessToken();
            const res = await listPartnersApiV1SuperuserPartnersGet({
                headers: { Authorization: `Bearer ${token}` },
            });

            if (res.error) {
                const errMsg = detailFromError(res.error, "Failed to load partner organizations");
                setError(errMsg);
                toast.error(errMsg);
                return;
            }

            setPartners(res.data ?? []);
        } catch (err) {
            const errMsg = detailFromError(err, "Network error loading partner organizations");
            setError(errMsg);
            toast.error(errMsg);
        } finally {
            setLoading(false);
        }
    }, [authLoading, user, getAccessToken]);

    useEffect(() => {
        fetchPartners();
    }, [fetchPartners]);

    const handleCreatePartner = async (e: React.FormEvent) => {
        e.preventDefault();
        setSubmitting(true);
        setError(null);

        try {
            const token = await getAccessToken();
            const res = await createPartnerApiV1SuperuserPartnersPost({
                headers: { Authorization: `Bearer ${token}` },
                body: {
                    name,
                    email,
                    admin_first_name: adminFirstName || undefined,
                    admin_last_name: adminLastName || undefined,
                    admin_name: `${adminFirstName} ${adminLastName}`.trim() || undefined,
                },
            });

            if (res.error) {
                const errMsg = detailFromError(res.error, "Failed to create partner organization");
                setError(errMsg);
                toast.error(errMsg);
                return;
            }

            toast.success(`Partner '${name}' created! Login credentials sent to ${email}.`);
            setDialogOpen(false);
            setName("");
            setEmail("");
            setAdminFirstName("");
            setAdminLastName("");
            await fetchPartners();
        } catch (err) {
            const errMsg = detailFromError(err, "Error creating partner organization");
            setError(errMsg);
            toast.error(errMsg);
        } finally {
            setSubmitting(false);
        }
    };

    const handleUpdatePartner = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!editingPartner) return;
        setSubmitting(true);

        try {
            const token = await getAccessToken();
            const res = await updatePartnerApiV1SuperuserPartnersPartnerIdPut({
                path: { partner_id: editingPartner.id },
                headers: { Authorization: `Bearer ${token}` },
                body: {
                    admin_first_name: editAdminFirstName || undefined,
                    admin_last_name: editAdminLastName || undefined,
                    admin_name: `${editAdminFirstName} ${editAdminLastName}`.trim() || undefined,
                    admin_email: editAdminEmail || undefined,
                },
            });

            if (res.error) {
                const errMsg = detailFromError(res.error, "Failed to update partner details");
                toast.error(errMsg);
                return;
            }

            toast.success(`Partner #${editingPartner.id} updated successfully!`);
            setEditingPartner(null);
            await fetchPartners();
        } catch (err) {
            const errMsg = detailFromError(err, "Error updating partner organization");
            toast.error(errMsg);
        } finally {
            setSubmitting(false);
        }
    };

    const handleToggleStatus = async () => {
        if (!statusPartner) return;
        const enable = statusPartner.is_active === false;
        setSubmitting(true);
        try {
            const token = await getAccessToken();
            const res = await setPartnerStatusApiV1SuperuserPartnersPartnerIdStatusPut({
                path: { partner_id: statusPartner.id },
                headers: { Authorization: `Bearer ${token}` },
                body: { is_active: enable },
            });
            if (res.error) {
                toast.error(detailFromError(res.error, "Failed to update partner status"));
                return;
            }
            toast.success(`Partner #${statusPartner.id} ${enable ? "enabled" : "disabled"}.`);
            setStatusPartner(null);
            await fetchPartners();
        } catch (err) {
            toast.error(detailFromError(err, "Error updating partner status"));
        } finally {
            setSubmitting(false);
        }
    };

    const handleDeletePartner = async () => {
        if (!deletingPartner) return;
        setSubmitting(true);

        try {
            const token = await getAccessToken();
            const res = await deletePartnerApiV1SuperuserPartnersPartnerIdDelete({
                path: { partner_id: deletingPartner.id },
                headers: { Authorization: `Bearer ${token}` },
            });

            if (res.error) {
                const errMsg = detailFromError(res.error, "Failed to delete partner organization");
                toast.error(errMsg);
                return;
            }

            toast.success(`Partner #${deletingPartner.id} deleted successfully!`);
            setDeletingPartner(null);
            await fetchPartners();
        } catch (err) {
            const errMsg = detailFromError(err, "Error deleting partner organization");
            toast.error(errMsg);
        } finally {
            setSubmitting(false);
        }
    };

    const filteredPartners = partners.filter((p) => {
        const query = searchQuery.toLowerCase();
        return (
            p.name.toLowerCase().includes(query) ||
            (p.admin_email || "").toLowerCase().includes(query) ||
            (p.admin_name || "").toLowerCase().includes(query) ||
            p.provider_id.toLowerCase().includes(query) ||
            p.id.toString().includes(query)
        );
    });

    const isSuperAdmin = Boolean((user as any)?.is_superuser || (user as any)?.role === "superadmin");

    return (
        <main className="container mx-auto px-4 py-8">
            <div className="flex justify-between items-center mb-6">
                <div>
                    <h1 className="text-2xl font-bold">{isSuperAdmin ? "Partner Organizations" : "My Partner Organization"}</h1>
                    <p className="text-sm text-muted-foreground">
                        {isSuperAdmin
                            ? "Create, search, view, edit, and manage platform Partner Organizations"
                            : "View and manage your Partner Organization details and clients"}
                    </p>
                </div>
                <div className="flex items-center gap-2">
                    <div className="relative w-56">
                        <Search className="absolute left-2.5 top-2 h-4 w-4 text-muted-foreground" />
                        <Input
                            type="search"
                            placeholder="Search partners..."
                            value={searchQuery}
                            onChange={(e) => setSearchQuery(e.target.value)}
                            className="pl-9 text-sm h-8 rounded-sm"
                        />
                    </div>
                    <Button variant="outline" size="sm" onClick={fetchPartners} disabled={loading} className={BTN}>
                        <RefreshCw className={`h-4 w-4 mr-2 ${loading ? "animate-spin" : ""}`} />
                        Refresh
                    </Button>

                    {isSuperAdmin && (
                        <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
                            <DialogTrigger asChild>
                                <Button size="sm" className="h-8 rounded-sm text-xs font-medium">
                                    <Plus className="h-4 w-4 mr-2" />
                                    Create Partner
                                </Button>
                            </DialogTrigger>
                            <DialogContent>
                            <DialogHeader>
                                <DialogTitle>Create New Partner Organization</DialogTitle>
                                <DialogDescription>
                                    Creates a new Partner Organization and registers its initial Partner Admin user.
                                </DialogDescription>
                            </DialogHeader>
                            <form onSubmit={handleCreatePartner} className="space-y-4 py-2">
                                <div className="space-y-2">
                                    <Label htmlFor="orgName">Partner Organization Name *</Label>
                                    <Input
                                        id="orgName"
                                        value={name}
                                        onChange={(e) => setName(e.target.value)}
                                        placeholder="e.g. Acme Corp Partner"
                                        required
                                    />
                                </div>
                                <div className="space-y-2">
                                    <Label htmlFor="adminEmail">Partner Admin Email *</Label>
                                    <Input
                                        id="adminEmail"
                                        type="email"
                                        value={email}
                                        onChange={(e) => setEmail(e.target.value)}
                                        placeholder="partner@example.com"
                                        required
                                    />
                                </div>
                                <div className="rounded-md border border-blue-200/80 bg-blue-50/60 p-3 text-xs text-blue-900 dark:border-blue-900/60 dark:bg-blue-950/20 dark:text-blue-200 flex items-start gap-2.5">
                                    <Mail className="h-4 w-4 text-blue-600 dark:text-blue-400 mt-0.5 shrink-0" />
                                    <div>
                                        <span className="font-semibold">Auto-Generated Credentials</span>
                                        <p className="mt-0.5 text-blue-700 dark:text-blue-300">
                                            A secure temporary password will be automatically generated and emailed to the partner admin. They will be required to change their password upon their initial login.
                                        </p>
                                    </div>
                                </div>
                                <div className="grid grid-cols-2 gap-4">
                                    <div className="space-y-2">
                                        <Label htmlFor="adminFirstName">First Name</Label>
                                        <Input
                                            id="adminFirstName"
                                            value={adminFirstName}
                                            onChange={(e) => setAdminFirstName(e.target.value)}
                                            placeholder="John"
                                        />
                                    </div>
                                    <div className="space-y-2">
                                        <Label htmlFor="adminLastName">Last Name</Label>
                                        <Input
                                            id="adminLastName"
                                            value={adminLastName}
                                            onChange={(e) => setAdminLastName(e.target.value)}
                                            placeholder="Partner"
                                        />
                                    </div>
                                </div>

                                {error && (
                                    <div className="bg-red-50 text-red-600 text-sm p-3 rounded-md border border-red-200">
                                        {error}
                                    </div>
                                )}

                                <DialogFooter>
                                    <Button type="button" variant="ghost" onClick={() => setDialogOpen(false)}>
                                        Cancel
                                    </Button>
                                    <Button type="submit" disabled={submitting}>
                                        {submitting ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : null}
                                        Create Partner
                                    </Button>
                                </DialogFooter>
                            </form>
                        </DialogContent>
                    </Dialog>
                    )}
                </div>
            </div>

            {error && !dialogOpen && (
                <div className="mb-4 bg-red-50 text-red-600 text-sm p-4 rounded-md border border-red-200">
                    {error}
                </div>
            )}

            <Card className="overflow-hidden">
                <CardContent className="p-0">
                    {loading ? (
                        <div className="flex justify-center p-8">
                            <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
                        </div>
                    ) : filteredPartners.length === 0 ? (
                        <div className="text-center p-8 text-muted-foreground">
                            {searchQuery ? "No matching Partner Organizations found." : "No Partner Organizations found. Click '+ Create Partner' to add one."}
                        </div>
                    ) : (
                        <Table>
                            <TableHeader>
                                <TableRow>
                                    <TableHead className="font-semibold">ID</TableHead>
                                    <TableHead className="font-semibold">Partner Name</TableHead>
                                    <TableHead className="font-semibold">Admin Email</TableHead>
                                    <TableHead className="font-semibold text-center">Total Clients</TableHead>
                                    <TableHead className="font-semibold">Status</TableHead>
                                    <TableHead className="font-semibold">Created At</TableHead>
                                    <TableHead className="font-semibold text-right">Actions</TableHead>
                                </TableRow>
                            </TableHeader>
                            <TableBody>
                                {filteredPartners.map((partner) => (
                                    <TableRow
                                        key={partner.id}
                                        className="cursor-pointer transition-colors"
                                        onClick={() => router.push(`/superadmin/partners/${partner.id}`)}
                                    >
                                        <TableCell className="font-mono text-xs text-muted-foreground">#{partner.id}</TableCell>
                                        <TableCell>
                                            <div className="flex items-center gap-2">
                                                <span className="font-semibold text-sm text-foreground">{partner.name}</span>
                                                {(partner.is_superuser || partner.id === 1) && (
                                                    <span className="inline-flex items-center px-2 py-0.5 rounded text-xs font-semibold bg-purple-500/10 text-purple-400 border border-purple-500/20">
                                                        Superuser Partner
                                                    </span>
                                                )}
                                            </div>
                                            <div className="text-xs text-muted-foreground font-mono">
                                                {partner.provider_id}
                                            </div>
                                        </TableCell>
                                        <TableCell>
                                            <div className="text-sm font-medium">{partner.admin_email || "N/A"}</div>
                                            {(partner.admin_first_name || partner.admin_last_name || partner.admin_name) && (
                                                <div className="text-xs text-muted-foreground">
                                                    {partner.admin_first_name || partner.admin_last_name
                                                        ? `${partner.admin_first_name || ""} ${partner.admin_last_name || ""}`.trim()
                                                        : partner.admin_name}
                                                </div>
                                            )}
                                        </TableCell>
                                        <TableCell className="text-center">
                                            <span className="inline-flex items-center justify-center min-w-[2rem] px-2 py-0.5 text-xs font-mono font-medium bg-zinc-100 dark:bg-zinc-800/80 text-zinc-900 dark:text-zinc-100 rounded-sm border border-zinc-200 dark:border-zinc-700">
                                                <UserCheck className="h-3 w-3 mr-1" />
                                                {partner.user_count}
                                            </span>
                                        </TableCell>
                                        <TableCell>
                                            <ActiveBadge active={partner.is_active !== false} />
                                        </TableCell>
                                        <TableCell className="text-muted-foreground text-xs font-mono">
                                            {new Date(partner.created_at).toLocaleDateString()}
                                        </TableCell>
                                        <TableCell className="text-right" onClick={(e) => e.stopPropagation()}>
                                            <div className="flex justify-end gap-1.5">
                                                <Button
                                                    variant="outline"
                                                    size="sm"
                                                    title="View"
                                                    aria-label="View"
                                                    className={ICON_BTN}
                                                    onClick={() => router.push(`/superadmin/partners/${partner.id}`)}
                                                >
                                                    <Eye size={14} />
                                                </Button>
                                                <Button
                                                    variant="outline"
                                                    size="sm"
                                                    title="Edit"
                                                    aria-label="Edit"
                                                    className={ICON_BTN}
                                                    onClick={() => {
                                                        setEditingPartner(partner);
                                                        setEditAdminFirstName(partner.admin_first_name || "");
                                                        setEditAdminLastName(partner.admin_last_name || "");
                                                        setEditAdminEmail(partner.admin_email || "");
                                                    }}
                                                >
                                                    <Edit size={14} />
                                                </Button>
                                                {(() => {
                                                    const locked = partner.is_superuser || partner.id === 1;
                                                    const disabled = partner.is_active === false;
                                                    return (
                                                        <>
                                                            <Button
                                                                variant="outline"
                                                                size="sm"
                                                                disabled={locked}
                                                                title={
                                                                    locked
                                                                        ? "Superuser partner cannot be disabled"
                                                                        : disabled
                                                                        ? "Enable partner"
                                                                        : "Disable partner"
                                                                }
                                                                aria-label={disabled ? "Enable partner" : "Disable partner"}
                                                                className={`${ICON_BTN} ${
                                                                    locked
                                                                        ? "opacity-30 cursor-not-allowed text-muted-foreground"
                                                                        : disabled
                                                                        ? "text-emerald-600 hover:text-emerald-700"
                                                                        : "text-amber-600 hover:text-amber-700"
                                                                }`}
                                                                onClick={() => setStatusPartner(partner)}
                                                            >
                                                                {disabled ? <CircleCheck size={14} /> : <Ban size={14} />}
                                                            </Button>
                                                            {/* Permanent delete is only offered once the partner is disabled. */}
                                                            {disabled && !locked && (
                                                                <Button
                                                                    variant="outline"
                                                                    size="sm"
                                                                    title="Delete permanently"
                                                                    aria-label="Delete permanently"
                                                                    className={`${ICON_BTN} text-red-600 hover:text-red-700`}
                                                                    onClick={() => setDeletingPartner(partner)}
                                                                >
                                                                    <Trash2 size={14} />
                                                                </Button>
                                                            )}
                                                        </>
                                                    );
                                                })()}
                                            </div>
                                        </TableCell>
                                    </TableRow>
                                ))}
                            </TableBody>
                        </Table>
                    )}
                </CardContent>
            </Card>

            {/* Edit Partner Modal */}
            <Dialog open={!!editingPartner} onOpenChange={(open) => !open && setEditingPartner(null)}>
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle>Edit Partner Organization</DialogTitle>
                        <DialogDescription>
                            Update partner admin details for Partner #{editingPartner?.id}
                        </DialogDescription>
                    </DialogHeader>

                    <form onSubmit={handleUpdatePartner} className="space-y-4 py-2">
                        <div className="space-y-2">
                            <Label htmlFor="editAdminEmail">Partner Admin Email</Label>
                            <Input
                                id="editAdminEmail"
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
                            <Button type="button" variant="ghost" onClick={() => setEditingPartner(null)}>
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

            {/* Disable / Enable confirmation */}
            <ToggleStatusDialog
                open={!!statusPartner}
                onOpenChange={(open) => !open && setStatusPartner(null)}
                kind="partner"
                name={statusPartner?.name ?? ""}
                isActive={statusPartner?.is_active !== false}
                busy={submitting}
                onConfirm={handleToggleStatus}
            />

            {/* Permanent delete (disabled partners only) */}
            <Dialog open={!!deletingPartner} onOpenChange={(open) => !open && setDeletingPartner(null)}>
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle className="text-red-600">Delete Partner Permanently</DialogTitle>
                        <DialogDescription>
                            Delete Partner Organization #{deletingPartner?.id} ({deletingPartner?.name}) permanently? Its agents, call history, campaigns, phone numbers and all of its users are removed. This cannot be undone.
                        </DialogDescription>
                    </DialogHeader>

                    <DialogFooter>
                        <Button variant="ghost" onClick={() => setDeletingPartner(null)}>
                            Cancel
                        </Button>
                        <Button variant="destructive" onClick={handleDeletePartner} disabled={submitting}>
                            {submitting ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : null}
                            Delete Permanently
                        </Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>
        </main>
    );
}
