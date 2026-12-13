"use client";

import { Loader2 } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";

import { oauthExchangeApiV1AuthOauthExchangePost } from "@/client/sdk.gen";
import type { AuthResponse, OtpRequiredResponse } from "@/client/types.gen";
import { AuthShell } from "@/components/auth/AuthShell";
import { OtpCodeStep } from "@/components/auth/OtpCodeStep";
import { isOtpRequired, safeReturnTo, storeSession } from "@/lib/auth/authFlow";

const FAILED = "/auth/login?error=oauth_failed";

function Complete() {
  const params = useSearchParams();
  const started = useRef(false);
  const returnTo = useRef("/");
  // Provider sign-in was fine but this browser is not trusted: emailed code.
  const [challenge, setChallenge] = useState<OtpRequiredResponse | null>(null);

  const finish = async (data: AuthResponse) => {
    await storeSession(data);
    // Full navigation (like password login) so the auth context reads the fresh cookies.
    window.location.replace(data.user.must_change_password ? "/auth/change-password" : returnTo.current);
  };

  useEffect(() => {
    // The one-time code can be exchanged only once (React strict mode runs effects twice).
    if (started.current) return;
    started.current = true;

    const code = params.get("code");
    returnTo.current = safeReturnTo(params.get("return_to"));
    // Keep the one-time code out of analytics pageviews and history.
    window.history.replaceState(null, "", "/auth/oauth/complete");
    if (!code) {
      window.location.replace(FAILED);
      return;
    }
    oauthExchangeApiV1AuthOauthExchangePost({ body: { code } })
      .then(async (res) => {
        if (res.error || !res.data) {
          window.location.replace(FAILED);
          return;
        }
        if (isOtpRequired(res.data)) {
          setChallenge(res.data);
          return;
        }
        await finish(res.data);
      })
      .catch(() => window.location.replace(FAILED));
  }, [params]);

  if (challenge) {
    return (
      <AuthShell>
        <OtpCodeStep
          email=""
          challengeId={challenge.challenge_id}
          resendAfter={challenge.resend_after}
          // A new code needs a new provider sign-in.
          onResend={async () => ({ error: "Go back and sign in again to get a new code." })}
          onBack={() => window.location.replace("/auth/login")}
          onVerified={finish}
          allowTrustDevice
        />
      </AuthShell>
    );
  }

  return (
    <div className="flex min-h-screen items-center justify-center" role="status" aria-live="polite">
      <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" aria-hidden />
      <span className="sr-only">Signing you in...</span>
    </div>
  );
}

export default function OAuthCompletePage() {
  return (
    <Suspense>
      <Complete />
    </Suspense>
  );
}
