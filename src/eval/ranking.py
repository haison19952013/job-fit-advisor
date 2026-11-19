"""Ranking baseline: score every labelled (CV, JD) pair and compare the order with the human bands.

Run: uv run python src/eval/ranking.py [--cv SUBSTRING] [--concurrency N]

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

from src.backend.agents.scoring import ScoringError, run_scoring
from src.backend.models.contracts import FitResult
from src.backend.services.report import rank
from src.config import settings
from src.eval.common import EVAL_KEY, EVAL_USER, build_eval_harness, use_memory_store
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


async def run_pairs(pairs: list[dict], concurrency: int):
    use_memory_store()
    harness, model = build_eval_harness(), settings.build_llm()
    limit = asyncio.Semaphore(concurrency)
    results: dict[tuple[str, str], FitResult | str] = {}

    async def one(pair: dict) -> None:
        cv_file, jd_file = _file(CVS_DIR, pair["cv"]), _file(JDS_DIR, pair["jd"])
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
                )
            except ScoringError as e:
                results[(pair["cv"], pair["jd"])] = str(e)[:100]

    await asyncio.gather(*[one(p) for p in pairs])
    return results, harness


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
        report["per_cv"][cv] = {
            "ndcg": round(ndcg([band[j] for j in order]), 4),
            "bucket_agreement": f"{agree}/{len(items)}",
            "predicted_order": [
                {"jd": j, "band": band[j], "overall": next(
                    (r.overall for r in ok if r.jd_id[3:].rsplit('.', 1)[0] == j), None)}
                for j in order
            ],
        }  # fmt: skip
    values = [v["ndcg"] for v in report["per_cv"].values()]
    report["mean_ndcg"] = round(sum(values) / len(values), 4)
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cv", help="only CVs whose name contains this text")
    ap.add_argument("--concurrency", type=int, default=4)
    args = ap.parse_args()
    pairs = json.loads((DATA_DIR / "labels" / "pairs.json").read_text(encoding="utf-8"))
    pairs = [p for p in pairs if not args.cv or args.cv in p["cv"]]
    print(f"Model: {settings.active_model} (provider {settings.llm_provider}); {len(pairs)} pairs")
    started = time.perf_counter()
    results, harness = asyncio.run(run_pairs(pairs, args.concurrency))
    report = evaluate(pairs, results)
    rows = harness.audit.rows()
    report |= {
        "model": settings.active_model,
        "provider": settings.llm_provider,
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
