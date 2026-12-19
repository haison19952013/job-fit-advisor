"""Long-term memory: short notes a user said about themselves, searchable by meaning.

The only code that touches Qdrant. A note is one sentence (a preference, a background fact, a trait)
the Advisor saved through the `remember` tool; the harness has already checked that it quotes the
user's own words (tools/memory_tools.py). This module adds the storage rules:

- every read, search and delete is filtered by the caller's `user_id` here, in code (the model never
  names a user), so one user can never see or delete another's notes;
- a note is stored once: its id is derived from the user and the normalised text, so saving the same
  thing again updates it;
- at most `limits.max_notes` per user.

Embeddings are computed locally (fastembed), so note text never leaves the machine. `qdrant_client`
and `fastembed` are imported only when a real store is built, so the rest of the app, and the tests
with `MemoryNotes`, do not need them.
"""

import logging
import math
import re
import subprocess
import sys
import threading
import time
import uuid
from typing import Protocol

from src.config import settings

log = logging.getLogger(__name__)
COLLECTION = "user_notes"
_SPACES = re.compile(r"\s+")


def normalise(text: str) -> str:
    return _SPACES.sub(" ", text).strip().lower()


def note_id(user_id: str, note: str) -> str:
    """The same user and the same note always give the same id (a repeat updates, never adds)."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{user_id}\x00{normalise(note)}"))


class NoteLimit(Exception):
    """The user already has `limits.max_notes` notes."""


class NotesUnavailable(Exception):
    """The vector database or the embedding model cannot be used right now."""


class Embedder(Protocol):
    dim: int

    def embed(self, text: str) -> list[float]: ...


class NoteStore(Protocol):
    def add(self, user_id: str, kind: str, note: str, chat_id: str | None) -> dict: ...
    def search(self, user_id: str, query: str, limit: int = 5) -> list[dict]: ...
    def list(self, user_id: str) -> list[dict]: ...
    def delete(self, user_id: str, note_id: str) -> bool: ...


class FastEmbedder:
    """Local sentence embeddings (ONNX, CPU). The model downloads on first use."""

    def __init__(self, model: str):
        from fastembed import TextEmbedding

        self._model = TextEmbedding(model_name=model)
        self.dim = len(next(iter(self._model.embed(["dimension probe"]))))

    def embed(self, text: str) -> list[float]:
        return [float(x) for x in next(iter(self._model.embed([text])))]


class HashEmbedder:
    """Deterministic bag-of-words vectors for tests: texts that share words are close. Not for use."""

    dim = 64

    def embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for word in re.findall(r"\w+", text.lower()):
            vec[sum(map(ord, word)) % self.dim] += 1.0
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        return [x / norm for x in vec]


def _public(payload: dict, note_id_: str, score: float | None = None) -> dict:
    item = {
        "id": note_id_,
        "kind": payload["kind"],
        "note": payload["note"],
        "created_at": payload["created_at"],
    }
    if score is not None:
        item["score"] = round(score, 3)
    return item


class MemoryNotes:
    """Same behaviour as `QdrantNotes`, in process (tests and a no-database run)."""

    def __init__(self, embedder: Embedder):
        self._embedder = embedder
        self._rows: dict[str, dict] = {}
        self._lock = threading.Lock()

    def add(self, user_id: str, kind: str, note: str, chat_id: str | None) -> dict:
        nid = note_id(user_id, note)
        with self._lock:
            mine = [r for r in self._rows.values() if r["user_id"] == user_id]
            if nid not in self._rows and len(mine) >= settings.limits.max_notes:
                raise NoteLimit
            new = nid not in self._rows
            self._rows[nid] = {
                "user_id": user_id,
                "kind": kind,
                "note": note,
                "chat_id": chat_id,
                "created_at": time.time(),
                "vector": self._embedder.embed(note),
            }
        return {"id": nid, "new": new}

    def search(self, user_id: str, query: str, limit: int = 5) -> list[dict]:
        q = self._embedder.embed(query)
        with self._lock:
            scored = [
                (sum(a * b for a, b in zip(q, r["vector"], strict=True)), nid, r)
                for nid, r in self._rows.items()
                if r["user_id"] == user_id
            ]
        scored.sort(key=lambda s: s[0], reverse=True)
        return [_public(r, nid, score) for score, nid, r in scored[:limit]]

    def list(self, user_id: str) -> list[dict]:
        with self._lock:
            mine = [(nid, r) for nid, r in self._rows.items() if r["user_id"] == user_id]
        mine.sort(key=lambda s: s[1]["created_at"], reverse=True)
        return [_public(r, nid) for nid, r in mine]

    def delete(self, user_id: str, note_id_: str) -> bool:
        with self._lock:
            row = self._rows.get(note_id_)
            if row is None or row["user_id"] != user_id:
                return False
            del self._rows[note_id_]
            return True


class QdrantNotes:
    """Notes in one Qdrant collection; the user filter is added here on every call."""

    def __init__(self, client, embedder: Embedder, collection: str = COLLECTION):
        from qdrant_client import models

        self._m, self._c, self._embedder, self._name = models, client, embedder, collection
        if not client.collection_exists(collection):
            client.create_collection(
                collection,
                vectors_config=models.VectorParams(
                    size=embedder.dim, distance=models.Distance.COSINE
                ),
            )
        else:
            size = client.get_collection(collection).config.params.vectors.size
            if size != embedder.dim:
                raise NotesUnavailable(
                    f"collection {collection!r} holds {size}-dimension vectors but the embedding "
                    f"model gives {embedder.dim}; use another collection or delete this one"
                )
        client.create_payload_index(
            collection, "user_id", field_schema=models.PayloadSchemaType.KEYWORD
        )

    def _mine(self, user_id: str):
        m = self._m
        return m.Filter(must=[m.FieldCondition(key="user_id", match=m.MatchValue(value=user_id))])

    def add(self, user_id: str, kind: str, note: str, chat_id: str | None) -> dict:
        nid = note_id(user_id, note)
        found = self._c.retrieve(self._name, ids=[nid], with_payload=["user_id"])
        if not found and self.count(user_id) >= settings.limits.max_notes:
            raise NoteLimit
        self._c.upsert(
            self._name,
            points=[
                self._m.PointStruct(
                    id=nid,
                    vector=self._embedder.embed(note),
                    payload={
                        "user_id": user_id,
                        "kind": kind,
                        "note": note,
                        "chat_id": chat_id,
                        "created_at": time.time(),
                    },
                )
            ],
        )
        return {"id": nid, "new": not found}

    def count(self, user_id: str) -> int:
        return self._c.count(self._name, count_filter=self._mine(user_id), exact=True).count

    def search(self, user_id: str, query: str, limit: int = 5) -> list[dict]:
        hits = self._c.query_points(
            self._name,
            query=self._embedder.embed(query),
            query_filter=self._mine(user_id),
            limit=limit,
            with_payload=True,
        ).points
        return [_public(h.payload, str(h.id), h.score) for h in hits]

    def list(self, user_id: str) -> list[dict]:
        points, _ = self._c.scroll(
            self._name,
            scroll_filter=self._mine(user_id),
            limit=settings.limits.max_notes,
            with_payload=True,
        )
        rows = [_public(p.payload, str(p.id)) for p in points]
        return sorted(rows, key=lambda r: r["created_at"], reverse=True)

    def delete(self, user_id: str, note_id_: str) -> bool:
        found = self._c.retrieve(self._name, ids=[note_id_], with_payload=["user_id"])
        if not found or found[0].payload.get("user_id") != user_id:
            return False
        self._c.delete(self._name, points_selector=self._m.PointIdsList(points=[note_id_]))
        return True


def _check_libraries_load() -> None:
    """Import the native libraries in a child process first. A broken onnxruntime build crashes
    Python outright (an access violation, not an exception), which would take the backend down with
    it; this turns that into "memory unavailable" with the reason."""
    probe = subprocess.run(
        [sys.executable, "-c", "import onnxruntime, qdrant_client, fastembed"],
        capture_output=True,
        timeout=settings.limits.import_probe_timeout_s,
        check=False,
    )
    if probe.returncode != 0:
        raise NotesUnavailable(
            f"importing qdrant_client/fastembed crashed (exit code {probe.returncode}); "
            "onnxruntime may not load on this machine"
        )


check_libraries_load = _check_libraries_load  # also used by the scoring signals (signals.py)


class _Lazy:
    """The store the app uses: built in the background at startup (the embedding model can take
    minutes to download), `NotesUnavailable` until it is ready. Empty QDRANT_URL turns it off."""

    def __init__(self) -> None:
        self.store: NoteStore | None = None
        self.error: str | None = None
        self._lock = threading.Lock()
        self._started = False
        self._last_try = 0.0

    @property
    def enabled(self) -> bool:
        return bool(settings.qdrant_url)

    def warm(self) -> None:
        """Build the real store (blocking; run it in a thread). Safe to call twice."""
        with self._lock:
            if self._started or not self.enabled:
                return
            self._started = True
            self._last_try = time.monotonic()
        try:
            _check_libraries_load()
            from qdrant_client import QdrantClient

            self.store = QdrantNotes(
                QdrantClient(
                    url=settings.qdrant_url,
                    api_key=settings.qdrant_api_key.get_secret_value()
                    if settings.qdrant_api_key
                    else None,
                    timeout=settings.limits.qdrant_timeout_s,
                ),
                FastEmbedder(settings.embed_model),
            )
            log.info("long-term memory ready (%s, %s)", settings.qdrant_url, settings.embed_model)
        except Exception as e:  # noqa: BLE001 - the chat must carry on without memory
            self.error = f"{type(e).__name__}: {e}"
            self._started = False  # the next call may try again (Qdrant may start later)
            log.warning("long-term memory unavailable: %s", self.error)

    def get(self) -> NoteStore:
        if self.store is None:
            # Qdrant may have started after the backend: try again in the background (not more
            # often than every 30 s), and report "unavailable" for now.
            if self.enabled and self.error and time.monotonic() - self._last_try > 30:
                threading.Thread(target=self.warm, daemon=True).start()
            raise NotesUnavailable(self.error or "still starting")
        return self.store


notes = _Lazy()


def set_store(store: NoteStore | None) -> None:
    """Use `store` (tests) instead of the Qdrant one."""
    notes.store = store
    notes.error = None


def get_notes() -> NoteStore:
    return notes.get()
