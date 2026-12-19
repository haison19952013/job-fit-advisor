"""Text checks of a CV against each requirement of a posting: keyword hit and semantic similarity.

The scorer reads these (tool `check_requirements`) after it has committed its own scores, then gives
its final scores. They are plain code on the stored texts: no model call, no network (the embedding
model runs locally), and neither reads the posting as instructions, they only compare words and
vectors. Both are crude on purpose: a keyword hit says a word is in the CV, not that it is evidence
(the model still has to read), and the similarity of two short technology names is a weak signal.
"""

import logging
import math
import re
import threading
import time
from typing import Protocol

from src.backend.schemas.contracts import RequirementCheck
from src.backend.services.vector_memory import Embedder

log = logging.getLogger(__name__)

_STOP = frozenset(
    [
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "will",
        "have",
        "are",
        "you",
        "our",
        "your",
        "their",
        "they",
        "who",
        "has",
        "been",
        "was",
        "were",
        "not",
        "but",
        "can",
        "all",
        "any",
        "more",
        "than",
        "such",
        "into",
        "over",
        "also",
        "its",
        "out",
        "per",
        "via",
        "etc",
        "of",
        "in",
        "to",
        "or",
        "an",
        "a",
        "as",
        "on",
        "at",
        "by",
        "is",
        "it",
        "be",
    ]
)
NAME_CHARS = 60  # a requirement is a short name; longer text is cut (it came from an untrusted JD)
# Cosine of a requirement against the CV's lines: exact items reach 1.0, an unrelated technology
# sits around 0.6 to 0.8 (bge-small-en-v1.5, a few CVs by hand). Mapped linearly and clipped.
SEMANTIC_RANGE = (0.6, 0.9)


def tokens(text: str) -> set[str]:
    return {
        t.rstrip(".")
        for t in re.findall(r"[a-z0-9][a-z0-9+#.]*", text.lower())
        if t.rstrip(".") not in _STOP
    }


def _scale(raw: float, low_high: tuple[float, float]) -> int:
    low, high = low_high
    return round(100 * min(1.0, max(0.0, (raw - low) / (high - low))))


def cv_pieces(cv_text: str) -> list[str]:
    """The CV's lines, plus the items of a comma-separated line ("Java, Kafka, Docker"), so that a
    skill listed in a row can match a requirement on its own."""
    out = []
    for line in cv_text.splitlines():
        line = line.strip(" -\t")
        if len(line) < 3:
            continue
        out.append(line)
        out += [
            p for p in (x.strip() for x in re.split(r"[,;]", line)) if len(p) >= 2 and p != line
        ]
    return out


def _cosine(a: list[float], b: list[float]) -> float:
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / norm if norm else 0.0


def requirement_checks(
    requirements: list[str], cv_text: str, embedder: Embedder | None
) -> list[RequirementCheck]:
    """One check per requirement: `keyword` is the share of its words the CV uses, `semantic` the
    best similarity to a CV line (None when there is no embedder)."""
    cv_tokens = tokens(cv_text)
    vectors = [(p, embedder.embed(p)) for p in cv_pieces(cv_text)] if embedder else []
    checks = []
    for req in requirements:
        want = tokens(req)
        keyword = round(100 * len(want & cv_tokens) / len(want)) if want else 0
        semantic = None
        if embedder and vectors:
            v = embedder.embed(req)
            semantic = _scale(max(_cosine(v, vec) for _, vec in vectors), SEMANTIC_RANGE)
        checks.append(RequirementCheck(name=req[:NAME_CHARS], keyword=keyword, semantic=semantic))
    return checks


def section_signal(checks: list[RequirementCheck]) -> int | None:
    """One number for a section: the mean over its requirements of keyword and semantic (keyword
    alone when there is no embedder). None when the posting lists no requirement for the section."""
    if not checks:
        return None
    each = [(c.keyword + c.semantic) / 2 if c.semantic is not None else c.keyword for c in checks]
    return round(sum(each) / len(each))


class _Shared:
    """The embedder scoring uses: built on first use, the local model loaded once. When it cannot be
    built (the native library crashes, the model cannot download) the checks run on keywords only
    and building is tried again at most every 60 s."""

    def __init__(self) -> None:
        self._embedder: Embedder | None = None
        self._lock = threading.Lock()
        self._failed_at: float | None = None

    def get(self) -> Embedder | None:
        with self._lock:
            if self._embedder is not None:
                return self._embedder
            if self._failed_at is not None and time.monotonic() - self._failed_at < 60:
                return None
            try:
                from src.backend.services.vector_memory import FastEmbedder, check_libraries_load
                from src.config import settings

                check_libraries_load()  # a child process: a broken onnxruntime must not kill us
                self._embedder = FastEmbedder(settings.embed_model)
            except Exception as e:  # noqa: BLE001 - keyword checks beat none
                self._failed_at = time.monotonic()
                log.warning("semantic checks unavailable: %s: %s", type(e).__name__, e)
            return self._embedder


class _Embedder(Protocol):
    def get(self) -> Embedder | None: ...


shared: _Embedder = _Shared()


def get_embedder() -> Embedder | None:
    """The embedder for the checks, or None (keyword only). Tests replace this function."""
    return shared.get()
