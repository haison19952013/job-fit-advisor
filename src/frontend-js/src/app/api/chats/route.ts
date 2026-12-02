import { NextResponse } from "next/server";

import { listChats } from "@/lib/server/api";
import { failure } from "@/lib/server/respond";

export const dynamic = "force-dynamic";

const RECENT_CHATS = 10;

/** The advisor chats for the sidebar list: newest first as the backend orders them, advisor only. */
export async function GET() {
  try {
    const chats = (await listChats()).filter((chat) => chat.agent === "advisor").slice(0, RECENT_CHATS);
    return NextResponse.json(chats.map((c) => ({ id: c.session_id, created: c.created, title: c.title })));
  } catch (error) {
    return failure(error);
  }
}
