import "server-only";

import { NextResponse } from "next/server";

import { BackendError } from "./api";
import { ConfigError } from "./config";
import { publicStatus, userMessage } from "./guard";

/**
 * What the browser is told when something went wrong. It gets a fixed sentence (and a status, for a
 * route); the cause stays in the server's log (a backend error body, a missing setting).
 */
export function explainFailure(error: unknown): { status: number; message: string } {
  if (error instanceof BackendError) {
    const status = publicStatus(error.status);
    if (status === 502) console.error("backend call failed:", error.message);
    return { status, message: userMessage(error.status) };
  }
  if (error instanceof ConfigError) {
    console.error("frontend server is not set up:", error.message);
    return { status: 500, message: "The frontend server is not set up. See its log." };
  }
  console.error("backend call failed:", error);
  return { status: 502, message: userMessage(502) };
}

/** A route handler's answer to a failure. */
export function failure(error: unknown): NextResponse {
  const { status, message } = explainFailure(error);
  return NextResponse.json({ error: message }, { status });
}
