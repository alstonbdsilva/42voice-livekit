import { NextRequest, NextResponse } from "next/server";

import { getServerBackendUrl } from "@/lib/apiClient";

export const dynamic = "force-dynamic";

export async function POST(req: NextRequest) {
  try {
    const backendUrl = getServerBackendUrl();
    const body = await req.json().catch(() => ({}));

    const res = await fetch(`${backendUrl}/api/v1/calendar/book`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    return NextResponse.json(data, { status: res.status });
  } catch (e: unknown) {
    const message = e instanceof Error ? e.message : "Failed to book appointment";
    return NextResponse.json(
      { error: message },
      { status: 500 }
    );
  }
}

export async function GET() {
  return NextResponse.json({
    status: "active",
    service: "42voice Calendar Booking API",
    endpoint: "/api/calendar/book",
  });
}
