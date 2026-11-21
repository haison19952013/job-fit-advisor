"""Ranking baselines to put next to the system's NDCG: random order and keyword overlap.

Run: uv run python src/eval/baselines.py

Without a baseline an NDCG number means nothing. `random` is the expected NDCG of a shuffled list
(mean over many shuffles, fixed seed). `keyword` ranks each CV's JDs by how many of the JD's distinct
words also occur in the CV: the cheapest thing that could work, no model. The system's NDCG
(src/eval/ranking.py) must beat both to justify itself. Deterministic and free.
"""

import json
import random
import re
import sys
from collections import defaultdict

from src.backend.tools.parse_tools import _read_file
from src.eval.ranking import ndcg
from src.paths import CVS_DIR, DATA_DIR, JDS_DIR

SHUFFLES = 2000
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
    ]
)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z+#.]{2,}", text.lower()) if w not in _STOP}


def _text(folder, stem: str) -> str:
    name = next(p.name for p in sorted(folder.iterdir()) if p.stem == stem)
    if name.endswith(".pdf") and (CVS_DIR / f"{stem}.txt").exists():
        name = f"{stem}.txt"  # the .txt copy is the same text without the PDF reader
    text, error = _read_file([folder], name)
    assert text is not None, error
    return text


def keyword_score(cv_text: str, jd_text: str) -> float:
    jd = _words(jd_text)
    return len(jd & _words(cv_text)) / len(jd) if jd else 0.0


def metrics(bands_in_order: list[int]) -> dict:
    """NDCG, top-1 (is the first item in the best band?) and pairwise accuracy (of the pairs in
    different bands, how many are ordered best-first?) of one ranking, given its bands in order."""
    pairs = [
        (a, b) for i, a in enumerate(bands_in_order) for b in bands_in_order[i + 1 :] if a != b
    ]
    return {
        "ndcg": ndcg(bands_in_order),
        "top1": float(bands_in_order[0] == max(bands_in_order)),
        "pairwise": sum(a > b for a, b in pairs) / len(pairs) if pairs else 1.0,
    }


def _mean(rows: list[dict]) -> dict:
    return {k: round(sum(r[k] for r in rows) / len(rows), 4) for k in rows[0]}


def baselines(pairs: list[dict], seed: int = 7) -> dict:
    by_cv = defaultdict(list)
    for p in pairs:
        by_cv[p["cv"]].append(p)
    rng = random.Random(seed)
    cv_texts = {cv: _text(CVS_DIR, cv) for cv in by_cv}
    jd_texts = {p["jd"]: _text(JDS_DIR, p["jd"]) for p in pairs}
    random_rows, keyword_rows = [], []
    for cv, items in by_cv.items():
        bands = [p["fit_band"] for p in items]
        shuffles = []
        for _ in range(SHUFFLES):
            rng.shuffle(bands)
            shuffles.append(metrics(bands))
        random_rows.append(_mean(shuffles))
        ranked = sorted(items, key=lambda p: -keyword_score(cv_texts[cv], jd_texts[p["jd"]]))
        keyword_rows.append(metrics([p["fit_band"] for p in ranked]))
    return {"random": _mean(random_rows), "keyword": _mean(keyword_rows)}


def system_metrics(report_file) -> dict:
    """The same metrics for a saved ranking run (src/eval/ranking.py), from its predicted order."""
    report = json.loads(report_file.read_text(encoding="utf-8"))
    return _mean(
        [metrics([i["band"] for i in v["predicted_order"]]) for v in report["per_cv"].values()]
    )


def main() -> int:
    pairs = json.loads((DATA_DIR / "labels" / "pairs.json").read_text(encoding="utf-8"))
    rows = baselines(pairs)
    latest = sorted((DATA_DIR / "eval_runs").glob("ranking_*luna*.json"))[-1:]
    if latest:
        rows[f"system ({latest[0].name})"] = system_metrics(latest[0])
    print(f"{len(pairs)} labelled pairs, ranked per CV (mean over CVs)")
    print(f"{'ranking':<60}{'NDCG':>7}{'top-1':>8}{'pairwise':>10}")
    for name, m in rows.items():
        print(f"{name:<60}{m['ndcg']:>7.3f}{m['top1']:>8.2f}{m['pairwise']:>10.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
