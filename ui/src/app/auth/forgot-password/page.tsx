"use client";

import { ArrowLeft, ArrowRight, MailCheck } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { forgotPasswordApiV1AuthForgotPasswordPost } from "@/client/sdk.gen";
import { AuthShell } from "@/components/auth/AuthShell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { detailFromError } from "@/lib/apiError";

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [loading, setLoading] = useState(false);
  const [sent, setSent] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    try {
      const res = await forgotPasswordApiV1AuthForgotPasswordPost({
        body: { email: email.trim() },
      });
      if (res.error) {
        toast.error(detailFromError(res.error, "Could not send reset link"));
        return;
      }
      setSent(true);
    } catch {
      toast.error("An error occurred. Please try again.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <AuthShell>
      {sent ? (
        <div className="space-y-4">
          <div className="inline-flex size-10 items-center justify-center rounded-full bg-emerald-500/10 text-emerald-600 dark:text-emerald-400">
            <MailCheck className="h-5 w-5" />
          </div>
          <h1 className="text-2xl font-bold tracking-tight text-foreground">Check your email</h1>
          <p className="text-sm text-muted-foreground">
            If an account exists for <span className="font-medium text-foreground">{email}</span>,
            we have sent a link to reset your password. The link works for 30 minutes.
          </p>
          <p className="text-xs text-muted-foreground">
            Did not get it? Check your spam folder, or{" "}
            <button
              type="button"
              onClick={() => setSent(false)}
              className="font-semibold text-foreground underline-offset-4 hover:underline"
            >
              try again
            </button>
            .
          </p>
        </div>
      ) : (
        <>
          <div className="space-y-2">
            <div className="text-[11px] font-semibold tracking-wider uppercase text-muted-foreground">
              FORGOT PASSWORD
            </div>
            <h1 className="text-2xl font-bold tracking-tight text-foreground">Reset your password</h1>
            <p className="text-sm text-muted-foreground">
              Enter your email and we will send you a link to choose a new password.
            </p>
          </div>

          <form onSubmit={handleSubmit} className="space-y-4 pt-1">
            <div className="space-y-1.5">
              <Label
                htmlFor="email"
                className="text-xs font-semibold uppercase tracking-wider text-muted-foreground"
              >
                EMAIL
              </Label>
              <Input
                id="email"
                type="email"
                placeholder="you@company.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="h-10 text-sm"
                required
                autoFocus
              />
            </div>
            <Button
              type="submit"
              className="w-full h-10 bg-zinc-950 text-white hover:bg-zinc-800 dark:bg-white dark:text-zinc-950 dark:hover:bg-zinc-200 font-medium text-sm flex items-center justify-center gap-2"
              disabled={loading}
            >
              {loading ? "Sending..." : "Send reset link"}
              <ArrowRight className="h-4 w-4" />
            </Button>
          </form>
        </>
      )}

      <div className="pt-2 text-center">
        <Link
          href="/auth/login"
          className="inline-flex items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground transition-colors"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to sign in
        </Link>
      </div>
    </AuthShell>
  );
}
