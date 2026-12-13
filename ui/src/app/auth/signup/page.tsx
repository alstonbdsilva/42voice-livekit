"use client";

import { ArrowRight, Eye, EyeOff } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { otpStartApiV1AuthOtpStartPost, signupApiV1AuthSignupPost } from "@/client/sdk.gen";
import type { OtpChallengeResponse } from "@/client/types.gen";
import { AuthShell } from "@/components/auth/AuthShell";
import { OAuthButtons } from "@/components/auth/OAuthButtons";
import { OtpCodeStep } from "@/components/auth/OtpCodeStep";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { detailFromError } from "@/lib/apiError";
import { authErrorDetail, storeSession } from "@/lib/auth/authFlow";

type StartResult = OtpChallengeResponse | { error: string; retryAfter?: number };

export default function SignupPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [codeOnly, setCodeOnly] = useState(false);
  const [name, setName] = useState("");
  const [challenge, setChallenge] = useState<OtpChallengeResponse | null>(null);
  const [emailTaken, setEmailTaken] = useState(false);

  // Sends the code for whichever signup path is active; also used for "resend".
  const start = async (): Promise<StartResult> => {
    const res = codeOnly
      ? await otpStartApiV1AuthOtpStartPost({
          body: { email, purpose: "signup", name: name.trim() || null },
        })
      : await signupApiV1AuthSignupPost({ body: { email, password } });
    if (res.error || !res.data) {
      const d = authErrorDetail(res.error);
      if (d.code === "email_taken") {
        setEmailTaken(true);
        return { error: "An account with this email already exists." };
      }
      if (d.code === "rate_limited" || d.code === "otp_rate_limited") {
        return {
          error: `Too many requests. Try again in ${d.retry_after ?? "a few"} seconds.`,
          retryAfter: d.retry_after,
        };
      }
      return { error: d.message || detailFromError(res.error, "Signup failed") };
    }
    return res.data;
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setEmailTaken(false);

    if (!codeOnly && password.length < 8) {
      toast.error("Password must be at least 8 characters");
      return;
    }

    if (!codeOnly && password !== confirmPassword) {
      toast.error("Passwords do not match");
      return;
    }

    setLoading(true);

    try {
      const res = await start();
      if ("error" in res) toast.error(res.error);
      else setChallenge(res);
    } catch {
      toast.error("An error occurred. Please try again.");
    } finally {
      setLoading(false);
    }
  };

  if (challenge) {
    return (
      <AuthShell>
        <div className="space-y-2">
          <div className="text-[11px] font-semibold tracking-wider uppercase text-muted-foreground">
            VERIFY EMAIL
          </div>
          <h1 className="text-2xl font-bold tracking-tight text-foreground">Enter your code</h1>
        </div>
        <OtpCodeStep
          email={email}
          challengeId={challenge.challenge_id}
          resendAfter={challenge.resend_after}
          onResend={start}
          onBack={() => setChallenge(null)}
          onVerified={async (data) => {
            await storeSession(data);
            window.location.href = "/after-sign-in";
          }}
        />
      </AuthShell>
    );
  }

  return (
    <AuthShell>
      <div className="space-y-2">
        <div className="text-[11px] font-semibold tracking-wider uppercase text-muted-foreground">
          CREATE ACCOUNT
        </div>
        <h1 className="text-2xl font-bold tracking-tight text-foreground">
          Create your portal
        </h1>
        <p className="text-sm text-muted-foreground">
          Enter your details to create your 42Voice workspace.
        </p>
      </div>

      <form onSubmit={handleSubmit} className="space-y-4 pt-2">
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

        {codeOnly ? (
          <div className="space-y-1.5">
            <Label htmlFor="name" className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
              NAME (OPTIONAL)
            </Label>
            <Input
              id="name"
              type="text"
              placeholder="Your name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="h-10 text-sm"
            />
          </div>
        ) : (
          <>
        <div className="space-y-1.5">
          <Label htmlFor="password" className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
            PASSWORD
          </Label>
          <div className="relative">
            <Input
              id="password"
              type={showPassword ? "text" : "password"}
              placeholder="At least 8 characters"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="h-10 text-sm pr-10"
              required
              minLength={8}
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

        <div className="space-y-1.5">
          <Label htmlFor="confirmPassword" className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
            CONFIRM PASSWORD
          </Label>
          <div className="relative">
            <Input
              id="confirmPassword"
              type={showConfirmPassword ? "text" : "password"}
              placeholder="Confirm your password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              className="h-10 text-sm pr-10"
              required
              minLength={8}
            />
            <button
              type="button"
              onClick={() => setShowConfirmPassword(!showConfirmPassword)}
              className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground focus:outline-none"
              tabIndex={-1}
            >
              {showConfirmPassword ? (
                <EyeOff className="h-4 w-4" />
              ) : (
                <Eye className="h-4 w-4" />
              )}
            </button>
          </div>
        </div>

          </>
        )}

        <Button
          type="submit"
          className="w-full h-10 bg-zinc-950 text-white hover:bg-zinc-800 dark:bg-white dark:text-zinc-950 dark:hover:bg-zinc-200 font-medium text-sm flex items-center justify-center gap-2"
          disabled={loading}
        >
          {loading ? "Sending code..." : codeOnly ? "Email me a code" : "Create account"}
          <ArrowRight className="h-4 w-4" />
        </Button>
      </form>

      {emailTaken && (
        <p role="alert" className="text-center text-sm text-destructive">
          An account with this email already exists.{" "}
          <Link href="/auth/login" className="font-semibold underline-offset-4 hover:underline">
            Sign in instead
          </Link>
        </p>
      )}

      <button
        type="button"
        onClick={() => setCodeOnly(!codeOnly)}
        className="block w-full text-center text-xs text-muted-foreground hover:text-foreground hover:underline"
      >
        {codeOnly ? "Sign up with a password instead" : "Sign up with an email code only (no password)"}
      </button>

      <OAuthButtons />

      <p className="text-center text-xs text-muted-foreground pt-2">
        Already have an account?{" "}
        <Link href="/auth/login" className="font-semibold text-foreground underline-offset-4 hover:underline">
          Sign in
        </Link>
      </p>
    </AuthShell>
  );
}

