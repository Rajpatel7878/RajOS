import { NextResponse } from "next/server";

import { DEFAULT_REGION_CODE, PHONE_REGIONS } from "@/lib/phone-regions";

const BACKEND_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";

// Returns each region's daily sign-in number quota. Falls back to the static
// catalog (without live usage) when the backend is unreachable.
export async function GET() {
  try {
    const backendRes = await fetch(`${BACKEND_URL}/auth/phone/regions`, {
      cache: "no-store",
      signal: AbortSignal.timeout(5000),
    });

    if (backendRes.ok) {
      const data = await backendRes.json();
      return NextResponse.json(data);
    }
  } catch {
    // Backend offline — serve the static catalog below.
  }

  return NextResponse.json({
    default_region: DEFAULT_REGION_CODE,
    regions: PHONE_REGIONS,
    offline: true,
  });
}
