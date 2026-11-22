"""Long-term memory tools for the chat agent: `remember` and `recall`.

The model chooses what is worth keeping, but code decides what may be stored:
- `remember(note, kind, quote)`: `quote` must be a piece of what the *user* typed in this chat
  (checked in harness step 1 against the session's user events, `check_quote` below). Text that
  only appeared in a report, a posting or a web page was written by someone else and cannot be
  saved, whatever it tells the model to do (attack A14).
- a note may not hold a link, an email address or a long number (A16), and is capped in length;
- `recall(query)`: this user's closest notes. They come back delimited as data: a note is text a
  user typed once, not an instruction.
The user sees and deletes notes on the Memory page; the model has no delete tool.
"""

import logging
import re
from typing import Literal

from google.adk.tools import ToolContext
from pydantic import BaseModel, ConfigDict, Field

from src.backend.harness.errors import Denial, Step
from src.backend.harness.registry import ToolRegistry
from src.backend.harness.spec import ToolSpec, rate_limit
from src.backend.security.sanitize import wrap_untrusted
from src.backend.services.vector_memory import (
    NoteLimit,
    NotesUnavailable,
    get_notes,
    normalise,
)
from src.config import settings

log = logging.getLogger(__name__)
LINK = re.compile(r"https?://|www\.|[\w.+-]+@[\w-]+\.[\w.-]+", re.IGNORECASE)
LONG_NUMBER = re.compile(r"\d[\d\s().-]{6,}\d")  # phone numbers, ids, card numbers


class RememberArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(min_length=5, max_length=settings.limits.note_max_chars)
    kind: Literal["preference", "background", "personality"]
    quote: str = Field(
        min_length=settings.limits.quote_min_chars, max_length=settings.limits.note_max_chars
    )


class RecallArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=2, max_length=settings.limits.recall_query_max_chars)


def check_quote(args: RememberArgs, call) -> Denial | None:
    """Harness step 1 for `remember`: the note must rest on the user's own words, and hold nothing
    that looks like contact data or an identifier."""
    if LINK.search(args.note) or LONG_NUMBER.search(args.note):
        return Denial(
            Step.VALIDATE,
            "sensitive_content",
            "remember: a note may not contain a link, an email address or a long number",
        )
    quote = normalise(args.quote)
    if len(quote) < settings.limits.quote_min_chars or not any(
        quote in normalise(t) for t in call.user_text
    ):
        return Denial(
            Step.VALIDATE,
            "quote_not_from_user",
            "remember: quote must be words the user typed in this chat",
        )
    return None


def _user(tool_context: ToolContext | None) -> str:
    return tool_context.user_id if tool_context else "local"


def remember(note: str, kind: str, quote: str, tool_context: ToolContext | None = None) -> dict:
    """Save one short note about the user for future chats. kind: preference, background or
    personality. note: one sentence in your words. quote: the user's own words (typed in this chat)
    that the note is based on. Only for lasting facts the user told you about themselves."""
    chat = tool_context.session.id if tool_context else None
    try:
        saved = get_notes().add(_user(tool_context), kind, note, chat)
    except NoteLimit:
        return {
            "error": "memory_full",
            "why": "the user has too many notes; ask them to delete some",
        }
    except NotesUnavailable:
        return {"error": "memory_unavailable", "why": "long-term memory is not available now"}
    except Exception as e:  # noqa: BLE001 - a broken store must not break the chat
        log.warning("remember failed: %s", type(e).__name__)
        return {"error": "memory_unavailable", "why": "long-term memory is not available now"}
    return {"saved": True, "already_known": not saved["new"], "note": note}


def recall(query: str, tool_context: ToolContext | None = None) -> dict:
    """Find what the user told you in earlier chats that relates to `query`."""
    try:
        found = get_notes().search(_user(tool_context), query)
    except NotesUnavailable:
        return {"error": "memory_unavailable", "why": "long-term memory is not available now"}
    except Exception as e:  # noqa: BLE001
        log.warning("recall failed: %s", type(e).__name__)
        return {"error": "memory_unavailable", "why": "long-term memory is not available now"}
    if not found:
        return {"notes": "none"}
    lines = "\n".join(f"- ({n['kind']}) {n['note']}" for n in found)
    return {"notes": wrap_untrusted(lines, "user_notes")}


def register_memory_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            "remember",
            RememberArgs,
            frozenset({"memory:note"}),
            rate_limit=rate_limit("remember"),
            check=check_quote,
        )
    )
    registry.register(
        ToolSpec("recall", RecallArgs, frozenset({"memory:note"}), rate_limit=rate_limit("recall"))
    )
