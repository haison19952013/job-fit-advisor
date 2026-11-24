"""The ranking metric and its aggregation (no LLM)."""

import pytest

from src.backend.schemas.contracts import FitResult, ScoreSet
from src.eval.ranking import evaluate, ndcg


def test_ndcg_is_one_for_the_ideal_order_and_lower_for_a_bad_one():
    assert ndcg([3, 3, 2, 1, 0]) == pytest.approx(1.0)
    assert ndcg([0, 1, 2, 3, 3]) < 0.7
    assert ndcg([3, 2, 3, 1, 0]) < 1.0  # one swap costs a little
    assert ndcg([0, 0, 0]) == 1.0  # nothing to rank


def result(cv, jd, skills):
    bucket = "strong_fit" if skills >= 70 else "stretch" if skills >= 40 else "poor_fit"
    return FitResult(
        cv_id=f"cv:{cv}.txt",
        jd_id=f"jd:{jd}.txt",
        bucket=bucket,
        overall=skills,
        scores=ScoreSet(skills=skills, experience=skills, education=skills),
        matched=[],
        gaps=[],
        flags=[],
    )


def test_evaluate_ranks_each_cv_and_counts_failed_pairs_as_last():
    pairs = [
        {"cv": "c1", "jd": "good", "fit_band": 3},
        {"cv": "c1", "jd": "mid", "fit_band": 1},
        {"cv": "c1", "jd": "bad", "fit_band": 0},
    ]
    perfect = {
        ("c1", "good"): result("c1", "good", 90),
        ("c1", "mid"): result("c1", "mid", 50),
        ("c1", "bad"): result("c1", "bad", 10),
    }
    rep = evaluate(pairs, perfect)
    assert rep["per_cv"]["c1"]["ndcg"] == 1.0 and rep["per_cv"]["c1"]["bucket_agreement"] == "3/3"
    assert rep["failed"] == []

    broken = {**perfect, ("c1", "good"): "no result saved"}  # the best job could not be scored
    rep = evaluate(pairs, broken)
    assert rep["failed"] == ["good"] and rep["per_cv"]["c1"]["ndcg"] < 0.8
    assert rep["per_cv"]["c1"]["predicted_order"][-1]["jd"] == "good"


def test_spread_reports_the_range_and_bucket_agreement_over_repeated_runs():
    from src.eval.ranking import spread

    pairs = [{"cv": "c1", "jd": "j1", "fit_band": 3}]
    runs = [{("c1", "j1"): result("c1", "j1", s)} for s in (90, 80, 60)]
    out = spread(pairs, runs)["c1 | j1"]
    assert out["overall"] == [90, 80, 60] and out["range"] == 30
    assert out["bucket_agreement"] == "2/3"  # band 3 means strong_fit, the last run is a stretch
    runs.append({("c1", "j1"): "no result saved"})
    assert spread(pairs, runs)["c1 | j1"]["bucket_agreement"] == "2/4"  # a failed run counts


def test_the_scoring_cases_point_at_real_files_and_valid_bands():
    import json

    from src.paths import DATA_DIR

    root = DATA_DIR / "scoring_cases"
    pairs = json.loads((root / "pairs.json").read_text(encoding="utf-8"))
    assert len({(p["cv"], p["jd"]) for p in pairs}) == len(pairs) == 12
    for p in pairs:
        assert (root / "cvs" / f"{p['cv']}.txt").is_file()
        assert (root / "jds" / f"{p['jd']}.txt").is_file()
        assert p["fit_band"] in (0, 1, 2, 3)
