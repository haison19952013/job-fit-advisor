"""Smoke test (`preflight --smoke`): use the running stack once, the way a real user would.

1. memory round trip, no model: save a synthetic note for a throwaway user, find it, delete it;
2. a chat turn: the model answers a trivial message;
3. a tool call: the model uses `list_my_files`, and the audit log shows the harness allowed it.

It never uploads a document, sends mail or touches approvals. Steps 2 and 3 spend a few model calls;
choose the model on the command line (MODELS__ADVISOR, MODELS__SCORING ...), as for the evals.
"""

from src.config import Settings
from src.deployment.checks import Check, fail, okay
from src.frontend.client import BackendClient

THROWAWAY_USER = "preflight-smoke"
NOTE = "Preflight smoke test: the user prefers tea over coffee."


def memory_round_trip(s: Settings) -> Check:
    name = "smoke: memory save, recall, delete"
    if not s.qdrant_url:
        return okay(name, False, "skipped (memory is off)")
    from src.backend.services.vector_memory import notes

    try:
        notes.warm()
        store = notes.get()
        saved = store.add(THROWAWAY_USER, "preference", NOTE, None)
        try:
            found = store.search(THROWAWAY_USER, "tea or coffee preference")
            if not found or found[0]["note"] != NOTE:
                return fail(name, True, "the saved note was not found again", "check the embedder")
        finally:
            store.delete(THROWAWAY_USER, saved["id"])
        if store.list(THROWAWAY_USER):
            return fail(name, True, "the note was not deleted", "check Qdrant")
    except Exception as e:  # noqa: BLE001 - any failure is the answer
        return fail(name, True, f"{type(e).__name__}: {e}", "is Qdrant up? is the model cached?")
    return okay(name, True, "saved, found by meaning, deleted")


def chat_and_tool(s: Settings, base_url: str) -> list[Check]:
    key = s.user_api_key.get_secret_value() if s.user_api_key else ""
    client = BackendClient(base_url, api_key=key)
    reply_name, tool_name = "smoke: chat turn", "smoke: tool call through the harness"
    try:
        chat = client.new_chat()
        reply = client.chat_turn(chat, "Reply with the single word OK.")
    except Exception as e:  # noqa: BLE001
        return [fail(reply_name, True, f"{type(e).__name__}: {e}", "check the model key and log")]
    if not reply["text"].strip():
        return [fail(reply_name, True, "the model sent no text", "check the model and log")]
    out = [okay(reply_name, True, reply["text"].strip()[:40])]
    try:
        chat = client.new_chat()
        client.chat_turn(chat, "Use your tool to list the files attached to this chat.")
        calls = [i for i in client.chat_log(chat)["timeline"] if i.get("kind") == "tool_call"]
    except Exception as e:  # noqa: BLE001
        return [*out, fail(tool_name, True, f"{type(e).__name__}: {e}", "check the log")]
    listed = [c for c in calls if c["tool"] == "list_my_files"]
    if not listed:
        out.append(fail(tool_name, False, "the model did not call the tool", "try once more"))
    elif listed[0]["decision"] != "allow":
        code = listed[0]["code"]
        out.append(fail(tool_name, True, f"the harness denied it ({code})", "check user scopes"))
    else:
        out.append(okay(tool_name, True, "allowed and audited"))
    return out


def smoke_checks(s: Settings, base_url: str) -> list[Check]:
    return [memory_round_trip(s), *chat_and_tool(s, base_url)]
