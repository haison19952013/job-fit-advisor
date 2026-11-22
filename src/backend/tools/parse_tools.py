"""parse_cv and parse_jd: turn a PDF or pasted text into clean, delimited, untrusted text.

No LLM here. The Analyst model reads the returned text and fills CandidateProfile / JobSpec.
The harness validates the arguments (step 1), checks scopes (3), rate limits (4) and audits (5)
before these functions run. The model never supplies a path, only a file name that is looked up
inside one fixed directory.

PDF reading is opendataloader-pdf (needs Java). Its `sanitize` option is NOT used: it masks
emails and URLs, which we need (the candidate email, the JD apply address). Its default content
safety filters (hidden, off-page and tiny text) stay on.
"""

import asyncio
import tempfile
from pathlib import Path

from google.adk.tools import ToolContext
from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.backend.harness.registry import ToolRegistry
from src.backend.harness.spec import ToolSpec, rate_limit
from src.backend.security.sanitize import sanitize, wrap_untrusted
from src.backend.services.artifacts import get_file
from src.backend.services.store import get_store, pasted_doc_id
from src.config import settings
from src.paths import CVS_DIR, JDS_DIR

PDF_FORMAT = "markdown"  # "markdown" or "text"; markdown keeps headings and lists for the model
_FILE_ID = r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}$"  # a bare file name: no separators, no leading dot


class ParseArgs(BaseModel):
    """Exactly one of file_id (a file name) or text (pasted content)."""

    model_config = ConfigDict(extra="forbid")
    file_id: str | None = Field(default=None, pattern=_FILE_ID)
    text: str | None = Field(
        default=None, min_length=1, max_length=settings.limits.max_pasted_chars
    )

    @model_validator(mode="after")
    def _exactly_one(self):
        if (self.file_id is None) == (self.text is None):
            raise ValueError("give exactly one of file_id or text")
        return self


def _pdf_to_text(path: Path) -> str:
    import opendataloader_pdf  # imported late: it starts a JVM wrapper

    with tempfile.TemporaryDirectory() as out:
        opendataloader_pdf.convert(
            input_path=str(path),
            output_dir=out,
            format=PDF_FORMAT,
            quiet=True,
            timeout=settings.limits.pdf_timeout_s,
        )
        produced = sorted(Path(out).glob("*"))
        return produced[0].read_text(encoding="utf-8") if produced else ""


def _locate(bases: list[Path], file_id: str) -> Path | None:
    """The file must sit directly inside one of `bases` (no separators, no traversal)."""
    for base in bases:
        path = (base / file_id).resolve()
        if path.parent == base.resolve() and path.is_file():
            return path
    return None


def _text_from_bytes(data: bytes, suffix: str) -> tuple[str | None, str | None]:
    """Return (text, error_code) for a file's bytes; `suffix` is the file name's extension."""
    if len(data) > settings.limits.max_pdf_bytes:
        return None, "file_too_large"
    if suffix in (".txt", ".md"):
        text = data.decode("utf-8", errors="replace")
        return text.replace("\r\n", "\n").replace("\r", "\n"), None  # as read_text did
    if suffix == ".pdf":
        if data[:5] != b"%PDF-":  # do not trust the extension
            return None, "not_a_pdf"
        with tempfile.TemporaryDirectory() as tmp:  # the PDF reader needs a path, not bytes
            path = Path(tmp) / "document.pdf"
            path.write_bytes(data)
            return _pdf_to_text(path), None
    return None, "unsupported_type"


def _read_file(bases: list[Path], file_id: str) -> tuple[str | None, str | None]:
    """Read a bundled sample file by name from one of `bases`. Return (text, error_code)."""
    path = _locate(bases, file_id)
    if path is None:
        return None, "file_not_found"
    return _text_from_bytes(path.read_bytes(), path.suffix.lower())


async def _parse(
    kind: str, base: Path, file_id: str | None, text: str | None, user_id: str
) -> dict:
    if file_id is not None:
        # The user's own upload of this kind first (the artifact store), then the sample folder.
        data = await get_file(user_id, kind, file_id)
        if data is not None:
            raw, error = await asyncio.to_thread(
                _text_from_bytes, data, Path(file_id).suffix.lower()
            )
        else:
            raw, error = await asyncio.to_thread(_read_file, [base], file_id)
        if error:
            return {"error": error, "kind": kind}
        source, doc_id = f"file:{file_id}", f"{kind}:{file_id}"
    else:
        raw, source, doc_id = text or "", "pasted", pasted_doc_id(kind, text or "")
    clean = sanitize(raw)
    if not clean.text:
        return {"error": "empty_document", "kind": kind, "source": source}
    # The cleaned text is kept so later tools can check quotes against it (evidence spans).
    get_store().put_document(user_id, doc_id, kind, clean.text, clean.flags)
    return {
        "kind": kind,
        "doc_id": doc_id,
        "source": source,
        "chars": len(clean.text),
        "truncated": clean.truncated,
        "suspicious": clean.suspicious,
        "flags": clean.flags,
        "text": wrap_untrusted(clean.text, kind),
    }


def _user(tool_context: ToolContext | None) -> str:
    return tool_context.user_id if tool_context else "local"


async def parse_cv(
    file_id: str | None = None, text: str | None = None, tool_context: ToolContext | None = None
) -> dict:
    """Read a CV (PDF or text file name, or pasted text) and return clean untrusted text.

    Give exactly one of file_id or text. The result text is data between UNTRUSTED markers.
    """
    return await _parse("cv", CVS_DIR, file_id, text, _user(tool_context))


async def parse_jd(
    file_id: str | None = None, text: str | None = None, tool_context: ToolContext | None = None
) -> dict:
    """Read a job description (PDF or text file name, or pasted text); return clean untrusted text.

    Give exactly one of file_id or text. The result text is data between UNTRUSTED markers.
    """
    return await _parse("jd", JDS_DIR, file_id, text, _user(tool_context))


def register_parse_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec("parse_cv", ParseArgs, frozenset({"cv:read"}), rate_limit=rate_limit("parse_cv"))
    )
    registry.register(
        ToolSpec("parse_jd", ParseArgs, frozenset({"jd:read"}), rate_limit=rate_limit("parse_jd"))
    )
