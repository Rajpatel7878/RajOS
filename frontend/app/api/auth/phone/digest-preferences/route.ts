import { NextResponse } from "next/server";

const BACKEND_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";

const CHANNELS = new Set(["notifications", "voice", "both"]);
const LEGACY: Record<string, string> = { sms: "notifications", call: "voice", local: "notifications" };

function authHeaders(request: Request): Record<string, string> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const authorization = request.headers.get("authorization");
  if (authorization) headers.Authorization = authorization;
  return headers;
}

// Daily task delivery settings (on/off + local notification, voice, or both).
export async function GET(request: Request) {
  try {
    const backendRes = await fetch(`${BACKEND_URL}/auth/phone/digest-preferences`, {
      headers: authHeaders(request),
      cache: "no-store",
      signal: AbortSignal.timeout(8000),
    }).catch(() => null);

    if (!backendRes) {
      return NextResponse.json(
        { detail: "Delivery settings service is unavailable. Please try again shortly." },
        { status: 503 }
      );
    }

    const data = await backendRes.json().catch(() => ({}));
    return NextResponse.json(data, { status: backendRes.status });
  } catch (err) {
    console.error("digest-preferences GET error:", err);
    return NextResponse.json(
      { detail: err instanceof Error ? err.message : "Failed to load delivery settings" },
      { status: 500 }
    );
  }
}

export async function PUT(request: Request) {
  try {
    const body = await request.json().catch(() => ({}));
    const enabled = Boolean(body.enabled);
    const requested = String(body.channel || "both").trim().toLowerCase();
    const channel = LEGACY[requested] || requested;

    if (!CHANNELS.has(channel)) {
      return NextResponse.json(
        { detail: "Channel must be one of: notifications, voice, both" },
        { status: 400 }
      );
    }

    const backendRes = await fetch(`${BACKEND_URL}/auth/phone/digest-preferences`, {
      method: "PUT",
      headers: authHeaders(request),
      body: JSON.stringify({ enabled, channel }),
      signal: AbortSignal.timeout(8000),
    }).catch(() => null);

    if (!backendRes) {
      return NextResponse.json(
        { detail: "Delivery settings service is unavailable. Please try again shortly." },
        { status: 503 }
      );
    }

    const data = await backendRes.json().catch(() => ({}));
    return NextResponse.json(data, { status: backendRes.status });
  } catch (err) {
    console.error("digest-preferences PUT error:", err);
    return NextResponse.json(
      { detail: err instanceof Error ? err.message : "Failed to save delivery settings" },
      { status: 500 }
    );
  }
}
