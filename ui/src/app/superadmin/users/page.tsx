"use client";

import { AlertCircle, Ban, CircleCheck, Edit, Eye, KeyRound, Loader2, Mail,Plus, RefreshCw, Search, Trash2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import {
    createNormalUserBySuperadminApiV1SuperuserUsersPost,
    deleteUserApiV1SuperuserUsersUserIdDelete,
    listAllUsersApiV1SuperuserUsersGet,
    listPartnersApiV1SuperuserPartnersGet,
    setUserStatusApiV1SuperuserUsersUserIdStatusPut,
    updateUserApiV1SuperuserUsersUserIdPut,
} from "@/client/sdk.gen";
import type { PartnerResponse, UserDetailResponse } from "@/client/types.gen";
import { ActiveBadge, ToggleStatusDialog } from "@/components/admin/AccountStatus";
import { ChangePasswordDialog } from "@/components/admin/ChangePasswordDialog";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { detailFromError } from "@/lib/apiError";
import { useAuth } from "@/lib/auth";

const BTN =
    "h-8 rounded-sm text-xs font-medium border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-100 dark:hover:bg-zinc-800 flex items-center gap-1.5";
const ICON_BTN = `${BTN} w-8 px-0 justify-center`;

export default function SuperadminUsersPage() {
    const router = useRouter();
    const { user, getAccessToken, loading: authLoading } = useAuth();

    // Edit / delete state
    const [editingUser, setEditingUser] = useState<UserDetailResponse | null>(null);
    const [editEmail, setEditEmail] = useState("");
    const [editFirstName, setEditFirstName] = useState("");
    const [editLastName, setEditLastName] = useState("");
    const [deletingUser, setDeletingUser] = useState<UserDetailResponse | null>(null);
    const [statusUser, setStatusUser] = useState<UserDetailResponse | null>(null);
    const [passwordUser, setPasswordUser] = useState<UserDetailResponse | null>(null);

    const [users, setUsers] = useState<UserDetailResponse[]>([]);
    const [partners, setPartners] = useState<PartnerResponse[]>([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [searchQuery, setSearchQuery] = useState("");
    const [dialogOpen, setDialogOpen] = useState(false);
    const [submitting, setSubmitting] = useState(false);

    // Form state for creating Normal User
    const [email, setEmail] = useState("");
    const [firstName, setFirstName] = useState("");
    const [lastName, setLastName] = useState("");
    const [selectedPartnerId, setSelectedPartnerId] = useState<string>("");

    const fetchData = useCallback(async () => {
        if (authLoading || !user) return;
        setLoading(true);
        setError(null);
        try {
            const token = await getAccessToken();

            const [usersRes, partnersRes] = await Promise.all([
                listAllUsersApiV1SuperuserUsersGet({
                    headers: { Authorization: `Bearer ${token}` },
                }),
                listPartnersApiV1SuperuserPartnersGet({
                    headers: { Authorization: `Bearer ${token}` },
                }),
            ]);

            if (usersRes.error) {
                const errMsg = detailFromError(usersRes.error, "Failed to load system users");
                setError(errMsg);
                toast.error(errMsg);
                return;
            }

            if (partnersRes.error) {
                const errMsg = detailFromError(partnersRes.error, "Failed to load partners list");
                setError(errMsg);
                toast.error(errMsg);
                return;
            }

            setUsers(usersRes.data ?? []);
            const fetchedPartners = partnersRes.data ?? [];
            setPartners(fetchedPartners);
            if (fetchedPartners.length === 1) {
                setSelectedPartnerId(fetchedPartners[0].id.toString());
            }
        } catch (err) {
            const errMsg = detailFromError(err, "Failed to load user management data");
            setError(errMsg);
            toast.error(errMsg);
        } finally {
            setLoading(false);
        }
    }, [authLoading, user, getAccessToken]);

    useEffect(() => {
        fetchData();
    }, [fetchData]);

    const handleCreateUser = async (e: React.FormEvent) => {
        e.preventDefault();
        setError(null);

        const isPartnerAdmin = !(user as any)?.is_superuser && (user as any)?.role === "partner_admin";
        const effectivePartnerId = selectedPartnerId || (partners.length === 1 ? partners[0].id.toString() : "");

        // Strict validation: Mandatory Partner Selection for Superadmin
        if (!effectivePartnerId && !isPartnerAdmin) {
            const errMsg = "Select Partner * is mandatory. Normal users cannot exist without a Partner.";
            setError(errMsg);
            toast.error(errMsg);
            return;
        }

        setSubmitting(true);

        try {
            const token = await getAccessToken();
            const res = await createNormalUserBySuperadminApiV1SuperuserUsersPost({
                headers: { Authorization: `Bearer ${token}` },
                body: {
                    email,
                    first_name: firstName || undefined,
                    last_name: lastName || undefined,
                    name: `${firstName} ${lastName}`.trim() || undefined,
                    partner_organization_id: effectivePartnerId ? parseInt(effectivePartnerId, 10) : (isPartnerAdmin ? (user as any)?.selected_organization_id : undefined),
                },
            });

            if (res.error) {
                const errMsg = detailFromError(res.error, "Failed to create normal user");
                setError(errMsg);
                toast.error(errMsg);
                return;
            }

            toast.success(`Normal User '${email}' created! Login credentials sent to email.`);
            setDialogOpen(false);
            setEmail("");
            setFirstName("");
            setLastName("");
            setSelectedPartnerId("");
            await fetchData();
        } catch (err) {
            const errMsg = detailFromError(err, "Error creating normal user");
            setError(errMsg);
            toast.error(errMsg);
        } finally {
            setSubmitting(false);
        }
    };

    const handleUpdateUser = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!editingUser) return;
        setSubmitting(true);
        try {
            const token = await getAccessToken();
            const res = await updateUserApiV1SuperuserUsersUserIdPut({
                path: { user_id: editingUser.id },
                headers: { Authorization: `Bearer ${token}` },
                body: {
                    email: editEmail || undefined,
                    first_name: editFirstName,
                    last_name: editLastName,
                },
            });
            if (res.error) {
                toast.error(detailFromError(res.error, "Failed to update user"));
                return;
            }
            toast.success(`User #${editingUser.id} updated successfully!`);
            setEditingUser(null);
            await fetchData();
        } catch (err) {
            toast.error(detailFromError(err, "Error updating user"));
        } finally {
            setSubmitting(false);
        }
    };

    const handleToggleStatus = async () => {
        if (!statusUser) return;
        const enable = statusUser.is_active === false;
        setSubmitting(true);
        try {
            const token = await getAccessToken();
            const res = await setUserStatusApiV1SuperuserUsersUserIdStatusPut({
                path: { user_id: statusUser.id },
                headers: { Authorization: `Bearer ${token}` },
                body: { is_active: enable },
            });
            if (res.error) {
                toast.error(detailFromError(res.error, "Failed to update user status"));
                return;
            }
            toast.success(`User #${statusUser.id} ${enable ? "enabled" : "disabled"}.`);
            setStatusUser(null);
            await fetchData();
        } catch (err) {
            toast.error(detailFromError(err, "Error updating user status"));
        } finally {
            setSubmitting(false);
        }
    };

    const handleDeleteUser = async () => {
        if (!deletingUser) return;
        setSubmitting(true);
        try {
            const token = await getAccessToken();
            const res = await deleteUserApiV1SuperuserUsersUserIdDelete({
                path: { user_id: deletingUser.id },
                headers: { Authorization: `Bearer ${token}` },
            });
            if (res.error) {
                toast.error(detailFromError(res.error, "Failed to delete user"));
                return;
            }
            toast.success(`User #${deletingUser.id} deleted successfully!`);
            setDeletingUser(null);
            await fetchData();
        } catch (err) {
            toast.error(detailFromError(err, "Error deleting user"));
        } finally {
            setSubmitting(false);
        }
    };

    const filteredUsers = users.filter((u) => {
        // Exclude superadmins & partner_admins - Clients list is exclusively for normal end-user clients
        if (u.is_superuser || u.role === "partner_admin" || u.role === "superadmin") {
            return false;
        }
        const query = searchQuery.toLowerCase();
        return (
            (u.email || "").toLowerCase().includes(query) ||
            u.provider_id.toLowerCase().includes(query) ||
            u.role.toLowerCase().includes(query) ||
            (u.organization_name || "").toLowerCase().includes(query) ||
            u.id.toString().includes(query)
        );
    });

    return (
        <main className="container mx-auto px-4 py-8">
            <div className="flex justify-between items-center mb-6">
                <div>
                    <h1 className="text-2xl font-bold">Clients</h1>
                    <p className="text-sm text-muted-foreground">
                        Create and manage client accounts attached to Partner Organizations
                    </p>
                </div>
                <div className="flex items-center gap-2">
                    <div className="relative w-56">
                        <Search className="absolute left-2.5 top-2 h-4 w-4 text-muted-foreground" />
                        <Input
                            type="search"
                            placeholder="Search users..."
                            value={searchQuery}
                            onChange={(e) => setSearchQuery(e.target.value)}
                            className="pl-9 text-sm h-8 rounded-sm"
                        />
                    </div>
                    <Button variant="outline" size="sm" onClick={fetchData} disabled={loading} className={BTN}>
                        <RefreshCw className={`h-4 w-4 mr-2 ${loading ? "animate-spin" : ""}`} />
                        Refresh
                    </Button>

                    <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
                        <DialogTrigger asChild>
                            <Button size="sm" className="h-8 rounded-sm text-xs font-medium">
                                <Plus className="h-4 w-4 mr-2" />
                                Create User
                            </Button>
                        </DialogTrigger>
                        <DialogContent>
                            <DialogHeader>
                                <DialogTitle>Create Normal User</DialogTitle>
                                <DialogDescription>
                                    Create a new user attached to a Partner Organization.
                                </DialogDescription>
                            </DialogHeader>

                            <form onSubmit={handleCreateUser} className="space-y-4 py-2">
                                <div className="space-y-2">
                                    <Label htmlFor="userEmail">User Email *</Label>
                                    <Input
                                        id="userEmail"
                                        type="email"
                                        value={email}
                                        onChange={(e) => setEmail(e.target.value)}
                                        placeholder="normaluser@example.com"
                                        required
                                    />
                                </div>

                                <div className="rounded-md border border-blue-200/80 bg-blue-50/60 p-3 text-xs text-blue-900 dark:border-blue-900/60 dark:bg-blue-950/20 dark:text-blue-200 flex items-start gap-2.5">
                                    <Mail className="h-4 w-4 text-blue-600 dark:text-blue-400 mt-0.5 shrink-0" />
                                    <div>
                                        <span className="font-semibold">Auto-Generated Credentials</span>
                                        <p className="mt-0.5 text-blue-700 dark:text-blue-300">
                                            A secure temporary password will be automatically generated and emailed to the user. They will be required to change their password upon their first login.
                                        </p>
                                    </div>
                                </div>

                                <div className="grid grid-cols-2 gap-4">
                                    <div className="space-y-2">
                                        <Label htmlFor="userFirstName">First Name</Label>
                                        <Input
                                            id="userFirstName"
                                            value={firstName}
                                            onChange={(e) => setFirstName(e.target.value)}
                                            placeholder="Jane"
                                        />
                                    </div>
                                    <div className="space-y-2">
                                        <Label htmlFor="userLastName">Last Name</Label>
                                        <Input
                                            id="userLastName"
                                            value={lastName}
                                            onChange={(e) => setLastName(e.target.value)}
                                            placeholder="Doe"
                                        />
                                    </div>
                                </div>

                                {/* MANDATORY PARTNER SELECTION */}
                                <div className="space-y-2 p-3 bg-amber-50/50 border border-amber-200 dark:bg-amber-950/20 dark:border-amber-800 rounded-md">
                                    <Label htmlFor="partnerSelect" className="text-amber-900 dark:text-amber-200 font-semibold flex items-center gap-1.5">
                                        <AlertCircle className="h-4 w-4 text-amber-600 dark:text-amber-400" />
                                        Select Partner * (Mandatory)
                                    </Label>
                                    <p className="text-xs text-amber-700 dark:text-amber-300 mb-2">
                                        Normal Users must be attached to an existing Partner Organization.
                                    </p>
                                    <Select value={selectedPartnerId} onValueChange={setSelectedPartnerId} required>
                                        <SelectTrigger id="partnerSelect">
                                            <SelectValue placeholder="Choose a Partner Organization..." />
                                        </SelectTrigger>
                                        <SelectContent>
                                            {partners.map((partner) => (
                                                <SelectItem key={partner.id} value={partner.id.toString()}>
                                                    {partner.name} (ID: {partner.id})
                                                </SelectItem>
                                            ))}
                                        </SelectContent>
                                    </Select>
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
                                        Create User
                                    </Button>
                                </DialogFooter>
                            </form>
                        </DialogContent>
                    </Dialog>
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
                    ) : filteredUsers.length === 0 ? (
                        <div className="text-center p-8 text-muted-foreground">
                            {searchQuery ? "No matching users found." : "No users found. Click '+ Create User' to add one."}
                        </div>
                    ) : (
                        <Table>
                            <TableHeader>
                                <TableRow>
                                    <TableHead className="font-semibold">ID</TableHead>
                                    <TableHead className="font-semibold">Email / User ID</TableHead>
                                    <TableHead className="font-semibold">Role</TableHead>
                                    <TableHead className="font-semibold">Attached Partner Org</TableHead>
                                    <TableHead className="font-semibold">Status</TableHead>
                                    <TableHead className="font-semibold">Created At</TableHead>
                                    <TableHead className="font-semibold text-right">Actions</TableHead>
                                </TableRow>
                            </TableHeader>
                            <TableBody>
                                {filteredUsers.map((u) => (
                                    <TableRow key={u.id}>
                                        <TableCell className="font-mono text-xs text-muted-foreground">#{u.id}</TableCell>
                                        <TableCell>
                                            <div className="font-semibold text-sm text-foreground">{u.email || "No Email"}</div>
                                            {(u.first_name || u.last_name || u.name) && (
                                                <div className="text-xs text-muted-foreground">
                                                    {u.first_name || u.last_name
                                                        ? `${u.first_name || ""} ${u.last_name || ""}`.trim()
                                                        : u.name}
                                                </div>
                                            )}
                                            <div className="text-xs text-muted-foreground font-mono">
                                                {u.provider_id}
                                            </div>
                                        </TableCell>
                                        <TableCell>
                                            <span
                                                className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium ${
                                                    u.is_superuser
                                                        ? "bg-purple-100 text-purple-800 dark:bg-purple-900/40 dark:text-purple-300"
                                                        : u.role === "partner_admin"
                                                        ? "bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300"
                                                        : "bg-green-100 text-green-800 dark:bg-green-900/40 dark:text-green-300"
                                                }`}
                                            >
                                                {u.is_superuser ? "SuperAdmin" : u.role}
                                            </span>
                                        </TableCell>
                                        <TableCell>
                                            {u.organization_id ? (
                                                <div className="text-sm font-medium">
                                                    Org ID #{u.organization_id}
                                                    {u.organization_name ? (
                                                        <span className="text-xs text-muted-foreground block font-mono">
                                                            {u.organization_name}
                                                        </span>
                                                    ) : null}
                                                </div>
                                            ) : (
                                                <span className="text-xs text-muted-foreground italic">None (SuperAdmin)</span>
                                            )}
                                        </TableCell>
                                        <TableCell>
                                            <ActiveBadge active={u.is_active !== false} />
                                        </TableCell>
                                        <TableCell className="text-muted-foreground text-xs font-mono">
                                            {new Date(u.created_at).toLocaleDateString()}
                                        </TableCell>
                                        <TableCell className="text-right">
                                            <div className="flex justify-end gap-1.5">
                                                <Button
                                                    variant="outline"
                                                    size="sm"
                                                    title="View"
                                                    aria-label="View"
                                                    className={ICON_BTN}
                                                    onClick={() => router.push(`/superadmin/users/${u.id}`)}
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
                                                        setEditingUser(u);
                                                        setEditEmail(u.email || "");
                                                        setEditFirstName(u.first_name || "");
                                                        setEditLastName(u.last_name || "");
                                                    }}
                                                >
                                                    <Edit size={14} />
                                                </Button>
                                                <Button
                                                    variant="outline"
                                                    size="sm"
                                                    title={u.is_active === false ? "Enable user" : "Disable user"}
                                                    aria-label={u.is_active === false ? "Enable user" : "Disable user"}
                                                    className={`${ICON_BTN} ${
                                                        u.is_active === false
                                                            ? "text-emerald-600 hover:text-emerald-700"
                                                            : "text-amber-600 hover:text-amber-700"
                                                    }`}
                                                    onClick={() => setStatusUser(u)}
                                                >
                                                    {u.is_active === false ? <CircleCheck size={14} /> : <Ban size={14} />}
                                                </Button>
                                                {/* Change password: super admin only (never for their own account). */}
                                                {(user as { is_superuser?: boolean } | null)?.is_superuser &&
                                                    u.id !== (user as { id?: number } | null)?.id && (
                                                        <Button
                                                            variant="outline"
                                                            size="sm"
                                                            title="Change password"
                                                            aria-label="Change password"
                                                            className={ICON_BTN}
                                                            onClick={() => setPasswordUser(u)}
                                                        >
                                                            <KeyRound size={14} />
                                                        </Button>
                                                    )}
                                                {/* Permanent delete: super admin only, and only once the account is disabled. */}
                                                {(user as { is_superuser?: boolean } | null)?.is_superuser && u.is_active === false && (
                                                    <Button
                                                        variant="outline"
                                                        size="sm"
                                                        title="Delete permanently"
                                                        aria-label="Delete permanently"
                                                        className={`${ICON_BTN} text-red-600 hover:text-red-700`}
                                                        onClick={() => setDeletingUser(u)}
                                                    >
                                                        <Trash2 size={14} />
                                                    </Button>
                                                )}
                                            </div>
                                        </TableCell>
                                    </TableRow>
                                ))}
                            </TableBody>
                        </Table>
                    )}
                </CardContent>
            </Card>

            {/* Edit User Modal */}
            <Dialog open={!!editingUser} onOpenChange={(open) => !open && setEditingUser(null)}>
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle>Edit User</DialogTitle>
                        <DialogDescription>Update details for User #{editingUser?.id}</DialogDescription>
                    </DialogHeader>
                    <form onSubmit={handleUpdateUser} className="space-y-4 py-2">
                        <div className="space-y-2">
                            <Label htmlFor="editUserEmail">Email</Label>
                            <Input
                                id="editUserEmail"
                                type="email"
                                value={editEmail}
                                onChange={(e) => setEditEmail(e.target.value)}
                                required
                            />
                        </div>
                        <div className="grid grid-cols-2 gap-4">
                            <div className="space-y-2">
                                <Label htmlFor="editUserFirstName">First Name</Label>
                                <Input
                                    id="editUserFirstName"
                                    value={editFirstName}
                                    onChange={(e) => setEditFirstName(e.target.value)}
                                />
                            </div>
                            <div className="space-y-2">
                                <Label htmlFor="editUserLastName">Last Name</Label>
                                <Input
                                    id="editUserLastName"
                                    value={editLastName}
                                    onChange={(e) => setEditLastName(e.target.value)}
                                />
                            </div>
                        </div>
                        <DialogFooter>
                            <Button type="button" variant="ghost" onClick={() => setEditingUser(null)}>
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

            {/* Change password (super admin) */}
            {passwordUser && (
                <ChangePasswordDialog
                    open
                    onOpenChange={(open) => !open && setPasswordUser(null)}
                    userId={passwordUser.id}
                    userLabel={passwordUser.email || `user #${passwordUser.id}`}
                    userEmail={passwordUser.email}
                />
            )}

            {/* Disable / Enable confirmation */}
            <ToggleStatusDialog
                open={!!statusUser}
                onOpenChange={(open) => !open && setStatusUser(null)}
                kind="user"
                name={statusUser?.email || `User #${statusUser?.id}`}
                isActive={statusUser?.is_active !== false}
                busy={submitting}
                onConfirm={handleToggleStatus}
            />

            {/* Permanent delete confirmation (disabled users only) */}
            <Dialog open={!!deletingUser} onOpenChange={(open) => !open && setDeletingUser(null)}>
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle className="text-red-600">Delete User Permanently</DialogTitle>
                        <DialogDescription>
                            Delete User #{deletingUser?.id} ({deletingUser?.email || "No Email"}) permanently? Their login is removed and this cannot be undone. Agents and call history they created stay in the organization.
                        </DialogDescription>
                    </DialogHeader>
                    <DialogFooter>
                        <Button variant="ghost" onClick={() => setDeletingUser(null)}>
                            Cancel
                        </Button>
                        <Button variant="destructive" onClick={handleDeleteUser} disabled={submitting}>
                            {submitting ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : null}
                            Delete Permanently
                        </Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>
        </main>
    );
}

