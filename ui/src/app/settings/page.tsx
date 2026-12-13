"use client";

import { Activity, Brain, CalendarDays, Cpu, Key, Loader2, Lock, Phone, SlidersHorizontal, User } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import {
  changePasswordApiV1AuthChangePasswordPost,
  updateProfileApiV1AuthMePut,
} from "@/client/sdk.gen";
import { ApiKeysSection } from "@/components/ApiKeysSection";
import { DevicesAndSessionsSection } from "@/components/auth/DevicesAndSessionsSection";
import { CalendarConnectionsSection } from "@/components/CalendarConnectionsSection";
import { MCPSection } from "@/components/MCPSection";
import ModelConfigurationV2 from "@/components/ModelConfigurationV2";
import { OrganizationPreferencesSection } from "@/components/OrganizationPreferencesSection";
import { TelemetrySection } from "@/components/TelemetrySection";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useAppConfig } from "@/context/AppConfigContext";
import { detailFromError } from "@/lib/apiError";
import { useAuth } from "@/lib/auth";
import type { LocalUser } from "@/lib/auth/types";
import { cn } from "@/lib/utils";

type SettingsTab = "profile" | "preferences" | "calendar" | "models" | "developers" | "mcp" | "telemetry";

function ProfileAndSecuritySection() {
  const { user, getAccessToken, provider } = useAuth();

  // Profile state
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("");
  const [loadingProfile, setLoadingProfile] = useState(true);
  const [savingProfile, setSavingProfile] = useState(false);

  // Password reset state
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [savingPassword, setSavingPassword] = useState(false);

  const fetchProfile = useCallback(async () => {
    try {
      const token = await getAccessToken();
      const res = await fetch("/api/v1/auth/me", {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (res.ok) {
        const data = await res.json();
        setFirstName(data.first_name || "");
        setLastName(data.last_name || "");
        setEmail(data.email || (user as { email?: string })?.email || "");
        setRole(data.role || (user as { role?: string })?.role || "user");
      }
    } catch (err) {
      console.error("Failed to fetch user profile", err);
    } finally {
      setLoadingProfile(false);
    }
  }, [getAccessToken, user]);

  useEffect(() => {
    fetchProfile();
  }, [fetchProfile]);

  const handleUpdateProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingProfile(true);

    try {
      const token = await getAccessToken();
      const res = await updateProfileApiV1AuthMePut({
        headers: { Authorization: `Bearer ${token}` },
        body: {
          first_name: firstName || undefined,
          last_name: lastName || undefined,
        },
      });

      if (res.error) {
        const errMsg = detailFromError(res.error, "Failed to update profile");
        toast.error(errMsg);
        return;
      }

      toast.success("Profile details updated successfully!");
    } catch (err) {
      const errMsg = detailFromError(err, "Error updating profile");
      toast.error(errMsg);
    } finally {
      setSavingProfile(false);
    }
  };

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    if (newPassword !== confirmPassword) {
      toast.error("New password and confirm password do not match");
      return;
    }
    if (newPassword.length < 6) {
      toast.error("New password must be at least 6 characters long");
      return;
    }

    setSavingPassword(true);

    try {
      const token = await getAccessToken();
      const res = await changePasswordApiV1AuthChangePasswordPost({
        headers: { Authorization: `Bearer ${token}` },
        body: {
          current_password: currentPassword,
          new_password: newPassword,
        },
      });

      if (res.error) {
        const errMsg = detailFromError(res.error, "Failed to change password");
        toast.error(errMsg);
        return;
      }

      toast.success("Password changed successfully!");
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
    } catch (err) {
      const errMsg = detailFromError(err, "Error changing password");
      toast.error(errMsg);
    } finally {
      setSavingPassword(false);
    }
  };

  if (loadingProfile) {
    return (
      <div className="flex justify-center py-12">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Profile Details Card */}
      <Card className="border border-zinc-200 dark:border-zinc-800">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <User className="h-5 w-5" /> Profile Details
          </CardTitle>
          <CardDescription>
            Update your personal profile information including your first name and last name.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleUpdateProfile} className="space-y-4 max-w-xl">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div className="space-y-2">
                <Label htmlFor="firstName">First Name</Label>
                <Input
                  id="firstName"
                  value={firstName}
                  onChange={(e) => setFirstName(e.target.value)}
                  placeholder="e.g. John"
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="lastName">Last Name</Label>
                <Input
                  id="lastName"
                  value={lastName}
                  onChange={(e) => setLastName(e.target.value)}
                  placeholder="e.g. Doe"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div className="space-y-2">
                <Label htmlFor="profileEmail">Email Address</Label>
                <Input
                  id="profileEmail"
                  value={email}
                  disabled
                  className="bg-muted opacity-80 cursor-not-allowed"
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="profileRole">Role</Label>
                <Input
                  id="profileRole"
                  value={role}
                  disabled
                  className="bg-muted opacity-80 cursor-not-allowed capitalize"
                />
              </div>
            </div>

            <div className="pt-2">
              <Button type="submit" disabled={savingProfile}>
                {savingProfile ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : null}
                Save Profile Changes
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      {/* Password Reset Card */}
      <Card className="border border-zinc-200 dark:border-zinc-800">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Lock className="h-5 w-5" /> Reset Password
          </CardTitle>
          <CardDescription>
            Change your account password. Make sure to use a strong password with at least 6 characters.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleChangePassword} className="space-y-4 max-w-xl">
            <div className="space-y-2">
              <Label htmlFor="currentPassword">Current Password</Label>
              <Input
                id="currentPassword"
                type="password"
                value={currentPassword}
                onChange={(e) => setCurrentPassword(e.target.value)}
                placeholder="••••••••"
                required
              />
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div className="space-y-2">
                <Label htmlFor="newPassword">New Password</Label>
                <Input
                  id="newPassword"
                  type="password"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  placeholder="••••••••"
                  required
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="confirmPassword">Confirm New Password</Label>
                <Input
                  id="confirmPassword"
                  type="password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  placeholder="••••••••"
                  required
                />
              </div>
            </div>

            <div className="pt-2">
              <Button type="submit" disabled={savingPassword}>
                {savingPassword ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : null}
                Reset Password
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      {provider === "local" && <DevicesAndSessionsSection />}
    </div>
  );
}

function SettingsContent() {
  const { user, getAccessToken } = useAuth();
  const { config } = useAppConfig();
  const searchParams = useSearchParams();
  const initialTab = (searchParams.get("tab") as SettingsTab) || "profile";
  const [activeTab, setActiveTab] = useState<SettingsTab>(initialTab);

  const localUser = user as LocalUser | undefined;
  const [isSuperAdmin, setIsSuperAdmin] = useState<boolean>(() => {
    return Boolean(localUser?.is_superuser || localUser?.role === "superadmin");
  });
  const [globalModelsEnforced, setGlobalModelsEnforced] = useState<boolean>(() => {
    return Boolean(
      localUser?.enforce_global_ai_models ??
      process.env.NEXT_PUBLIC_ENFORCE_GLOBAL_AI_MODELS === "true"
    );
  });

  useEffect(() => {
    async function loadUserConfig() {
      try {
        const token = await getAccessToken();
        const res = await fetch("/api/v1/auth/me", {
          headers: { Authorization: `Bearer ${token}` },
        });
        if (res.ok) {
          const data = await res.json();
          const admin = Boolean(data.is_superuser || data.role === "superadmin");
          setIsSuperAdmin(admin);
          if (data.enforce_global_ai_models !== undefined) {
            setGlobalModelsEnforced(Boolean(data.enforce_global_ai_models));
          }
        }
      } catch {
        // Fallback to local user
      }
    }
    loadUserConfig();
  }, [getAccessToken]);

  const effectiveGlobalEnforced = Boolean(
    globalModelsEnforced ||
    config?.enforceGlobalAiModels ||
    localUser?.enforce_global_ai_models ||
    process.env.NEXT_PUBLIC_ENFORCE_GLOBAL_AI_MODELS === "true"
  );
  const canAccessModels = !effectiveGlobalEnforced || isSuperAdmin;

  useEffect(() => {
    const tab = searchParams.get("tab") as SettingsTab;
    if (tab && ["profile", "preferences", "calendar", "models", "developers", "mcp", "telemetry"].includes(tab)) {
      if (tab === "models" && !canAccessModels) {
        setActiveTab("profile");
      } else {
        setActiveTab(tab);
      }
    } else if (activeTab === "models" && !canAccessModels) {
      setActiveTab("profile");
    }
  }, [searchParams, canAccessModels, activeTab]);

  const allNavItems: {
    id: SettingsTab;
    label: string;
    description: string;
    icon: typeof SlidersHorizontal;
  }[] = [
    {
      id: "profile",
      label: "Profile & Security",
      description: "First name, last name & password reset",
      icon: User,
    },
    {
      id: "preferences",
      label: "General Preferences",
      description: "Organization defaults, timezone & test numbers",
      icon: SlidersHorizontal,
    },
    {
      id: "calendar",
      label: "Calendar Connections",
      description: "Connect Google Calendar for bookings",
      icon: CalendarDays,
    },
    {
      id: "models",
      label: "AI Models & Overrides",
      description: "Default LLM, TTS, STT & custom provider keys",
      icon: Brain,
    },
    {
      id: "developers",
      label: "Developers & API Keys",
      description: "Organization REST API keys & AI service keys",
      icon: Key,
    },
    {
      id: "mcp",
      label: "MCP Server",
      description: "AI agent protocol & workspace endpoints",
      icon: Cpu,
    },
    {
      id: "telemetry",
      label: "Telemetry & Tracing",
      description: "Langfuse monitoring & call traces",
      icon: Activity,
    },
  ];

  const navItems = allNavItems.filter((item) => item.id !== "models" || canAccessModels);

  return (
    <div className="container mx-auto px-6 py-8 pb-16">
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-8 items-start">
        {/* Left Sub-Navigation Sidebar (Sticky) */}
        <aside className="lg:col-span-3 space-y-6 lg:sticky lg:top-6 self-start">
          <div className="space-y-1">
            <span className="text-[11px] font-bold uppercase tracking-wider text-zinc-400 dark:text-zinc-500 px-3">
              Settings Navigation
            </span>
            <nav className="space-y-1 pt-2">
              {navItems.map((item) => {
                const Icon = item.icon;
                const isActive = activeTab === item.id;
                return (
                  <button
                    key={item.id}
                    onClick={() => setActiveTab(item.id)}
                    className={cn(
                      "w-full text-left flex items-start gap-3 px-3 py-2.5 rounded-md text-sm transition-colors",
                      isActive
                        ? "bg-zinc-950 text-white dark:bg-white dark:text-zinc-950 font-medium shadow-xs"
                        : "text-zinc-600 dark:text-zinc-400 hover:bg-zinc-100 dark:hover:bg-zinc-900 hover:text-zinc-950 dark:hover:text-white"
                    )}
                  >
                    <Icon
                      className={cn(
                        "h-4 w-4 shrink-0 mt-0.5",
                        isActive
                          ? "text-white dark:text-zinc-950"
                          : "text-zinc-500 dark:text-zinc-400"
                      )}
                    />
                    <div className="min-w-0 flex-1">
                      <div className="truncate">{item.label}</div>
                      <div
                        className={cn(
                          "text-[11px] truncate",
                          isActive
                            ? "text-zinc-300 dark:text-zinc-600"
                            : "text-zinc-400 dark:text-zinc-500"
                        )}
                      >
                        {item.description}
                      </div>
                    </div>
                  </button>
                );
              })}
            </nav>
          </div>

          <div className="space-y-1 border-t border-zinc-200 dark:border-zinc-800 pt-5">
            <span className="text-[11px] font-bold uppercase tracking-wider text-zinc-400 dark:text-zinc-500 px-3">
              Quick Shortcuts
            </span>
            <div className="space-y-1 pt-2">
              <Button
                variant="ghost"
                asChild
                className="w-full justify-start text-xs h-8 text-zinc-600 dark:text-zinc-400 hover:text-zinc-950 dark:hover:text-white"
              >
                <Link href="/telephony-configurations">
                  <Phone className="mr-2 h-3.5 w-3.5" />
                  Telephony Providers
                </Link>
              </Button>
            </div>
          </div>
        </aside>

        {/* Right Content Area */}
        <main className="lg:col-span-9 space-y-6">
          {activeTab === "profile" && <ProfileAndSecuritySection />}

          {activeTab === "preferences" && (
            <Card className="border border-zinc-200 dark:border-zinc-800">
              <CardHeader>
                <CardTitle>Organization Preferences</CardTitle>
                <CardDescription>
                  Set organization-wide defaults such as test phone numbers, timezone, PBX integrations, and custom disposition mapping.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <OrganizationPreferencesSection />
              </CardContent>
            </Card>
          )}

          {activeTab === "calendar" && <CalendarConnectionsSection />}

          {activeTab === "models" && canAccessModels && (
            <div className="space-y-6">
              <ModelConfigurationV2 />
            </div>
          )}

          {activeTab === "developers" && <ApiKeysSection />}


          {activeTab === "mcp" && (
            <Card className="border border-zinc-200 dark:border-zinc-800">
              <CardHeader>
                <CardTitle>Model Context Protocol (MCP) Server</CardTitle>
                <CardDescription>
                  Let AI assistants (Claude, Cursor, Codex) connect directly to your 42voice workspace and tools via MCP over Streamable HTTP.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <MCPSection />
              </CardContent>
            </Card>
          )}

          {activeTab === "telemetry" && (
            <Card className="border border-zinc-200 dark:border-zinc-800">
              <CardHeader>
                <CardTitle>Telemetry & Call Tracing</CardTitle>
                <CardDescription>
                  Connect Langfuse to monitor live agent call transcripts, tool execution latency, and LLM token usage.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <TelemetrySection />
              </CardContent>
            </Card>
          )}
        </main>
      </div>
    </div>
  );
}

export default function SettingsPage() {
  return (
    <Suspense fallback={<div className="p-8 text-sm text-muted-foreground">Loading settings...</div>}>
      <SettingsContent />
    </Suspense>
  );
}
