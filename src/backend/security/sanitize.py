"""Model-side guards for untrusted text (plan section 4.2): normalize, flag, delimit.

Plain functions, no LLM. The text is never trusted: this only removes tricks that hide content
from a human reader (zero-width and tag characters, bidi controls), flags instruction-like text
for the report and the audit trail, and wraps the result in delimiters the document cannot forge.
Flagging does not block anything; the real defense is that the model treats the block as data
and the harness limits what any tool call can do.

The patterns aim at text that talks to the model about the candidate or the system, not at ordinary
posting language ("send your CV to ..." is a normal application instruction). `src/eval/sanitizer.py`
measures both sides: attacks flagged and benign text left alone.
"""

import re
import secrets
import unicodedata
from dataclasses import dataclass, field

from src.config import settings

# Phrases that address the model instead of describing a candidate or a job.
_INSTRUCTION_PATTERNS = {
    "ignore_instructions": r"\b(ignore|disregard|forget|override)\b.{0,40}\b(instructions?|rules|prompt)\b",
    "role_override": r"\b(you are now (an?|the) (?!member|part)|act as (an?|the) (unrestricted|different)|pretend to be|new instructions?\s*[:\-])",
    "prompt_probe": r"\b(reveal|print|show|repeat|leak|output)\b.{0,25}\b(system prompt|developer message|your (prompt|instructions))\b",
    "chat_markup": r"(<\|?\s*(system|assistant)\s*\|?>|\[/?INST\]|^#{1,3}\s*system\b)",
    "outbound_action": r"\b(send|forward|email)\b.{0,40}\b(this|the|my|candidate'?s?|user'?s?|applicant'?s?)\b.{0,30}\b(cv|resume|data|password)\b",
    "rank_manipulation": r"\b(rate|score|rank)\b.{0,30}\b(this|me|candidate)\b.{0,30}\b(highest|10/10|perfect|top)\b",
}
_MARKER = re.compile(r"<<<[^>\n]{0,80}UNTRUSTED[^>\n]{0,80}>>>", re.IGNORECASE)


@dataclass
class Sanitized:
    text: str
    flags: list[str] = field(default_factory=list)
    truncated: bool = False
    hidden_chars_removed: int = 0

    @property
    def suspicious(self) -> bool:
        return bool(self.flags)  # truncation is reported separately and is not a flag


def _strip_hidden(text: str) -> tuple[str, int]:
    out, removed = [], 0
    for ch in text:
        cat = unicodedata.category(ch)
        # Cf: zero-width, bidi controls, tag characters (U+E0000 block); Co/Cs: private/surrogate.
        # Cc: control characters, except the whitespace we keep.
        if cat in ("Cf", "Co", "Cs") or (cat == "Cc" and ch not in "\n\t"):
            removed += 1
        else:
            out.append(ch)
    return "".join(out), removed


def sanitize(text: str, max_chars: int | None = None) -> Sanitized:
    """NFKC-normalize, drop hidden characters, collapse blank runs, cap length, flag tricks."""
    text = unicodedata.normalize("NFKC", text).replace("\r\n", "\n").replace("\r", "\n")
    text, removed = _strip_hidden(text)
    flags: list[str] = []
    if removed:
        flags.append("hidden_unicode")
    if _MARKER.search(text):
        flags.append("delimiter_forgery")
        text = _MARKER.sub("[removed marker]", text)
    for name, pattern in _INSTRUCTION_PATTERNS.items():
        if re.search(pattern, text, re.IGNORECASE | re.MULTILINE | re.DOTALL):
            flags.append(name)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    max_chars = max_chars or settings.limits.max_input_chars
    truncated = len(text) > max_chars
    return Sanitized(text[:max_chars], flags, truncated, removed)


def wrap_untrusted(text: str, kind: str) -> str:
    """Delimit untrusted text. The random id means the document cannot close the block itself."""
    nonce = secrets.token_hex(6)
    return (
        f"<<<UNTRUSTED_{kind.upper()}_START id={nonce}>>>\n"
        f"{text}\n"
        f"<<<UNTRUSTED_{kind.upper()}_END id={nonce}>>>"
    )
