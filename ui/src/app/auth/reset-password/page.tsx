"use client";

import { ArrowLeft, ArrowRight, CheckCircle2, Eye, EyeOff } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { toast } from "sonner";

import { resetPasswordApiV1AuthResetPasswordPost } from "@/client/sdk.gen";
import { AuthShell } from "@/components/auth/AuthShell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { detailFromError } from "@/lib/apiError";

function ResetPasswordForm() {
  const token = useSearchParams().get("token") ?? "";

  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [show, setShow] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (password.length < 8) {
      setError("Password must be at least 8 characters long.");
      return;
    }
    if (password !== confirm) {
      setError("Passwords do not match.");
      return;
    }

    setLoading(true);
    try {
      const res = await resetPasswordApiV1AuthResetPasswordPost({
        body: { token, new_password: password },
      });
      if (res.error) {
        setError(detailFromError(res.error, "Could not reset password"));
        return;
      }
      setDone(true);
      toast.success("Password updated");
    } catch {
      setError("An error occurred. Please try again.");
    } finally {
      setLoading(false);
    }
  };

  if (!token) {
    return (
      <div className="space-y-3">
        <h1 className="text-2xl font-bold tracking-tight text-foreground">Link is not valid</h1>
        <p className="text-sm text-muted-foreground">
          This reset link is missing or incomplete. Please request a new one.
        </p>
        <Link
          href="/auth/forgot-password"
          className="text-sm font-semibold text-foreground underline-offset-4 hover:underline"
        >
          Request a new link
        </Link>
      </div>
    );
  }

  if (done) {
    return (
      <div className="space-y-4">
        <div className="inline-flex size-10 items-center justify-center rounded-full bg-emerald-500/10 text-emerald-600 dark:text-emerald-400">
          <CheckCircle2 className="h-5 w-5" />
        </div>
        <h1 className="text-2xl font-bold tracking-tight text-foreground">Password updated</h1>
        <p className="text-sm text-muted-foreground">
          Your password has been changed. Sign in with your new password.
        </p>
        <Button asChild className="w-full h-10">
          <Link href="/auth/login">Go to sign in</Link>
        </Button>
      </div>
    );
  }

  return (
    <>
      <div className="space-y-2">
        <div className="text-[11px] font-semibold tracking-wider uppercase text-muted-foreground">
          NEW PASSWORD
        </div>
        <h1 className="text-2xl font-bold tracking-tight text-foreground">Choose a new password</h1>
        <p className="text-sm text-muted-foreground">Use at least 8 characters.</p>
      </div>

      <form onSubmit={handleSubmit} className="space-y-4 pt-1">
        <div className="space-y-1.5">
          <Label
            htmlFor="password"
            className="text-xs font-semibold uppercase tracking-wider text-muted-foreground"
          >
            NEW PASSWORD
          </Label>
          <div className="relative">
            <Input
              id="password"
              type={show ? "text" : "password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="h-10 text-sm pr-10"
              minLength={8}
              required
              autoFocus
            />
            <button
              type="button"
              onClick={() => setShow(!show)}
              className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground focus:outline-none"
              tabIndex={-1}
            >
              {show ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
            </button>
          </div>
        </div>

        <div className="space-y-1.5">
          <Label
            htmlFor="confirm"
            className="text-xs font-semibold uppercase tracking-wider text-muted-foreground"
          >
            CONFIRM PASSWORD
          </Label>
          <Input
            id="confirm"
            type={show ? "text" : "password"}
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
            className="h-10 text-sm"
            minLength={8}
            required
          />
        </div>

        {error && (
          <div className="rounded-md border border-red-200 bg-red-50 p-3 text-xs text-red-600 dark:border-red-900/60 dark:bg-red-950/20 dark:text-red-400">
            {error}{" "}
            {error.includes("expired") && (
              <Link href="/auth/forgot-password" className="font-semibold underline">
                Request a new link
              </Link>
            )}
          </div>
        )}

        <Button
          type="submit"
          className="w-full h-10 bg-zinc-950 text-white hover:bg-zinc-800 dark:bg-white dark:text-zinc-950 dark:hover:bg-zinc-200 font-medium text-sm flex items-center justify-center gap-2"
          disabled={loading}
        >
          {loading ? "Updating..." : "Update password"}
          <ArrowRight className="h-4 w-4" />
        </Button>
      </form>

      <div className="pt-2 text-center">
        <Link
          href="/auth/login"
          className="inline-flex items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground transition-colors"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to sign in
        </Link>
      </div>
    </>
  );
}

export default function ResetPasswordPage() {
  return (
    <AuthShell>
      <Suspense fallback={null}>
        <ResetPasswordForm />
      </Suspense>
    </AuthShell>
  );
}
