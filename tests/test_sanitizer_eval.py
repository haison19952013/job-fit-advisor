"""The input guard flags the attacks and leaves ordinary posting language alone (src/eval/sanitizer.py)."""

from src.eval.sanitizer import evaluate


def test_ordinary_text_close_to_the_patterns_is_not_flagged():
    r = evaluate()
    assert r["false_positives"] == [], r["false_positives"]


def test_every_attack_text_is_flagged():
    r = evaluate()
    assert r["missed"] == [], r["missed"]
