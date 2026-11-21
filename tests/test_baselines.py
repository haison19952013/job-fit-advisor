"""Ranking baselines (src/eval/baselines.py): the metrics are right and the order random < keyword holds."""

import json

from src.eval.baselines import baselines, metrics
from src.paths import DATA_DIR


def test_a_perfect_order_scores_one_everywhere():
    m = metrics([3, 2, 1, 0])
    assert m == {"ndcg": 1.0, "top1": 1.0, "pairwise": 1.0}


def test_a_reversed_order_has_no_pair_right_and_a_wrong_first_item():
    m = metrics([0, 1, 2, 3])
    assert m["top1"] == 0.0 and m["pairwise"] == 0.0 and m["ndcg"] < 0.7


def test_ties_do_not_count_as_pairs():
    assert metrics([2, 2, 2])["pairwise"] == 1.0


def test_random_is_the_floor_and_keyword_overlap_is_better_than_random():
    pairs = json.loads((DATA_DIR / "labels" / "pairs.json").read_text(encoding="utf-8"))
    r = baselines(pairs)
    assert 0.45 < r["random"]["pairwise"] < 0.55
    assert r["keyword"]["pairwise"] > r["random"]["pairwise"]
    assert r["keyword"]["ndcg"] > r["random"]["ndcg"]
