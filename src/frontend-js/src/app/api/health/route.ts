import { NextResponse } from "next/server";

import { backendPublicFetch } from "@/lib/server/backend";
import { ConfigError } from "@/lib/server/config";

export const dynamic = "force-dynamic";

/** Is the backend reachable from this server? Public on the backend (no key needed), so it also proves the wiring. */
export async function GET() {
  try {
    const response = await backendPublicFetch("/healthz");
    return NextResponse.json({ backend: response.ok ? "up" : "down" }, { status: response.ok ? 200 : 502 });
  } catch (error) {
    if (error instanceof ConfigError) {
      // Names the missing setting (never a value), so a wrong start-up is visible at once.
      return NextResponse.json({ error: error.message }, { status: 500 });
    }
    return NextResponse.json({ backend: "down" }, { status: 502 });
  }
}
