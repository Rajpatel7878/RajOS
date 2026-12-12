import { NextResponse } from "next/server";

const BACKEND_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";

// OTPs are generated and delivered by the FastAPI backend so that a real SMS is
// sent to the number. There is deliberately no local/fake code generation here.
export async function POST(request: Request) {
  try {
    const body = await request.json();
    const phone = String(body.phone || "").trim();
    const region = body.region ? String(body.region).trim().toUpperCase() : undefined;

    if (!phone) {
      return NextResponse.json({ detail: "Phone number is required" }, { status: 400 });
    }

    const backendRes = await fetch(`${BACKEND_URL}/auth/phone/send-otp`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ phone, region }),
      signal: AbortSignal.timeout(20000),
    }).catch(() => null);

    if (!backendRes) {
      return NextResponse.json(
        { detail: "Verification service is unavailable. Please try again shortly." },
        { status: 503 }
      );
    }

    const data = await backendRes.json().catch(() => ({}));
    return NextResponse.json(data, { status: backendRes.status });
  } catch (err) {
    console.error("send-otp route error:", err);
    return NextResponse.json(
      { detail: err instanceof Error ? err.message : "Failed to process request" },
      { status: 500 }
    );
  }
}
