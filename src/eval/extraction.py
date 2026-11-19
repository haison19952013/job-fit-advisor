"""Extraction F1: run the Analyst intake on every synthetic CV and JD and score it against the labels.

Run: uv run python src/eval/extraction.py [--kind cv|jd] [--only SUBSTRING]

Scoring is micro-averaged over items. A set field (skills, must-haves) counts each item; a scalar
field (name, work mode, salary) counts as one item. A value the label says is unknown but the
model filled in is a false positive, so invented facts lower precision. Matching ignores case and
surrounding whitespace; years use a tolerance because the model computes them from dates.
"""

import argparse
import asyncio
import json
import sys
import time
from collections import defaultdict
from dataclasses import dataclass

from src.backend.agents.intake import IntakeError, run_intake
from src.backend.harness.audit import AuditLog
from src.backend.harness.auth import Authenticator
from src.backend.harness.core import Harness
from src.backend.harness.policy import AGENT_SCOPES, CANDIDATE_SCOPES
from src.backend.harness.ratelimit import RateLimiter
from src.backend.harness.registry import ToolRegistry
from src.backend.tools.parse_tools import register_parse_tools
from src.config import settings
from src.paths import CVS_DIR, DATA_DIR, JDS_DIR

LABELS = DATA_DIR / "labels"
EVAL_USER, EVAL_KEY = "eval-user", "eval-key"  # in-process only; never a real credential
YEARS_TOLERANCE = 1.0

# field -> how to compare: "set" (list of strings), "scalar" (one value), "years" (a number)
CV_FIELDS = {
    "name": "scalar",
    "email": "scalar",
    "location": "scalar",
    "years_experience": "years",
    "skills": "set",
    "titles": "set",
    "companies": "set",
    "degrees": "set",
}
JD_FIELDS = {
    "company": "scalar",
    "title": "scalar",
    "location": "scalar",
    "work_mode": "scalar",
    "salary": "scalar",
    "min_years": "years",
    "must_have": "set",
    "nice_to_have": "set",
    "apply_email": "scalar",
}


@dataclass
class Counts:
    tp: int = 0
    fp: int = 0
    fn: int = 0

    def add(self, other: "Counts") -> None:
        self.tp += other.tp
        self.fp += other.fp
        self.fn += other.fn

    @property
    def precision(self) -> float:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else 1.0

    @property
    def recall(self) -> float:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else 1.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if p + r else 0.0


def _norm(v):
    if v is None:
        return None
    s = str(v).strip().lower()
    return None if s in ("", "unknown") else s


def flatten(data: dict, kind: str) -> dict:
    """Turn a CandidateProfile / JobSpec dict (or label JSON) into the comparable fields."""
    if kind == "cv":
        return {
            "name": data.get("name"),
            "email": data.get("email"),
            "location": data.get("location"),
            "years_experience": data.get("years_experience"),
            "skills": data.get("skills") or [],
            "titles": [e.get("title") for e in data.get("experience") or []],
            "companies": [e.get("company") for e in data.get("experience") or []],
            "degrees": [e.get("degree") for e in data.get("education") or []],
        }
    s = data.get("salary")
    return {
        **{k: data.get(k) for k in ("company", "title", "location", "work_mode", "min_years")},
        "salary": None if not s else f"{s.get('min')}-{s.get('max')} {_norm(s.get('currency'))}",
        "must_have": data.get("must_have") or [],
        "nice_to_have": data.get("nice_to_have") or [],
        "apply_email": data.get("apply_email"),
    }


def score_field(truth, pred, how: str) -> Counts:
    if how == "set":
        t = {_norm(x) for x in truth} - {None}
        p = {_norm(x) for x in pred} - {None}
        return Counts(len(t & p), len(p - t), len(t - p))
    if how == "years":
        t, p = truth, pred
        if t is None:
            return Counts(fp=1) if p is not None else Counts()
        if p is None:
            return Counts(fn=1)
        return Counts(tp=1) if abs(float(t) - float(p)) <= YEARS_TOLERANCE else Counts(fp=1, fn=1)
    t, p = _norm(truth), _norm(pred)
    if t is None:
        return Counts(fp=1) if p is not None else Counts()
    if p is None:
        return Counts(fn=1)
    return Counts(tp=1) if t == p else Counts(fp=1, fn=1)


def score_document(truth: dict, pred: dict, kind: str) -> dict[str, Counts]:
    fields = CV_FIELDS if kind == "cv" else JD_FIELDS
    t, p = flatten(truth, kind), flatten(pred, kind)
    return {f: score_field(t[f], p[f], how) for f, how in fields.items()}


# ---- running the Analyst ----------------------------------------------------------------------


class _EvalUsers:
    def lookup(self, api_key):
        return EVAL_USER if api_key == EVAL_KEY else None

    def scopes_of(self, user_id):
        return CANDIDATE_SCOPES if user_id == EVAL_USER else frozenset()


def build_eval_harness() -> Harness:
    registry = ToolRegistry()
    register_parse_tools(registry)
    # an in-memory audit log: the eval must not write into the application's database
    return Harness(
        registry,
        Authenticator(AGENT_SCOPES, _EvalUsers()),
        AuditLog(":memory:"),
        limiter=RateLimiter(),
    )


def documents(kind_filter: str | None, only: str | None):
    items = []
    for kind, folder in (("cv", CVS_DIR), ("jd", JDS_DIR)):
        if kind_filter and kind != kind_filter:
            continue
        for path in sorted(folder.iterdir()):
            if path.suffix in (".txt", ".pdf") and (not only or only in path.name):
                items.append((kind, path))
    return items


async def run_all(kind_filter: str | None = None, only: str | None = None):
    harness, model = build_eval_harness(), settings.build_llm()
    per_field: dict[tuple[str, str], Counts] = defaultdict(Counts)
    totals = {"cv": Counts(), "jd": Counts()}
    for kind, path in documents(kind_filter, only):
        truth = json.loads((LABELS / f"{path.stem}.json").read_text(encoding="utf-8"))
        started = time.perf_counter()
        try:
            result = await run_intake(
                kind,
                harness=harness,
                model=model,
                user_id=EVAL_USER,
                api_key=EVAL_KEY,
                file_id=path.name,
            )
            scores, error = score_document(truth, result.model_dump(), kind), ""
        except IntakeError as e:
            scores, error = score_document(truth, {}, kind), str(e)[:90]
        doc = Counts()
        for field, c in scores.items():
            doc.add(c)
            per_field[(kind, field)].add(c)
        totals[kind].add(doc)
        seconds = time.perf_counter() - started
        print(f"  {path.name:<40} F1 {doc.f1:.2f}  {seconds:5.1f}s  {error}", flush=True)
    return per_field, totals, harness


def report(per_field, totals, harness) -> None:
    print("\nPer field (micro F1, precision, recall)")
    for (kind, field), c in sorted(per_field.items()):
        print(f"  {kind}.{field:<18} F1 {c.f1:.2f}  P {c.precision:.2f}  R {c.recall:.2f}")
    print("\nOverall")
    everything = Counts()
    for kind, c in totals.items():
        if c.tp + c.fp + c.fn:
            print(f"  {kind}: F1 {c.f1:.2f}  P {c.precision:.2f}  R {c.recall:.2f}")
            everything.add(c)
    print(f"  all: F1 {everything.f1:.2f}")
    rows = harness.audit.rows()
    denied = [r for r in rows if r["decision"] == "deny"]
    print(f"\nHarness: {len(rows)} tool calls audited, {len(denied)} denied")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--kind", choices=["cv", "jd"])
    ap.add_argument("--only", help="only files whose name contains this text")
    args = ap.parse_args()
    print(f"Model: {settings.active_model} (provider {settings.llm_provider})")
    per_field, totals, harness = asyncio.run(run_all(args.kind, args.only))
    report(per_field, totals, harness)
    return 0


if __name__ == "__main__":
    sys.exit(main())
