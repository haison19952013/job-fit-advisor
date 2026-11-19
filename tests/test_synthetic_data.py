"""The synthetic eval data is complete and consistent (Sprint 2 day 1)."""

import json

from src.paths import DATA_DIR

LABELS = DATA_DIR / "labels"


def _load(name):
    return json.loads((LABELS / name).read_text(encoding="utf-8"))


def test_expected_files_exist():
    assert len(list((DATA_DIR / "cvs").glob("*.txt"))) == 3
    assert len(list((DATA_DIR / "cvs").glob("*.pdf"))) == 3
    jds = [p for p in (DATA_DIR / "jds").iterdir() if p.suffix in (".txt", ".pdf")]
    assert len(jds) == 8
    assert any(p.suffix == ".pdf" for p in jds) and any(p.suffix == ".txt" for p in jds)


def test_pairs_cover_every_cv_jd_combination_with_valid_bands():
    pairs = _load("pairs.json")
    assert len(pairs) == 24 and len({(p["cv"], p["jd"]) for p in pairs}) == 24
    assert {p["fit_band"] for p in pairs} == {0, 1, 2, 3}  # all bands are represented
    for p in pairs:
        jd = _load(p["jd"] + ".json")
        assert sorted(p["must_have_matched"] + p["gaps"]) == sorted(jd["must_have"])


def test_each_jd_text_contains_its_labelled_facts():
    for path in (DATA_DIR / "jds").glob("*.txt"):
        truth = _load(path.stem + ".json")
        text = path.read_text(encoding="utf-8")
        assert truth["title"] in text and truth["apply_email"] in text
        assert all(skill in text for skill in truth["must_have"])


def test_variation_the_plan_requires():
    jds = [_load(p.name) for p in LABELS.glob("jd_*.json")]
    assert {j["work_mode"] for j in jds} >= {"remote", "onsite", "hybrid", "unknown"}
    assert any(j["salary"] is None for j in jds) and any(j["salary"] for j in jds)
    assert len({j["company"] for j in jds}) == 3
    assert any(not j["must_have"] for j in jds)  # the vague JD
