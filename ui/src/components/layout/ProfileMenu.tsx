"use client";

import {
    CircleDollarSign,
    Library,
    LogOut,
    Moon,
    Settings,
    Sun,
    UserCog,
} from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuGroup,
    DropdownMenuItem,
    DropdownMenuLabel,
    DropdownMenuSeparator,
    DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { LocalUser } from "@/lib/auth";
import { useAuth } from "@/lib/auth";

const ROLE_LABELS: Record<string, string> = {
    superadmin: "Super Admin",
    partner_admin: "Partner Admin",
    partner: "Partner",
    normal_user: "Client",
};

export function ProfileMenu() {
    const router = useRouter();
    const { provider, logout, user, loading } = useAuth();
    const [open, setOpen] = useState(false);
    const [isDark, setIsDark] = useState(false);

    // Theme is applied by an inline script in the root layout; read it on open.
    useEffect(() => {
        if (open) setIsDark(document.documentElement.classList.contains("dark"));
    }, [open]);

    if (loading || !user) return null;

    const stackUser = user as { displayName?: string | null; primaryEmail?: string | null };
    const localUser = user as LocalUser;

    const displayName = stackUser.displayName || localUser.displayName || "";
    const email = stackUser.primaryEmail || localUser.email || "";
    const identity = displayName || email;
    const initials =
        identity
            .split(/[\s@]/)
            .filter(Boolean)
            .slice(0, 2)
            .map((s) => s[0]?.toUpperCase())
            .join("") || "U";

    const roleKey = localUser.is_superuser ? "superadmin" : localUser.role;
    const roleLabel = roleKey ? (ROLE_LABELS[roleKey] ?? roleKey) : null;

    const toggleTheme = () => {
        const next = isDark ? "light" : "dark";
        setIsDark(!isDark);
        try {
            localStorage.setItem("theme", next);
        } catch {
            /* storage unavailable — theme still applies for this session */
        }
        document.documentElement.classList.toggle("dark", next === "dark");
    };

    const go = (path: string) => () => router.push(path);

    return (
        <DropdownMenu open={open} onOpenChange={setOpen}>
            <DropdownMenuTrigger asChild>
                <Button
                    variant="ghost"
                    size="icon"
                    aria-label="Profile menu"
                    className="h-8 w-8 shrink-0 cursor-pointer rounded-full border border-border/80 bg-muted/40 hover:bg-muted/60"
                >
                    <span className="text-xs font-medium">{initials}</span>
                </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-72">
                <DropdownMenuLabel className="font-normal">
                    <div className="flex items-center gap-3 py-1">
                        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full border border-border/80 bg-muted/40 text-sm font-semibold">
                            {initials}
                        </span>
                        <div className="min-w-0 flex-1">
                            {displayName && <p className="truncate text-sm font-semibold">{displayName}</p>}
                            {email && <p className="truncate text-xs text-muted-foreground">{email}</p>}
                            {roleLabel && (
                                <span className="mt-1 inline-block rounded-sm border border-border/80 bg-muted/50 px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
                                    {roleLabel}
                                </span>
                            )}
                        </div>
                    </div>
                </DropdownMenuLabel>
                <DropdownMenuSeparator />

                <DropdownMenuGroup>
                    {provider === "stack" && (
                        <DropdownMenuItem onClick={go("/handler/account-settings")} className="cursor-pointer">
                            <UserCog className="mr-2 h-4 w-4" />
                            Account settings
                        </DropdownMenuItem>
                    )}
                    <DropdownMenuItem onClick={go("/settings")} className="cursor-pointer">
                        <Settings className="mr-2 h-4 w-4" />
                        Settings
                    </DropdownMenuItem>
                </DropdownMenuGroup>
                <DropdownMenuSeparator />

                <DropdownMenuGroup>
                    <DropdownMenuItem onClick={go("/billing")} className="cursor-pointer">
                        <CircleDollarSign className="mr-2 h-4 w-4" />
                        Billing
                    </DropdownMenuItem>
                    <DropdownMenuItem onClick={go("/files")} className="cursor-pointer">
                        <Library className="mr-2 h-4 w-4" />
                        Knowledge Base
                    </DropdownMenuItem>
                </DropdownMenuGroup>
                <DropdownMenuSeparator />

                <DropdownMenuGroup>
                    {/* Keep the menu open so the change is visible immediately. */}
                    <DropdownMenuItem
                        onSelect={(e) => {
                            e.preventDefault();
                            toggleTheme();
                        }}
                        className="cursor-pointer"
                    >
                        {isDark ? <Sun className="mr-2 h-4 w-4" /> : <Moon className="mr-2 h-4 w-4" />}
                        {isDark ? "Light mode" : "Dark mode"}
                    </DropdownMenuItem>
                </DropdownMenuGroup>
                <DropdownMenuSeparator />

                <DropdownMenuItem
                    onClick={() => logout()}
                    className="cursor-pointer text-destructive focus:text-destructive"
                >
                    <LogOut className="mr-2 h-4 w-4" />
                    Sign out
                </DropdownMenuItem>
            </DropdownMenuContent>
        </DropdownMenu>
    );
}
