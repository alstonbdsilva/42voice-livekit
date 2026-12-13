"use client";

import { ArrowRight } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { otpStartApiV1AuthOtpStartPost } from "@/client/sdk.gen";
import type { OtpChallengeResponse } from "@/client/types.gen";
import { OtpCodeStep } from "@/components/auth/OtpCodeStep";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { detailFromError } from "@/lib/apiError";
import { authErrorDetail, storeSession } from "@/lib/auth/authFlow";

/** Sign in with an emailed code: email step, then the shared code step. */
export function EmailCodeSignIn() {
  const [email, setEmail] = useState("");
  const [challenge, setChallenge] = useState<OtpChallengeResponse | null>(null);
  const [loading, setLoading] = useState(false);

  const start = async (): Promise<OtpChallengeResponse | { error: string; retryAfter?: number }> => {
    const res = await otpStartApiV1AuthOtpStartPost({ body: { email, purpose: "signin" } });
    if (res.error || !res.data) {
      const d = authErrorDetail(res.error);
      if (d.code === "otp_rate_limited") {
        return {
          error: `Too many requests. Try again in ${d.retry_after ?? "a few"} seconds.`,
          retryAfter: d.retry_after,
        };
      }
      return { error: d.message || detailFromError(res.error, "Could not send the code") };
    }
    return res.data;
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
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
      <OtpCodeStep
        email={email}
        challengeId={challenge.challenge_id}
        resendAfter={challenge.resend_after}
        onResend={start}
        onBack={() => setChallenge(null)}
        allowTrustDevice
        onVerified={async (data) => {
          await storeSession(data);
          window.location.href = data.user.must_change_password ? "/auth/change-password" : "/after-sign-in";
        }}
      />
    );
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4 pt-1">
      <div className="space-y-1.5">
        <Label htmlFor="otp-email" className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
          EMAIL
        </Label>
        <Input
          id="otp-email"
          type="email"
          placeholder="you@company.com"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          className="h-10 text-sm"
          required
        />
      </div>
      <Button
        type="submit"
        className="w-full h-10 bg-zinc-950 text-white hover:bg-zinc-800 dark:bg-white dark:text-zinc-950 dark:hover:bg-zinc-200 font-medium text-sm flex items-center justify-center gap-2"
        disabled={loading}
      >
        {loading ? "Sending code..." : "Email me a code"}
        <ArrowRight className="h-4 w-4" />
      </Button>
    </form>
  );
}
