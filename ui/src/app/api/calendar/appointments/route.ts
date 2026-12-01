import { NextRequest, NextResponse } from "next/server";

import { getServerBackendUrl } from "@/lib/apiClient";

export const dynamic = "force-dynamic";

export async function GET(req: NextRequest) {
  try {
    const backendUrl = getServerBackendUrl();
    const query = req.nextUrl.searchParams.toString();
    const url = `${backendUrl}/api/v1/calendar/appointments${query ? `?${query}` : ""}`;

    // The backend scopes appointments to the signed-in user, so pass the token on.
    const auth = req.headers.get("authorization");
    const res = await fetch(url, {
      cache: "no-store",
      headers: auth ? { Authorization: auth } : undefined,
    });
    const data = await res.json();
    return NextResponse.json(data, { status: res.status });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : "Failed to fetch appointments";
    return NextResponse.json(
      { error: message },
      { status: 500 }
    );
  }
}

export async function POST(req: NextRequest) {
  try {
    const backendUrl = getServerBackendUrl();
    const body = await req.json();

    const auth = req.headers.get("authorization");
    const res = await fetch(`${backendUrl}/api/v1/calendar/appointments`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(auth ? { Authorization: auth } : {}),
      },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    return NextResponse.json(data, { status: res.status });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : "Failed to create appointment";
    return NextResponse.json(
      { error: message },
      { status: 500 }
    );
  }
}
