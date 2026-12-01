"use client";

import { ArrowRight, Eye, EyeOff, KeyRound, Lock, LogOut } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import {
  changePasswordApiV1AuthChangePasswordPost,
  getCurrentUserApiV1AuthMeGet,
} from "@/client/sdk.gen";
import { AuthShell } from "@/components/auth/AuthShell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { detailFromError } from "@/lib/apiError";
import { useAuth } from "@/lib/auth";

export default function ChangePasswordPage() {
  const { user, getAccessToken, logout } = useAuth();

  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showCurrent, setShowCurrent] = useState(false);
  const [showNew, setShowNew] = useState(false);
  const [showConfirm, setShowConfirm] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (newPassword.length < 8) {
      const msg = "New password must be at least 8 characters long.";
      setError(msg);
      toast.error(msg);
      return;
    }

    if (newPassword !== confirmPassword) {
      const msg = "New password and confirmation password do not match.";
      setError(msg);
      toast.error(msg);
      return;
    }

    if (currentPassword === newPassword) {
      const msg = "New password must be different from your temporary password.";
      setError(msg);
      toast.error(msg);
      return;
    }

    setLoading(true);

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
        const msg = detailFromError(res.error, "Failed to update password");
        setError(msg);
        toast.error(msg);
        return;
      }

      // Fetch refreshed user object with must_change_password=false
      const meRes = await getCurrentUserApiV1AuthMeGet({
        headers: { Authorization: `Bearer ${token}` },
      });

      const updatedUser = meRes.data || {
        ...user,
        must_change_password: false,
      };

      // Update cookie session
      await fetch("/api/auth/session", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token, user: updatedUser }),
      });

      toast.success("Password changed successfully! Welcome to 42Voice.");
      window.location.href = "/overview";
    } catch (err) {
      const msg = detailFromError(err, "An error occurred while changing password.");
      setError(msg);
      toast.error(msg);
    } finally {
      setLoading(false);
    }
  };

  return (
    <AuthShell>
      <div className="space-y-2">
        <div className="inline-flex items-center gap-1.5 rounded-full bg-amber-500/10 px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wider text-amber-600 dark:text-amber-400">
          <KeyRound className="h-3 w-3" />
          MANDATORY SETUP
        </div>
        <h1 className="text-2xl font-bold tracking-tight text-foreground">
          Update Your Password
        </h1>
        <p className="text-sm text-muted-foreground">
          Welcome to 42Voice. You signed in using temporary credentials. Please set your new permanent password to continue.
        </p>
      </div>

      <div className="rounded-lg border border-amber-200/80 bg-amber-50/50 p-3.5 text-xs text-amber-900 dark:border-amber-900/60 dark:bg-amber-950/20 dark:text-amber-200 flex items-start gap-2.5">
        <Lock className="h-4 w-4 text-amber-600 dark:text-amber-400 mt-0.5 shrink-0" />
        <div>
          <span className="font-semibold">Security Requirement</span>
          <p className="mt-0.5 text-amber-700 dark:text-amber-300">
            For account protection, you cannot access platform features or the dashboard until your temporary password has been updated.
          </p>
        </div>
      </div>

      <form onSubmit={handleSubmit} className="space-y-4 pt-1">
        {/* Temporary / Current Password */}
        <div className="space-y-1.5">
          <Label htmlFor="currentPassword" className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
            Current / Temporary Password *
          </Label>
          <div className="relative">
            <Input
              id="currentPassword"
              type={showCurrent ? "text" : "password"}
              placeholder="Paste password from welcome email"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              className="h-10 text-sm pr-10"
              required
            />
            <button
              type="button"
              onClick={() => setShowCurrent(!showCurrent)}
              className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground focus:outline-none"
              tabIndex={-1}
            >
              {showCurrent ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
            </button>
          </div>
        </div>

        {/* New Password */}
        <div className="space-y-1.5">
          <Label htmlFor="newPassword" className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
            New Password * (Min 8 characters)
          </Label>
          <div className="relative">
            <Input
              id="newPassword"
              type={showNew ? "text" : "password"}
              placeholder="Enter your new secure password"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              className="h-10 text-sm pr-10"
              minLength={8}
              required
            />
            <button
              type="button"
              onClick={() => setShowNew(!showNew)}
              className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground focus:outline-none"
              tabIndex={-1}
            >
              {showNew ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
            </button>
          </div>
        </div>

        {/* Confirm Password */}
        <div className="space-y-1.5">
          <Label htmlFor="confirmPassword" className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
            Confirm New Password *
          </Label>
          <div className="relative">
            <Input
              id="confirmPassword"
              type={showConfirm ? "text" : "password"}
              placeholder="Re-enter your new password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              className="h-10 text-sm pr-10"
              minLength={8}
              required
            />
            <button
              type="button"
              onClick={() => setShowConfirm(!showConfirm)}
              className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground focus:outline-none"
              tabIndex={-1}
            >
              {showConfirm ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
            </button>
          </div>
        </div>

        {error && (
          <div className="rounded-md border border-red-200 bg-red-50 p-3 text-xs text-red-600 dark:border-red-900/60 dark:bg-red-950/20 dark:text-red-400">
            {error}
          </div>
        )}

        <Button
          type="submit"
          className="w-full h-10 bg-zinc-950 text-white hover:bg-zinc-800 dark:bg-white dark:text-zinc-950 dark:hover:bg-zinc-200 font-medium text-sm flex items-center justify-center gap-2"
          disabled={loading}
        >
          {loading ? "Updating password..." : "Set Password & Continue"}
          <ArrowRight className="h-4 w-4" />
        </Button>
      </form>

      <div className="pt-2 text-center">
        <button
          type="button"
          onClick={() => logout()}
          className="inline-flex items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground transition-colors"
        >
          <LogOut className="h-3.5 w-3.5" />
          Sign out and return later
        </button>
      </div>
    </AuthShell>
  );
}
