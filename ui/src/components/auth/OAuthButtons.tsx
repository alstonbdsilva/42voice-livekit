"use client";

import { useEffect, useState } from "react";

import { oauthProvidersApiV1AuthOauthProvidersGet } from "@/client/sdk.gen";
import { Button } from "@/components/ui/button";
import { getBackendApiUrl } from "@/lib/apiClient";
import { safeReturnTo } from "@/lib/auth/authFlow";

const PROVIDERS = [
  { id: "google", label: "Google" },
  { id: "microsoft", label: "Microsoft" },
] as const;

/** Google / Microsoft buttons; renders nothing unless the backend reports a provider as configured. */
export function OAuthButtons({ returnTo = "/after-sign-in" }: { returnTo?: string }) {
  const [enabled, setEnabled] = useState<{ google: boolean; microsoft: boolean } | null>(null);

  useEffect(() => {
    oauthProvidersApiV1AuthOauthProvidersGet()
      .then((res) => setEnabled(res.data ?? null))
      .catch(() => setEnabled(null));
  }, []);

  const available = PROVIDERS.filter((p) => enabled?.[p.id]);
  if (available.length === 0) return null;

  const start = (id: string) => {
    window.location.href = `${getBackendApiUrl()}/api/v1/auth/oauth/${id}/start?return_to=${encodeURIComponent(safeReturnTo(returnTo))}`;
  };

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-3 text-[11px] uppercase tracking-wider text-muted-foreground">
        <span className="h-px flex-1 bg-border" />
        or
        <span className="h-px flex-1 bg-border" />
      </div>
      {available.map((p) => (
        <Button
          key={p.id}
          type="button"
          variant="outline"
          className="h-10 w-full text-sm font-medium"
          onClick={() => start(p.id)}
        >
          Continue with {p.label}
        </Button>
      ))}
    </div>
  );
}
