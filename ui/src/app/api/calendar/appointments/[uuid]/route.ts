import { NextRequest, NextResponse } from "next/server";

import { getServerBackendUrl } from "@/lib/apiClient";

export const dynamic = "force-dynamic";

export async function PATCH(
  req: NextRequest,
  { params }: { params: Promise<{ uuid: string }> }
) {
  try {
    const { uuid } = await params;
    const backendUrl = getServerBackendUrl();
    const body = await req.json();

    const auth = req.headers.get("authorization");
    const res = await fetch(`${backendUrl}/api/v1/calendar/appointments/${uuid}`, {
      method: "PATCH",
      headers: {
        "Content-Type": "application/json",
        ...(auth ? { Authorization: auth } : {}),
      },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    return NextResponse.json(data, { status: res.status });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : "Failed to update appointment";
    return NextResponse.json(
      { error: message },
      { status: 500 }
    );
  }
}

export async function DELETE(
  req: NextRequest,
  { params }: { params: Promise<{ uuid: string }> }
) {
  try {
    const { uuid } = await params;
    const backendUrl = getServerBackendUrl();
    const auth = req.headers.get("authorization");

    const res = await fetch(`${backendUrl}/api/v1/calendar/appointments/${uuid}`, {
      method: "DELETE",
      headers: auth ? { Authorization: auth } : undefined,
    });
    const data = await res.json();
    return NextResponse.json(data, { status: res.status });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : "Failed to delete appointment";
    return NextResponse.json(
      { error: message },
      { status: 500 }
    );
  }
}
