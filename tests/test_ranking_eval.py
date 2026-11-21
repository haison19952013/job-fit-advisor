"""The ranking metric and its aggregation (no LLM)."""

import pytest

from src.backend.schemas.contracts import FitAssessment, ScoreSet
from src.backend.services.fit_scoring import build_result
from src.eval.ranking import evaluate, ndcg


def test_ndcg_is_one_for_the_ideal_order_and_lower_for_a_bad_one():
    assert ndcg([3, 3, 2, 1, 0]) == pytest.approx(1.0)
    assert ndcg([0, 1, 2, 3, 3]) < 0.7
    assert ndcg([3, 2, 3, 1, 0]) < 1.0  # one swap costs a little
    assert ndcg([0, 0, 0]) == 1.0  # nothing to rank


def result(cv, jd, skills):
    a = FitAssessment(
        scores=ScoreSet(skills=skills, experience=skills, education=skills), matched=[]
    )
    return build_result(f"cv:{cv}.txt", f"jd:{jd}.txt", a)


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
