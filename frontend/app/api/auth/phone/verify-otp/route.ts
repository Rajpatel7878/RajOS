import { NextResponse } from "next/server";

const BACKEND_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";

// Verification is performed by the FastAPI backend against the OTP it sent.
export async function POST(request: Request) {
  try {
    const body = await request.json();
    const phone = String(body.phone || "").trim();
    const otp = String(body.otp || "").trim();
    const region = body.region ? String(body.region).trim().toUpperCase() : undefined;

    if (!phone || !otp) {
      return NextResponse.json(
        { detail: "Phone and verification code are required" },
        { status: 400 }
      );
    }

    const backendRes = await fetch(`${BACKEND_URL}/auth/phone/verify-otp`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ phone, otp, region }),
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
    console.error("verify-otp route error:", err);
    return NextResponse.json(
      { detail: err instanceof Error ? err.message : "Verification error" },
      { status: 500 }
    );
  }
}
