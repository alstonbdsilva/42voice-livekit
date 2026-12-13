"use client";

import { Laptop, Loader2, LogOut, ShieldCheck } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import {
  listDevicesApiV1AuthDevicesGet,
  listSessionsApiV1AuthSessionsGet,
  revokeAllSessionsApiV1AuthSessionsRevokeAllPost,
  revokeDeviceApiV1AuthDevicesDeviceIdDelete,
  revokeSessionApiV1AuthSessionsSessionIdDelete,
} from "@/client/sdk.gen";
import type { TrustedDeviceResponse, UserSessionResponse } from "@/client/types.gen";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { detailFromError } from "@/lib/apiError";
import { useAuth } from "@/lib/auth";

function when(iso: string): string {
  return new Date(iso).toLocaleString();
}

/** Settings > Profile & Security: trusted devices and signed-in sessions. */
export function DevicesAndSessionsSection() {
  const { user, loading: authLoading, logout } = useAuth();
  const hasFetched = useRef(false);
  const [devices, setDevices] = useState<TrustedDeviceResponse[]>([]);
  const [sessions, setSessions] = useState<UserSessionResponse[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    const [d, s] = await Promise.all([listDevicesApiV1AuthDevicesGet(), listSessionsApiV1AuthSessionsGet()]);
    if (d.error || s.error) {
      setError(detailFromError(d.error ?? s.error, "Could not load devices and sessions"));
    } else {
      setError(null);
      setDevices(d.data ?? []);
      setSessions(s.data ?? []);
    }
    setLoading(false);
  }, []);

  useEffect(() => {
    if (authLoading || !user || hasFetched.current) return;
    hasFetched.current = true;
    void load();
  }, [authLoading, user, load]);

  const revokeDevice = async (device: TrustedDeviceResponse) => {
    setBusy(device.id);
    const res = await revokeDeviceApiV1AuthDevicesDeviceIdDelete({ path: { device_id: device.id } });
    setBusy(null);
    if (res.error) {
      toast.error(detailFromError(res.error, "Could not remove the device"));
      return;
    }
    toast.success(
      device.current
        ? "This browser is no longer trusted."
        : "Device removed. It will need a code at its next sign-in.",
    );
    await load();
  };

  const revokeSession = async (session: UserSessionResponse) => {
    if (session.current) {
      await logout();
      return;
    }
    setBusy(session.id);
    const res = await revokeSessionApiV1AuthSessionsSessionIdDelete({ path: { session_id: session.id } });
    setBusy(null);
    if (res.error) {
      toast.error(detailFromError(res.error, "Could not sign out that session"));
      return;
    }
    toast.success("Session signed out.");
    await load();
  };

  const revokeAll = async () => {
    setBusy("all");
    const res = await revokeAllSessionsApiV1AuthSessionsRevokeAllPost();
    setBusy(null);
    if (res.error) {
      toast.error(detailFromError(res.error, "Could not sign out the other sessions"));
      return;
    }
    toast.success("Signed out everywhere else. Every device will need a code at its next sign-in.");
    await load();
  };

  return (
    <Card className="border border-zinc-200 dark:border-zinc-800">
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <ShieldCheck className="h-5 w-5" /> Devices &amp; Sessions
        </CardTitle>
        <CardDescription>
          Trusted devices skip the emailed sign-in code for 30 days. Remove one to require a code again.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        {loading ? (
          <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" aria-label="Loading" />
        ) : error ? (
          <p role="alert" className="text-sm text-destructive">{error}</p>
        ) : (
          <>
            <div className="space-y-2">
              <h3 className="text-sm font-semibold">Trusted devices</h3>
              {devices.length === 0 ? (
                <p className="text-sm text-muted-foreground">No trusted devices.</p>
              ) : (
                <ul className="divide-y rounded-md border">
                  {devices.map((d) => (
                    <li key={d.id} className="flex items-center justify-between gap-4 p-3">
                      <div className="flex items-center gap-3 min-w-0">
                        <Laptop className="h-4 w-4 shrink-0 text-muted-foreground" />
                        <div className="min-w-0">
                          <div className="text-sm font-medium truncate">
                            {d.label || "Unknown browser"}{" "}
                            {d.current && <Badge variant="secondary">This browser</Badge>}
                          </div>
                          <div className="text-xs text-muted-foreground">
                            Last used {when(d.last_seen_at)}
                            {d.last_country ? ` · ${d.last_country}` : ""}
                          </div>
                        </div>
                      </div>
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={busy !== null}
                        onClick={() => revokeDevice(d)}
                      >
                        {busy === d.id ? <Loader2 className="h-4 w-4 animate-spin" /> : "Remove"}
                      </Button>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="space-y-2">
              <div className="flex items-center justify-between gap-4">
                <h3 className="text-sm font-semibold">Signed-in sessions</h3>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={busy !== null || sessions.every((s) => s.current)}
                  onClick={revokeAll}
                >
                  {busy === "all" ? (
                    <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                  ) : (
                    <LogOut className="h-4 w-4 mr-2" />
                  )}
                  Sign out everywhere else
                </Button>
              </div>
              {sessions.length === 0 ? (
                <p className="text-sm text-muted-foreground">No active sessions.</p>
              ) : (
                <ul className="divide-y rounded-md border">
                  {sessions.map((s) => (
                    <li key={s.id} className="flex items-center justify-between gap-4 p-3">
                      <div className="min-w-0">
                        <div className="text-sm font-medium truncate">
                          {s.label} {s.current && <Badge variant="secondary">This session</Badge>}
                        </div>
                        <div className="text-xs text-muted-foreground">
                          Last active {when(s.last_used_at)}
                          {s.ip ? ` · ${s.ip}` : ""}
                        </div>
                      </div>
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={busy !== null}
                        onClick={() => revokeSession(s)}
                      >
                        {busy === s.id ? <Loader2 className="h-4 w-4 animate-spin" /> : "Sign out"}
                      </Button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}
