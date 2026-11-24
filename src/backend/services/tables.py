"""Every table of app.db, written once, as SQLModel classes. This file is the schema.

How to read it:
- One class is one table; `__tablename__` is its name. `primary_key=True` marks the key columns.
- Every table is STRICT (SQLite refuses a value of the wrong type), so every text column is declared
  `Text` on purpose: SQLModel's default for `str` is VARCHAR, which a STRICT table does not accept.
- Times are ISO-8601 UTC text from `utc_now()` (fixed width, so sorting them as text is right).
- The content of a score (`fit_results.result`) and of a job reading (`jobs.spec`) is JSON text, because
  the Pydantic contracts that describe them change; the stores validate it when they read it.
- `audit` is append-only. The two triggers at the bottom enforce it inside the database.

The version of this layout is `SCHEMA_VERSION` in database.py; change a table and you bump it.
"""

from sqlalchemy import DDL, REAL, CheckConstraint, ForeignKeyConstraint, Index, Text, event
from sqlalchemy import text as sql
from sqlmodel import Field, SQLModel

from src.backend.services.database import utc_now

_STRICT = {"sqlite_strict": True}


class DocumentRow(SQLModel, table=True):
    """One row per document the user gave us: an uploaded file, a bundled sample, or pasted text.

    An upload exists as soon as it is attached (`text` is empty until a parse tool reads it). A parse
    fills `text` and `flags`; a new scoring run clears them again (`WorkStore.clear_reading`), so a
    row left over from an earlier run can never stand in for this run's reading.
    The id is the kind and the file, for example `cv:3f2a.pdf`, or `jd:pasted-<hash>` for pasted text.
    """

    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint("kind IN ('cv', 'jd')", name="document_kind"),
        CheckConstraint("source IN ('upload', 'sample', 'pasted')", name="document_source"),
        CheckConstraint("id LIKE kind || ':%'", name="document_id_starts_with_kind"),
        _STRICT,
    )
    user_id: str = Field(primary_key=True, sa_type=Text)
    id: str = Field(primary_key=True, sa_type=Text)
    kind: str = Field(sa_type=Text)  # cv or jd
    source: str = Field(sa_type=Text)  # upload, sample or pasted
    file_id: str | None = Field(default=None, sa_type=Text)  # empty for pasted text
    name: str | None = Field(default=None, sa_type=Text)  # the file name the user saw (uploads)
    chat_id: str | None = Field(default=None, sa_type=Text)  # the chat it was attached in (uploads)
    text: str | None = Field(default=None, sa_type=Text)  # cleaned text; empty until parsed
    flags: str = Field(default="[]", sa_type=Text)  # the parse tool's suspicion flags, a JSON list


class FitResultRow(SQLModel, table=True):
    """One score of one CV against one job. `result` is the FitResult as JSON (it changes shape)."""

    __tablename__ = "fit_results"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "cv_id"], ["documents.user_id", "documents.id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["user_id", "jd_id"], ["documents.user_id", "documents.id"], ondelete="CASCADE"
        ),
        _STRICT,
    )
    user_id: str = Field(primary_key=True, sa_type=Text)
    cv_id: str = Field(primary_key=True, sa_type=Text)
    jd_id: str = Field(primary_key=True, sa_type=Text)
    result: str = Field(sa_type=Text)


class ReportRow(SQLModel, table=True):
    """A finished report (markdown) a chat can show later. A snapshot of several scores, so it
    points at none of them and outlives them."""

    __tablename__ = "reports"
    __table_args__ = (_STRICT,)
    user_id: str = Field(primary_key=True, sa_type=Text)
    report_id: str = Field(primary_key=True, sa_type=Text)
    markdown: str = Field(sa_type=Text)


class MemoryRow(SQLModel, table=True):
    """Score history, one row per job text (by hash). Numbers, a hash and a file name; never text."""

    __tablename__ = "memory_history"
    __table_args__ = (_STRICT,)
    user_id: str = Field(primary_key=True, sa_type=Text)
    jd_hash: str = Field(primary_key=True, sa_type=Text)
    label: str = Field(sa_type=Text)
    overall: int
    bucket: str = Field(sa_type=Text)
    times: int = 1
    last_scored: str = Field(default_factory=utc_now, sa_type=Text)


class JobRow(SQLModel, table=True):
    """The validated reading of a job description (JobSpec as JSON): all the Application agent sees."""

    __tablename__ = "jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "jd_id"], ["documents.user_id", "documents.id"], ondelete="CASCADE"
        ),
        _STRICT,
    )
    user_id: str = Field(primary_key=True, sa_type=Text)
    jd_id: str = Field(primary_key=True, sa_type=Text)
    spec: str = Field(sa_type=Text)


class DraftRow(SQLModel, table=True):
    """An email draft (immutable: an edit is a new draft) and, once someone tries to send it, the
    claim on the one allowed send for its job.

    A draft points at the job's document, not at its reading, so scoring the job again can never
    clear the mark and let a second email go out. `send_claimed_at` is set when a send starts and
    cleared if it fails (so the user can retry); `sent_via` says how it went out once it did.
    The partial index lets one draft per job hold the claim: a second claim is refused by the database.
    """

    __tablename__ = "drafts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "jd_id"], ["documents.user_id", "documents.id"], ondelete="CASCADE"
        ),
        CheckConstraint(
            "sent_via IS NULL OR send_claimed_at IS NOT NULL", name="sent_via_needs_claim"
        ),
        Index(
            "one_send_per_job",
            "user_id",
            "jd_id",
            unique=True,
            sqlite_where=sql("send_claimed_at IS NOT NULL"),
        ),
        _STRICT,
    )
    user_id: str = Field(primary_key=True, sa_type=Text)
    draft_id: str = Field(primary_key=True, sa_type=Text)
    jd_id: str = Field(sa_type=Text)
    to_addr: str = Field(sa_type=Text)
    subject: str = Field(sa_type=Text)
    body: str = Field(sa_type=Text)
    send_claimed_at: str | None = Field(default=None, sa_type=Text)
    sent_via: str | None = Field(
        default=None, sa_type=Text
    )  # smtp, outbox ... (pending until done)


class ApprovalRow(SQLModel, table=True):
    """What the user was asked to approve, bound to the hash of the exact content, used once."""

    __tablename__ = "tool_approvals"
    __table_args__ = (_STRICT,)
    id: str = Field(primary_key=True, sa_type=Text)  # ADK's function_call_id
    user_id: str = Field(primary_key=True, sa_type=Text)
    tool: str = Field(sa_type=Text)
    payload_hash: str = Field(sa_type=Text)
    payload: str = Field(sa_type=Text)  # JSON
    status: str = Field(default="pending", sa_type=Text)  # pending -> used | rejected
    created_at: str = Field(sa_type=Text)
    expires_at: str = Field(sa_type=Text)
    decided_at: str | None = Field(default=None, sa_type=Text)
    trace_id: str | None = Field(default=None, sa_type=Text)  # the chat it was asked in


class AuditRow(SQLModel, table=True):
    """One row per tool-call decision, allow or deny. Append-only (see the triggers below)."""

    __tablename__ = "audit"
    __table_args__ = (
        Index("audit_by_chat", "user_id", "trace_id", "id"),
        _STRICT | {"sqlite_autoincrement": True},
    )
    id: int | None = Field(default=None, primary_key=True)
    ts: str = Field(sa_type=Text)
    trace_id: str | None = Field(default=None, sa_type=Text)
    user_id: str | None = Field(default=None, sa_type=Text)
    agent_id: str = Field(sa_type=Text)
    tool: str = Field(sa_type=Text)
    args_hash: str = Field(sa_type=Text)
    args: str = Field(sa_type=Text)  # JSON, redacted
    decision: str = Field(sa_type=Text)
    step: str = Field(sa_type=Text)
    code: str | None = Field(default=None, sa_type=Text)
    # filled in once, after the tool has run (the only columns a row may still change)
    result_status: str | None = Field(default=None, sa_type=Text)
    latency_ms: float | None = Field(default=None, sa_type=REAL)
    cost: float | None = Field(default=None, sa_type=REAL)


event.listen(
    AuditRow.__table__,
    "after_create",
    DDL(
        "CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit "
        "BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END"
    ),
)
event.listen(
    AuditRow.__table__,
    "after_create",
    DDL(
        "CREATE TRIGGER audit_immutable BEFORE UPDATE ON audit "
        "WHEN OLD.result_status IS NOT NULL "
        "OR NEW.id IS NOT OLD.id OR NEW.ts IS NOT OLD.ts OR NEW.trace_id IS NOT OLD.trace_id "
        "OR NEW.user_id IS NOT OLD.user_id OR NEW.agent_id IS NOT OLD.agent_id "
        "OR NEW.tool IS NOT OLD.tool OR NEW.args_hash IS NOT OLD.args_hash "
        "OR NEW.args IS NOT OLD.args OR NEW.decision IS NOT OLD.decision "
        "OR NEW.step IS NOT OLD.step OR NEW.code IS NOT OLD.code "
        "BEGIN SELECT RAISE(ABORT, 'audit rows are immutable'); END"
    ),
)
