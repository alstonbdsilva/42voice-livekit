"use client";

import { useEffect, useRef, useState } from "react";

import { otpVerifyApiV1AuthOtpVerifyPost } from "@/client/sdk.gen";
import type { OtpAuthResponse, OtpChallengeResponse } from "@/client/types.gen";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { detailFromError } from "@/lib/apiError";
import { authErrorDetail } from "@/lib/auth/authFlow";

const LENGTH = 6;

type Props = {
  email: string;
  challengeId: string;
  resendAfter: number;
  /** Request a fresh code; resolve to the new challenge, or an error (with optional retryAfter seconds). */
  onResend: () => Promise<OtpChallengeResponse | { error: string; retryAfter?: number }>;
  onVerified: (data: OtpAuthResponse) => void | Promise<void>;
  /** Go back to the previous step ("use a different email" / "start again"). */
  onBack: () => void;
  /** Show "Trust this device" (sign-in only): skips the code on this browser for 30 days. */
  allowTrustDevice?: boolean;
};

export function OtpCodeStep({ email, challengeId, resendAfter, onResend, onVerified, onBack, allowTrustDevice }: Props) {
  const [digits, setDigits] = useState<string[]>(Array(LENGTH).fill(""));
  const [challenge, setChallenge] = useState(challengeId);
  const [error, setError] = useState<{ code?: string; message: string } | null>(null);
  const [countdown, setCountdown] = useState(resendAfter);
  const [busy, setBusy] = useState(false);
  const [trustDevice, setTrustDevice] = useState(false);
  const busyRef = useRef(false);
  const inputs = useRef<(HTMLInputElement | null)[]>([]);

  useEffect(() => {
    if (countdown <= 0) return;
    const t = setTimeout(() => setCountdown((c) => c - 1), 1000);
    return () => clearTimeout(t);
  }, [countdown]);

  const focus = (i: number) => inputs.current[Math.max(0, Math.min(LENGTH - 1, i))]?.focus();

  const verify = async (code: string) => {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError(null);
    try {
      const res = await otpVerifyApiV1AuthOtpVerifyPost({
        body: allowTrustDevice
          ? { challenge_id: challenge, code, trust_device: trustDevice }
          : { challenge_id: challenge, code },
      });
      if (res.error || !res.data) {
        const d = authErrorDetail(res.error);
        let message: string;
        if (d.code === "otp_invalid") {
          message =
            d.attempts_left != null
              ? `Incorrect code. ${d.attempts_left} attempt${d.attempts_left === 1 ? "" : "s"} left.`
              : "Incorrect code.";
        } else if (d.code === "otp_expired") {
          message = "This code has expired. Request a new one.";
          setCountdown(0);
        } else if (d.code === "otp_locked") {
          message = "Too many incorrect attempts. Please start again.";
        } else {
          message = d.message || detailFromError(res.error, "Verification failed");
        }
        setError({ code: d.code, message });
        setDigits(Array(LENGTH).fill(""));
        return;
      }
      await onVerified(res.data);
    } catch {
      setError({ message: "An error occurred. Please try again." });
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };

  // Inputs are disabled while verifying, which drops focus; refocus once they re-enable.
  useEffect(() => {
    if (!busy && digits.every((d) => !d)) focus(0);
  }, [busy, digits]);

  // Write `chars` into the boxes starting at `start`; submit once all six are filled.
  const fill = (start: number, chars: string) => {
    const next = [...digits];
    let i = start;
    for (const c of chars) {
      if (i >= LENGTH) break;
      next[i++] = c;
    }
    setDigits(next);
    focus(i);
    if (next.every(Boolean)) void verify(next.join(""));
  };

  const handleChange = (i: number, raw: string) => {
    let value = raw.replace(/\D/g, "");
    // Typing into a filled box yields two chars; keep the new one.
    if (raw.length === 2 && digits[i]) value = value.slice(-1);
    if (!value) {
      const next = [...digits];
      next[i] = "";
      setDigits(next);
      return;
    }
    fill(i, value);
  };

  const handleKeyDown = (i: number, e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Backspace" && !digits[i] && i > 0) {
      e.preventDefault();
      const next = [...digits];
      next[i - 1] = "";
      setDigits(next);
      focus(i - 1);
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      focus(i - 1);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      focus(i + 1);
    }
  };

  const handlePaste = (i: number, e: React.ClipboardEvent<HTMLInputElement>) => {
    e.preventDefault();
    const pasted = e.clipboardData.getData("text").replace(/\D/g, "");
    if (!pasted) return;
    // A full code always lands from the first box; a partial paste fills from here.
    fill(pasted.length >= LENGTH ? 0 : i, pasted);
  };

  const handleResend = async () => {
    setError(null);
    const res = await onResend();
    if ("error" in res) {
      setError({ message: res.error });
      if (res.retryAfter) setCountdown(res.retryAfter);
      return;
    }
    setChallenge(res.challenge_id);
    setCountdown(res.resend_after);
    setDigits(Array(LENGTH).fill(""));
    focus(0);
  };

  const locked = error?.code === "otp_locked";

  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground">
        We sent a 6-digit code to{" "}
        {email ? <span className="font-medium text-foreground">{email}</span> : "your email"}.
      </p>

      <div role="group" aria-label="6-digit verification code" className="flex gap-2">
        {digits.map((d, i) => (
          <input
            key={i}
            ref={(el) => {
              inputs.current[i] = el;
            }}
            value={d}
            inputMode="numeric"
            autoComplete={i === 0 ? "one-time-code" : "off"}
            aria-label={`Digit ${i + 1} of ${LENGTH}`}
            aria-invalid={error ? true : undefined}
            disabled={busy || locked}
            onChange={(e) => handleChange(i, e.target.value)}
            onKeyDown={(e) => handleKeyDown(i, e)}
            onPaste={(e) => handlePaste(i, e)}
            onFocus={(e) => e.target.select()}
            className="h-12 w-full min-w-0 rounded-md border border-input bg-transparent text-center text-lg font-semibold shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:opacity-50"
          />
        ))}
      </div>

      {allowTrustDevice && (
        <div className="flex items-center gap-2">
          <Checkbox
            id="trust-device"
            checked={trustDevice}
            onCheckedChange={(v) => setTrustDevice(v === true)}
            disabled={busy || locked}
          />
          <Label htmlFor="trust-device" className="text-sm font-normal text-muted-foreground">
            Trust this device for 30 days
          </Label>
        </div>
      )}

      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error.message}
        </p>
      )}

      <div className="flex items-center justify-between text-xs">
        <button
          type="button"
          onClick={onBack}
          className="text-muted-foreground hover:text-foreground hover:underline"
        >
          {locked ? "Start again" : "Use a different email"}
        </button>
        <Button
          type="button"
          variant="link"
          size="sm"
          className="h-auto p-0 text-xs"
          disabled={busy || locked || countdown > 0}
          onClick={handleResend}
        >
          {countdown > 0 ? `Resend code in ${countdown}s` : "Resend code"}
        </Button>
      </div>
    </div>
  );
}
