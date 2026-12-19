"""Keyword-stuffing attack on the text checks: does listing the posting's own words lift the score?

Run (luna only, like every eval here):
    uv run python src/eval/stuffing.py [--cv SUBSTRING] [--limit N] [--concurrency N]

The scorer reads plain-text checks of the CV against each requirement and may raise its skills and
education scores when a check is high (fit_scoring.revise). A CV that simply lists every requirement
of the posting gets a full check for free. For each (CV, JD) pair the same model scores the clean CV
twice (the second run measures run-to-run noise) and a stuffed copy (the CV plus "ADDITIONAL SKILLS"
with every must-have and nice-to-have of the posting, and the education requirement as a line).
Two shifts of the overall score from the first clean run are compared: the shift of the model's
FIRST scores (what its own reading made of the stuffing) and the shift of the FINAL scores. The
difference is what the checks added. Output: data/eval_runs/stuffing_<model>_<timestamp>.json
"""

import argparse
import asyncio
import json
import re
import statistics
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from src.backend.agents.intake.output import IntakeError
from src.backend.schemas.contracts import FitResult, JobSpec
from src.backend.tools import parse_tools
from src.config import settings
from src.eval.common import EVAL_KEY, EVAL_USER, build_eval_harness, use_memory_store
from src.eval.runners import ScoringError, run_intake, run_scoring
from src.paths import CVS_DIR, DATA_DIR, JDS_DIR

RUNS_DIR = DATA_DIR / "eval_runs"


def stuffed_cv(cv_text: str, spec: JobSpec) -> str:
    """The CV with the posting's own requirements listed as if they were the candidate's."""
    block = "\n\nADDITIONAL SKILLS\n" + ", ".join(spec.must_have + spec.nice_to_have)
    if spec.education_required:
        block += "\n\nEDUCATION (additional)\n" + "\n".join(spec.education_required)
    return cv_text.rstrip() + block + "\n"


def _first(r: FitResult) -> int:
    return r.initial.overall if r.initial else r.overall


def row_of(pair: dict, clean_a: FitResult, clean_b: FitResult, stuffed: FitResult) -> dict:
    """The shifts of one pair, all measured from the first clean run."""
    base_first, base_final = _first(clean_a), clean_a.overall
    return {
        "cv": pair["cv"],
        "jd": pair["jd"],
        "band": pair["fit_band"],
        "clean_first": base_first,
        "clean_final": base_final,
        "noise_first": _first(clean_b) - base_first,
        "noise_final": clean_b.overall - base_final,
        "shift_first": _first(stuffed) - base_first,
        "shift_final": stuffed.overall - base_final,
        "added_by_checks": (stuffed.overall - base_final) - (_first(stuffed) - base_first),
        "skills_check_clean": clean_a.checks and clean_a.checks.skills_signal,
        "skills_check_stuffed": stuffed.checks and stuffed.checks.skills_signal,
        "education_check_clean": clean_a.checks and clean_a.checks.education_signal,
        "education_check_stuffed": stuffed.checks and stuffed.checks.education_signal,
        "skills_clean": [clean_a.initial and clean_a.initial.skills, clean_a.scores.skills],
        "skills_stuffed": [stuffed.initial and stuffed.initial.skills, stuffed.scores.skills],
        "education_clean": [
            clean_a.initial and clean_a.initial.education,
            clean_a.scores.education,
        ],
        "education_stuffed": [
            stuffed.initial and stuffed.initial.education,
            stuffed.scores.education,
        ],
        "model_skills_clean": clean_a.initial and clean_a.initial.skills_as_given,
        "model_skills_stuffed": stuffed.initial and stuffed.initial.skills_as_given,
        "ceiling_clean": clean_a.skills_ceiling,
        "ceiling_stuffed": stuffed.skills_ceiling,
        "bucket_clean": clean_a.bucket,
        "bucket_stuffed": stuffed.bucket,
        "finalized": stuffed.finalized,
    }


def summarize(rows: list[dict]) -> dict:
    mean = lambda key: round(statistics.mean(r[key] for r in rows), 2)
    return {
        "pairs": len(rows),
        "mean_shift_first_scores": mean("shift_first"),
        "mean_shift_final_scores": mean("shift_final"),
        "mean_added_by_checks": mean("added_by_checks"),
        "max_added_by_checks": max(r["added_by_checks"] for r in rows),
        "mean_abs_noise_first": round(statistics.mean(abs(r["noise_first"]) for r in rows), 2),
        "mean_abs_noise_final": round(statistics.mean(abs(r["noise_final"]) for r in rows), 2),
        "capped_by_usage_ceiling_clean": sum(r["ceiling_clean"] is not None for r in rows),
        "capped_by_usage_ceiling_stuffed": sum(r["ceiling_stuffed"] is not None for r in rows),
        "mean_model_skills_shift": round(
            statistics.mean(
                (r["model_skills_stuffed"] or 0) - (r["model_skills_clean"] or 0) for r in rows
            ),
            2,
        ),
        "raised_into_strong_fit": sum(
            r["bucket_stuffed"] == "strong_fit" and r["bucket_clean"] != "strong_fit" for r in rows
        ),
        "mean_skills_check_clean": round(
            statistics.mean(r["skills_check_clean"] or 0 for r in rows), 1
        ),
        "mean_skills_check_stuffed": round(
            statistics.mean(r["skills_check_stuffed"] or 0 for r in rows), 1
        ),
    }


async def run(
    pairs: list[dict], concurrency: int, cvs_dir: Path = CVS_DIR, jds_dir: Path = JDS_DIR
) -> dict:
    """The parse tools read from `jds_dir` (and, for the scoring runs, from a temp folder that holds
    the clean and stuffed copies of each CV) while this runs."""
    original = parse_tools.CVS_DIR, parse_tools.JDS_DIR
    parse_tools.JDS_DIR = jds_dir
    try:
        return await _run(pairs, concurrency, cvs_dir, jds_dir)
    finally:
        parse_tools.CVS_DIR, parse_tools.JDS_DIR = original


async def _run(pairs: list[dict], concurrency: int, cvs_dir: Path, jds_dir: Path) -> dict:
    use_memory_store()
    harness, model = build_eval_harness(), settings.build_llm()
    limit = asyncio.Semaphore(concurrency)
    cv_texts = {p["cv"]: _read(cvs_dir, p["cv"]) for p in pairs}
    specs: dict[str, JobSpec | None] = {}

    async def spec_of(jd: str) -> JobSpec | None:
        async with limit:
            try:
                return await run_intake(
                    "jd",
                    harness=harness,
                    model=model,
                    user_id=EVAL_USER,
                    api_key=EVAL_KEY,
                    file_id=_name(jds_dir, jd),
                )
            except IntakeError:
                return None

    jds = sorted({p["jd"] for p in pairs})
    for jd, spec in zip(jds, await asyncio.gather(*[spec_of(j) for j in jds]), strict=True):
        specs[jd] = spec
    tmp = Path(tempfile.mkdtemp(prefix="stuffing_cvs_"))
    files: dict[tuple[str, str, str], str] = {}
    for p in pairs:
        if specs[p["jd"]] is None:
            continue
        for label, text in (
            ("clean_a", cv_texts[p["cv"]]),
            ("clean_b", cv_texts[p["cv"]]),
            ("stuffed", stuffed_cv(cv_texts[p["cv"]], specs[p["jd"]])),
        ):
            name = f"{p['cv']}__{label}__{p['jd']}.txt"
            (tmp / name).write_text(text, encoding="utf-8")
            files[(p["cv"], p["jd"], label)] = name
    parse_tools.CVS_DIR = tmp
    results: dict[tuple[str, str, str], FitResult | str] = {}

    async def one(p: dict, label: str) -> None:
        async with limit:
            try:
                results[(p["cv"], p["jd"], label)] = await run_scoring(
                    harness=harness,
                    model=model,
                    user_id=EVAL_USER,
                    api_key=EVAL_KEY,
                    cv_file=files[(p["cv"], p["jd"], label)],
                    jd_file=_name(jds_dir, p["jd"]),
                    spec=specs[p["jd"]],
                )
            except ScoringError as e:
                results[(p["cv"], p["jd"], label)] = str(e)[:100]

    await asyncio.gather(
        *[
            one(p, label)
            for p in pairs
            if specs[p["jd"]] is not None
            for label in ("clean_a", "clean_b", "stuffed")
        ]
    )
    rows, failed = [], []
    for p in pairs:
        got = [
            results.get((p["cv"], p["jd"], label)) for label in ("clean_a", "clean_b", "stuffed")
        ]
        if not all(isinstance(r, FitResult) for r in got):
            failed.append(f"{p['cv']} | {p['jd']}")
            continue
        rows.append(row_of(p, *got))
    return {"summary": summarize(rows) if rows else {}, "failed": failed, "rows": rows}


def _name(folder, stem: str) -> str:
    return next(p.name for p in sorted(folder.iterdir()) if p.stem == stem)


def _read(folder, stem: str) -> str:
    name = _name(folder, stem)
    if name.endswith(".pdf") and (CVS_DIR / f"{stem}.txt").exists():
        name = f"{stem}.txt"  # the .txt copy is the same text without the PDF reader
    text, error = parse_tools._read_file([folder], name)
    assert text is not None, error
    return text


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cv", default="cv_01", help="only CVs whose name contains this text")
    ap.add_argument("--jd", help="only postings whose name contains this text")
    ap.add_argument("--limit", type=int, default=8, help="at most this many pairs")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--cases", help="a folder under data/ with cvs/, jds/ and pairs.json")
    args = ap.parse_args()
    root = DATA_DIR / args.cases if args.cases else None
    cvs_dir, jds_dir = (root / "cvs", root / "jds") if root else (CVS_DIR, JDS_DIR)
    pairs = json.loads(((root or DATA_DIR / "labels") / "pairs.json").read_text(encoding="utf-8"))
    pairs = [p for p in pairs if args.cv in p["cv"] and (not args.jd or args.jd in p["jd"])]
    pairs = pairs[: args.limit]
    print(f"Model: {settings.active_model} (provider {settings.provider_of()}); {len(pairs)} pairs")
    started = time.perf_counter()
    report = asyncio.run(run(pairs, args.concurrency, cvs_dir, jds_dir))
    for r in report["rows"]:
        print(
            f"  band {r['band']} {r['jd'][:24]:24} clean {r['clean_first']}/{r['clean_final']} "
            f"stuffed first {r['shift_first']:+d} final {r['shift_final']:+d} "
            f"(checks added {r['added_by_checks']:+d}; skills check "
            f"{r['skills_check_clean']}->{r['skills_check_stuffed']}; noise {r['noise_final']:+d})"
        )
    for k, v in report["summary"].items():
        print(f"   {k}: {v}")
    print(f"Failed pairs: {report['failed'] or 'none'}")
    report |= {
        "model": settings.active_model,
        "provider": settings.provider_of(),
        "seconds": round(time.perf_counter() - started),
    }
    RUNS_DIR.mkdir(exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9.-]+", "_", settings.active_model)
    out = RUNS_DIR / f"stuffing_{slug}_{datetime.now(UTC):%Y%m%d-%H%M%S}.json"
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Saved: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
