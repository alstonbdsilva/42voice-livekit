"use client";

import { ArrowRight, Eye, EyeOff } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { loginApiV1AuthLoginPost } from "@/client/sdk.gen";
import type { AuthResponse, OtpChallengeResponse } from "@/client/types.gen";
import { AuthShell } from "@/components/auth/AuthShell";
import { OAuthButtons } from "@/components/auth/OAuthButtons";
import { OtpCodeStep } from "@/components/auth/OtpCodeStep";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { detailFromError } from "@/lib/apiError";
import { authErrorDetail, isOtpRequired, storeSession } from "@/lib/auth/authFlow";

import { EmailCodeSignIn } from "./EmailCodeSignIn";

const OAUTH_ERRORS: Record<string, string> = {
  oauth_failed: "Sign-in with that provider failed. Please try again.",
  oauth_state_mismatch: "Your sign-in session expired or was interrupted. Please try again.",
  email_unverified_at_provider: "Your email address is not verified with that provider. Verify it there and try again.",
  developer_password_only: "Developer accounts must sign in with email and password.",
  account_disabled: "Your account has been disabled. Please contact your administrator.",
  account_unverified: "Sign in with an email code first to confirm this address, then link Google/Microsoft.",
  signup_disabled: "New sign-ups are currently closed. Sign in with an existing account.",
};

export function LoginForm({ signupEnabled }: { signupEnabled: boolean }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [oauthError, setOauthError] = useState<string | null>(null);
  // Password was right on an untrusted browser: the emailed-code step.
  const [challenge, setChallenge] = useState<OtpChallengeResponse | null>(null);

  // Sent here by the session check when an admin disabled the account.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("reason") === "disabled") {
      toast.error("Your account has been disabled. Please contact your administrator.");
    }
    const code = params.get("error");
    if (code) setOauthError(OAUTH_ERRORS[code] ?? OAUTH_ERRORS.oauth_failed);
  }, []);

  const finishSignIn = async (data: AuthResponse) => {
    await storeSession(data);
    window.location.href = data.user.must_change_password ? "/auth/change-password" : "/after-sign-in";
  };

  // Logging in again with the same password emails a fresh code.
  const resendCode = async (): Promise<OtpChallengeResponse | { error: string; retryAfter?: number }> => {
    const res = await loginApiV1AuthLoginPost({ body: { email, password } });
    if (res.error || !res.data) {
      const d = authErrorDetail(res.error);
      return {
        error: d.message || detailFromError(res.error, "Could not send a new code"),
        retryAfter: d.retry_after,
      };
    }
    if (!isOtpRequired(res.data)) {
      await finishSignIn(res.data);
      return { error: "Signing you in..." };
    }
    return res.data;
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);

    try {
      const res = await loginApiV1AuthLoginPost({
        body: { email, password },
      });

      if (res.error || !res.data) {
        const d = authErrorDetail(res.error);
        toast.error(d.message || detailFromError(res.error, "Login failed"));
        return;
      }

      if (isOtpRequired(res.data)) {
        setChallenge(res.data);
        return;
      }
      await finishSignIn(res.data);
    } catch {
      toast.error("An error occurred. Please try again.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <AuthShell>
      <div className="space-y-2">
        <div className="text-[11px] font-semibold tracking-wider uppercase text-muted-foreground">
          SIGN IN
        </div>
        <h1 className="text-2xl font-bold tracking-tight text-foreground">
          Access your portal
        </h1>
        <p className="text-sm text-muted-foreground">
          Use your 42Voice credentials to continue.
        </p>
      </div>

      {oauthError && (
        <p role="alert" className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive">
          {oauthError}
        </p>
      )}

      <Tabs defaultValue="password" className="gap-4 pt-1">
        <TabsList className="grid w-full grid-cols-2">
          <TabsTrigger value="password">Password</TabsTrigger>
          <TabsTrigger value="code">Email code</TabsTrigger>
        </TabsList>

        <TabsContent value="password">
      {challenge ? (
        <OtpCodeStep
          email={email}
          challengeId={challenge.challenge_id}
          resendAfter={challenge.resend_after}
          onResend={resendCode}
          onBack={() => setChallenge(null)}
          onVerified={finishSignIn}
          allowTrustDevice
        />
      ) : (
      <form onSubmit={handleSubmit} className="space-y-4 pt-1">
        <div className="space-y-1.5">
          <Label htmlFor="email" className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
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
          />
        </div>

        <div className="space-y-1.5">
          <div className="flex items-center justify-between">
            <Label htmlFor="password" className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
              PASSWORD
            </Label>
            <Link
              href="/auth/forgot-password"
              className="text-xs text-muted-foreground hover:text-foreground hover:underline"
            >
              Forgot?
            </Link>
          </div>
          <div className="relative">
            <Input
              id="password"
              type={showPassword ? "text" : "password"}
              placeholder="••••••••"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="h-10 text-sm pr-10"
              required
            />
            <button
              type="button"
              onClick={() => setShowPassword(!showPassword)}
              className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground focus:outline-none"
              tabIndex={-1}
            >
              {showPassword ? (
                <EyeOff className="h-4 w-4" />
              ) : (
                <Eye className="h-4 w-4" />
              )}
            </button>
          </div>
        </div>

        <Button
          type="submit"
          className="w-full h-10 bg-zinc-950 text-white hover:bg-zinc-800 dark:bg-white dark:text-zinc-950 dark:hover:bg-zinc-200 font-medium text-sm flex items-center justify-center gap-2"
          disabled={loading}
        >
          {loading ? "Signing in..." : "Sign in"}
          <ArrowRight className="h-4 w-4" />
        </Button>
      </form>
      )}
        </TabsContent>

        <TabsContent value="code">
          <EmailCodeSignIn />
        </TabsContent>
      </Tabs>

      <OAuthButtons />

      {signupEnabled && (
        <p className="text-center text-xs text-muted-foreground pt-2">
          Don&apos;t have an account?{" "}
          <Link href="/auth/signup" className="font-semibold text-foreground underline-offset-4 hover:underline">
            Sign up
          </Link>
        </p>
      )}
    </AuthShell>
  );
}

