"""Ranking baseline: score every labelled (CV, JD) pair and compare the order with the human bands.

Run: uv run python src/eval/ranking.py [--cv SUBSTRING] [--concurrency N] [--cases DIR] [--repeat N]
`--cases scoring_cases` uses the extra synthetic cases in data/scoring_cases (multi-level JD,
overlapping dates, a missing core requirement, certificate only); `--repeat N` runs every pair N
times and reports the run-to-run spread of the overall score.

For each CV the JDs are ranked with the same rule the report uses (overall, then fewer gaps, then
more evidence) and scored with NDCG against the hand-assigned fit bands (0-3) in
data/labels/pairs.json. It also reports how often the bucket agrees with the band
(bands 3 and 2 -> strong_fit, 1 -> stretch, 0 -> poor_fit). Results are saved to
data/eval_runs/ranking_<model>_<timestamp>.json so a baseline can be compared later.
"""

import argparse
import asyncio
import json
import math
import re
import sys
import time
from collections import defaultdict
from datetime import UTC, datetime

from src.backend.agents.intake.output import IntakeError
from src.backend.schemas.contracts import FitResult, JobSpec
from src.backend.services.report import rank
from src.backend.tools import parse_tools
from src.config import settings
from src.eval.common import EVAL_KEY, EVAL_USER, build_eval_harness, use_memory_store
from src.eval.runners import ScoringError, run_intake, run_scoring
from src.paths import CVS_DIR, DATA_DIR, JDS_DIR

BAND_TO_BUCKET = {3: "strong_fit", 2: "strong_fit", 1: "stretch", 0: "poor_fit"}
RUNS_DIR = DATA_DIR / "eval_runs"


def dcg(relevances: list[int]) -> float:
    return sum(rel / math.log2(i + 2) for i, rel in enumerate(relevances))


def ndcg(ranked_bands: list[int]) -> float:
    ideal = dcg(sorted(ranked_bands, reverse=True))
    return dcg(ranked_bands) / ideal if ideal else 1.0


def _file(folder, stem: str) -> str:
    return next(p.name for p in sorted(folder.iterdir()) if p.stem == stem)


async def run_pairs(pairs: list[dict], concurrency: int, cvs_dir=CVS_DIR, jds_dir=JDS_DIR):
    use_memory_store()
    harness, model = build_eval_harness(), settings.build_llm()
    limit = asyncio.Semaphore(concurrency)
    results: dict[tuple[str, str], FitResult | str] = {}
    specs: dict[str, JobSpec | None] = {}  # each JD is read once: the score uses its minimum years

    reading = asyncio.Lock()

    async def spec_of(jd_file: str) -> JobSpec | None:
        async with reading:  # pairs sharing a JD wait for the one read instead of repeating it
            if jd_file not in specs:
                try:
                    specs[jd_file] = await run_intake(
                        "jd",
                        harness=harness,
                        model=model,
                        user_id=EVAL_USER,
                        api_key=EVAL_KEY,
                        file_id=jd_file,
                    )
                except IntakeError:
                    specs[jd_file] = None  # scored without a minimum, as a posting that states none
        return specs[jd_file]

    async def one(pair: dict) -> None:
        cv_file, jd_file = _file(cvs_dir, pair["cv"]), _file(jds_dir, pair["jd"])
        if cv_file.endswith(".pdf"):  # the .txt copy is the ground-truth text; use it for scoring
            cv_file = f"{pair['cv']}.txt"
        async with limit:
            try:
                results[(pair["cv"], pair["jd"])] = await run_scoring(
                    harness=harness,
                    model=model,
                    user_id=EVAL_USER,
                    api_key=EVAL_KEY,
                    cv_file=cv_file,
                    jd_file=jd_file,
                    spec=await spec_of(jd_file),
                )
            except ScoringError as e:
                results[(pair["cv"], pair["jd"])] = str(e)[:100]

    await asyncio.gather(*[one(p) for p in pairs])
    return results, harness, specs


def evaluate(pairs: list[dict], results: dict) -> dict:
    by_cv = defaultdict(list)
    for p in pairs:
        by_cv[p["cv"]].append(p)
    report = {"per_cv": {}, "failed": []}
    for cv, items in by_cv.items():
        band = {p["jd"]: p["fit_band"] for p in items}
        scored = [(p, results[(cv, p["jd"])]) for p in items]
        ok = [r for _, r in scored if isinstance(r, FitResult)]
        report["failed"] += [p["jd"] for p, r in scored if not isinstance(r, FitResult)]
        # a pair that could not be scored goes last, so a failure costs ranking quality
        order = [r.jd_id.split(":", 1)[1].rsplit(".", 1)[0] for r in rank(ok)]
        order += [p["jd"] for p, r in scored if not isinstance(r, FitResult)]
        agree = sum(BAND_TO_BUCKET[band[r.jd_id[3:].rsplit(".", 1)[0]]] == r.bucket for r in ok)
        # the same ranking from the scores the model committed before it saw the text checks
        first = [
            r.model_copy(update={"overall": r.initial.overall}) if r.initial else r for r in ok
        ]
        first_order = [r.jd_id.split(":", 1)[1].rsplit(".", 1)[0] for r in rank(first)]
        first_order += [p["jd"] for p, r in scored if not isinstance(r, FitResult)]
        report["per_cv"][cv] = {
            "ndcg": round(ndcg([band[j] for j in order]), 4),
            "ndcg_initial": round(ndcg([band[j] for j in first_order]), 4),
            "revisions": [
                {
                    "jd": r.jd_id[3:].rsplit(".", 1)[0],
                    "band": band[r.jd_id[3:].rsplit(".", 1)[0]],
                    "finalized": r.finalized,
                    "initial": r.initial and r.initial.overall,
                    "final": r.overall,
                    "skills": [r.initial and r.initial.skills, r.scores.skills],
                    "education": [r.initial and r.initial.education, r.scores.education],
                    "skills_check": r.checks and r.checks.skills_signal,
                    "education_check": r.checks and r.checks.education_signal,
                }
                for r in ok
            ],
            "bucket_agreement": f"{agree}/{len(items)}",
            "predicted_order": [
                {"jd": j, "band": band[j], "overall": next(
                    (r.overall for r in ok if r.jd_id[3:].rsplit('.', 1)[0] == j), None)}
                for j in order
            ],
        }  # fmt: skip
    values = [v["ndcg"] for v in report["per_cv"].values()]
    report["mean_ndcg"] = round(sum(values) / len(values), 4)
    first = [v["ndcg_initial"] for v in report["per_cv"].values()]
    report["mean_ndcg_initial"] = round(sum(first) / len(first), 4)
    return report


def spread(pairs: list[dict], runs: list[dict]) -> dict:
    """Run-to-run variation per pair over repeated runs: the overall scores, their range, and how
    many runs agreed with the labelled band's bucket. `runs` are `run_pairs` results."""
    out = {}
    for p in pairs:
        key = (p["cv"], p["jd"])
        done = [r[key] for r in runs if isinstance(r[key], FitResult)]
        overall = [r.overall for r in done]
        out[f"{p['cv']} | {p['jd']}"] = {
            "band": p["fit_band"],
            "overall": overall,
            "range": max(overall) - min(overall) if overall else None,
            "buckets": [r.bucket for r in done],
            "years": [r.relevant_years for r in done],
            "periods": [
                [f"{x.start}..{x.end} {x.relevance}: {x.cv_span[:50]}" for x in r.periods]
                for r in done
            ],
            "bucket_agreement": f"{sum(r.bucket == BAND_TO_BUCKET[p['fit_band']] for r in done)}/{len(runs)}",
        }
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cv", help="only CVs whose name contains this text")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument(
        "--cases",
        help="a folder under data/ with cvs/, jds/ and pairs.json (for example scoring_cases) "
        "instead of the main labelled set",
    )
    ap.add_argument("--repeat", type=int, default=1, help="run every pair this many times")
    args = ap.parse_args()
    root = DATA_DIR / args.cases if args.cases else None
    cvs_dir, jds_dir = (root / "cvs", root / "jds") if root else (CVS_DIR, JDS_DIR)
    pairs_file = (root or DATA_DIR / "labels") / "pairs.json"
    pairs = json.loads(pairs_file.read_text(encoding="utf-8"))
    pairs = [p for p in pairs if not args.cv or args.cv in p["cv"]]
    print(
        f"Model: {settings.active_model} (provider {settings.provider_of()}); {len(pairs)} pairs"
        f" x {args.repeat}"
    )
    started = time.perf_counter()
    runs, rows, read_specs = [], [], {}
    original = parse_tools.CVS_DIR, parse_tools.JDS_DIR
    parse_tools.CVS_DIR, parse_tools.JDS_DIR = cvs_dir, jds_dir  # the parse tools read from here
    try:
        for _ in range(args.repeat):
            results, harness, specs = asyncio.run(
                run_pairs(pairs, args.concurrency, cvs_dir, jds_dir)
            )
            runs.append(results)
            for jd, spec in specs.items():  # what the JD intake read, per run
                read_specs.setdefault(jd, []).append(
                    spec
                    and {
                        "min_years": spec.min_years,
                        "levels": [lv.model_dump() for lv in spec.levels],
                        "core": spec.core,
                        "must_have": spec.must_have,
                        "education_required": spec.education_required,
                    }
                )
            rows += harness.audit.rows()
    finally:
        parse_tools.CVS_DIR, parse_tools.JDS_DIR = original
    evaluated = [evaluate(pairs, results) for results in runs]
    report = evaluated[0]
    report["mean_ndcg"] = round(sum(e["mean_ndcg"] for e in evaluated) / len(evaluated), 4)
    report["mean_ndcg_initial"] = round(
        sum(e["mean_ndcg_initial"] for e in evaluated) / len(evaluated), 4
    )
    report["failed"] = sorted({f for e in evaluated for f in e["failed"]})
    if args.repeat > 1 or args.cases:
        report["repeats"] = args.repeat
        report["ndcg_by_run"] = [e["mean_ndcg"] for e in evaluated]
        report["spread"] = spread(pairs, runs)
    report["jd_specs"] = read_specs
    report |= {
        "model": settings.active_model,
        "provider": settings.provider_of(),
        "pairs": len(pairs),
        "seconds": round(time.perf_counter() - started),
        "audited_calls": len(rows),
        "denied_calls": sum(r["decision"] == "deny" for r in rows),
        "errored_calls": sum(r["result_status"] not in ("ok", None) for r in rows),
    }
    for cv, v in report["per_cv"].items():
        print(f"\n{cv}: NDCG {v['ndcg']:.3f}, bucket agreement {v['bucket_agreement']}")
        for item in v["predicted_order"]:
            print(f"   band {item['band']}  overall {item['overall']}  {item['jd']}")
    if "spread" in report:
        print("\nPer pair over the runs (band, overall scores, range, bucket agreement):")
        for name, s in report["spread"].items():
            print(f"   band {s['band']}  {s['overall']}  range {s['range']}  "
                  f"{s['bucket_agreement']}  {name}")  # fmt: skip
    moves = [
        abs(x["final"] - x["initial"])
        for e in evaluated
        for v in e["per_cv"].values()
        for x in v["revisions"]
        if x["initial"] is not None
    ]
    done = sum(x["finalized"] for v in evaluated[0]["per_cv"].values() for x in v["revisions"])
    print(f"\nFirst scores (before the text checks): mean NDCG {report['mean_ndcg_initial']:.3f}")
    print(f"Finalized {done}/{len(pairs)} pairs in run 1; mean overall move "
          f"{sum(moves) / len(moves) if moves else 0:.1f}")  # fmt: skip
    print(f"\nMean NDCG: {report['mean_ndcg']:.3f}  ({report['seconds']} s)")
    print(f"Failed pairs: {report['failed'] or 'none'}")
    print(f"Harness: {report['audited_calls']} calls audited, {report['denied_calls']} denied, "
          f"{report['errored_calls']} errored")  # fmt: skip
    RUNS_DIR.mkdir(exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9.-]+", "_", settings.active_model)
    out = RUNS_DIR / f"ranking_{slug}_{datetime.now(UTC):%Y%m%d-%H%M%S}.json"
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Saved: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
