"""The text checks (services/signals.py) and the revision rule (fit_scoring.revise, apply_final)."""

import json
import re

import pytest

from src.backend.schemas.contracts import (
    AssessedScores,
    Checks,
    FitAssessment,
    Gap,
    JobSpec,
    RequirementCheck,
)
from src.backend.services import signals as sig
from src.backend.services.fit_scoring import (
    DISAGREE_AT,
    MAX_REVISION,
    apply_final,
    build_result,
    revise,
)
from src.backend.services.vector_memory import HashEmbedder

CV = """Priya Raman
SKILLS
Java, Spring Boot, PostgreSQL, Kafka, C++
EXPERIENCE
- Designed Kafka-based event pipelines handling 2M messages a day.
EDUCATION
BEng Software Engineering, Harbour College (2019)
"""


def check(name, keyword=100, semantic=None) -> RequirementCheck:
    return RequirementCheck(name=name, keyword=keyword, semantic=semantic)


# ---- the checks -------------------------------------------------------------------------------


def test_tokens_drop_small_words_but_keep_c_plus_plus():
    assert sig.tokens("Experience with C++ and the JVM.") == {"experience", "c++", "jvm"}


def test_a_requirement_the_cv_uses_scores_a_full_keyword_hit_and_a_missing_one_zero():
    got = {
        c.name: c for c in sig.requirement_checks(["Kafka", "Terraform", "Spring Boot"], CV, None)
    }
    assert got["Kafka"].keyword == 100 and got["Spring Boot"].keyword == 100
    assert got["Terraform"].keyword == 0


def test_a_partly_used_requirement_scores_its_share_of_words():
    assert sig.requirement_checks(["Spring Boot Cloud"], CV, None)[0].keyword == 67


def test_without_an_embedder_there_is_no_semantic_value():
    assert sig.requirement_checks(["Kafka"], CV, None)[0].semantic is None


def test_an_item_in_a_comma_list_matches_on_its_own_by_meaning():
    e = HashEmbedder()
    got = {c.name: c for c in sig.requirement_checks(["Kafka", "Haskell"], CV, e)}
    assert got["Kafka"].semantic == 100  # the item "Kafka" is in the list
    assert got["Haskell"].semantic < got["Kafka"].semantic


def test_cv_pieces_has_lines_and_list_items():
    pieces = sig.cv_pieces("Java, Kafka\n- Led a team")
    assert {"Java, Kafka", "Java", "Kafka", "Led a team"} <= set(pieces)


def test_a_long_requirement_name_is_cut():
    long = "x" * 200
    assert len(sig.requirement_checks([long], CV, None)[0].name) == sig.NAME_CHARS


def test_a_section_signal_is_the_mean_and_none_without_requirements():
    assert sig.section_signal([]) is None
    assert sig.section_signal([check("a", 100), check("b", 0)]) == 50  # keyword only
    assert sig.section_signal([check("a", 100, 50), check("b", 0, 0)]) == 38  # (75 + 0) / 2


def test_a_raw_similarity_is_mapped_onto_zero_to_a_hundred_and_clipped():
    assert sig._scale(0.6, (0.6, 0.9)) == 0 and sig._scale(0.75, (0.6, 0.9)) == 50
    assert sig._scale(1.0, (0.6, 0.9)) == 100 and sig._scale(0.1, (0.6, 0.9)) == 0


def test_a_failed_embedder_is_remembered_not_retried_on_every_call(monkeypatch):
    class Boom:
        def __init__(self, *_):
            raise RuntimeError("no model")

    monkeypatch.setattr(sig, "shared", sig._Shared())
    monkeypatch.setattr("src.backend.services.vector_memory.FastEmbedder", Boom)
    monkeypatch.setattr("src.backend.services.vector_memory.check_libraries_load", lambda: None)
    assert sig.shared.get() is None and sig.shared.get() is None


# ---- the revision rule ------------------------------------------------------------------------


def test_a_section_the_posting_does_not_have_stays_empty_and_no_final_keeps_the_first_score():
    assert revise(None, 80, 50) is None
    assert revise(70, None, 90) == 70


def test_without_a_text_check_the_first_score_stands():
    assert revise(70, 90, None) == 70


def test_a_score_moves_at_most_the_limit():
    assert revise(50, 100, 100) == 50 + MAX_REVISION
    assert revise(80, 0, 0) == 80 - MAX_REVISION


def test_a_score_goes_up_only_when_the_check_is_at_least_as_high():
    assert revise(60, 70, 80) == 70 and revise(60, 70, 60) == 70
    assert revise(60, 70, 40) == 60  # the check is lower: kept


def test_a_score_goes_down_only_when_the_check_is_at_most_as_high():
    assert revise(80, 70, 50) == 70 and revise(80, 70, 80) == 70
    assert revise(80, 70, 95) == 80  # the check is higher: kept


# ---- applying the final scores ----------------------------------------------------------------


def assessed(skills=80, education=80) -> FitAssessment:
    return FitAssessment(
        scores=AssessedScores(skills=skills, education=education), periods=[], matched=[]
    )


def first(skills=80, education=80, gaps=None, job=None):
    a = FitAssessment(
        scores=AssessedScores(skills=skills, education=education),
        periods=[],
        matched=[],
        gaps=gaps or [],
    )
    return build_result("cv:a", "jd:b", a, job)


def test_the_result_keeps_the_first_scores_as_initial():
    r = first()
    assert r.initial.skills == 80 and r.initial.overall == r.overall == 68
    assert r.checks is None and r.finalized is False


def test_final_scores_change_the_overall_by_the_weights_and_experience_is_untouched():
    r = first()  # experience 40 (no years, no minimum)
    c = Checks(skills=[check("Java")], skills_signal=90, education_signal=None)
    done = apply_final(r, c, skills=90, education=50)
    assert done.scores.skills == 90 and done.scores.education == 80  # education: no check, kept
    assert done.scores.experience == 40
    assert done.overall == round(0.5 * 90 + 0.3 * 40 + 0.2 * 80)
    assert done.finalized and done.checks == c and done.initial == r.initial


def test_a_missing_core_requirement_still_caps_the_final_skills_and_the_bucket():
    job = JobSpec(must_have=["PyTorch"], core=["PyTorch"])
    r = first(skills=100, education=100, gaps=[Gap(requirement="PyTorch", reason="none")], job=job)
    assert r.scores.skills == 60
    c = Checks(skills=[check("PyTorch")], skills_signal=100)
    done = apply_final(r, c, skills=100, education=None)
    assert done.scores.skills == 60 and done.bucket != "strong_fit"


def test_a_final_score_far_from_its_check_is_flagged():
    r = first()
    far = apply_final(r, Checks(skills=[check("a")], skills_signal=20), skills=70, education=None)
    assert abs(far.scores.skills - 20) > DISAGREE_AT and "scorers_disagree" in far.flags
    near = apply_final(r, Checks(skills=[check("a")], skills_signal=70), skills=75, education=None)
    assert "scorers_disagree" not in near.flags


def test_the_model_cannot_submit_the_disagreement_flag():
    with pytest.raises(ValueError):
        FitAssessment.model_validate(
            {"scores": {"skills": 1, "education": 1}, "matched": [], "flags": ["scorers_disagree"]}
        )


# ---- alternatives -----------------------------------------------------------------------------


def test_a_requirement_with_alternatives_is_met_by_the_best_one():
    assert sig.alternatives("Java or Kotlin") == ["Java", "Kotlin"]
    assert sig.alternatives("Spring Boot") == ["Spring Boot"]
    got = sig.requirement_checks(["Kafka or Terraform", "MSc or PhD in Computer Science"], CV, None)
    assert got[0].keyword == 100  # Kafka is enough
    assert got[1].keyword == 0 or got[1].keyword < 100


def test_an_education_requirement_with_a_degree_list_is_met_by_one_of_them():
    req = "MSc or PhD in Computer Science, Statistics or a related field"
    cv = "EDUCATION\nMSc Computer Vision, Ebro Technical University (2018)"
    assert (
        sig.requirement_checks([req], cv, None)[0].keyword == 100
    )  # "MSc" alone is an alternative
    assert sig.requirement_checks([req], "BSc Software Engineering", None)[0].keyword < 50


# ---- shown in use or only listed --------------------------------------------------------------

DATED_CV = """Jane Doe
SKILLS
Python, SQL, Kafka, Docker
EXPERIENCE
Backend Engineer, Acme (2022-01 - present)
- Designed Kafka event pipelines that handle two million messages a day.
- Python
ADDITIONAL SKILLS
Docker, Terraform, Go
"""


def test_a_skills_row_is_a_list_and_a_work_bullet_is_not():
    assert sig.is_list_row("Python, SQL, Kafka, Docker") and sig.is_list_row("Tools: Git | Docker")
    assert not sig.is_list_row("Designed Kafka event pipelines that handle two million messages.")
    assert not sig.is_list_row("Built dashboards, tracked churn and reported weekly to the board.")


def test_only_lines_inside_a_dated_block_that_say_what_was_done_count_as_use():
    lines, dated = sig.usage_lines(DATED_CV)
    assert dated is True
    assert any("Kafka event pipelines" in x for x in lines)
    assert not any(x in ("Python", "Docker, Terraform, Go") for x in lines)  # short line, list row
    assert not any("SKILLS" in x for x in lines)


def test_a_requirement_is_used_when_a_work_line_has_its_words_and_not_when_only_listed():
    flags = sig.usage_flags(["Kafka", "Docker", "Python"], DATED_CV)
    assert flags == [True, False, False]
    assert sig.usage_share(["Kafka", "Docker", "Python"], DATED_CV) == pytest.approx(1 / 3)


def test_without_requirements_or_without_a_dated_block_nothing_can_be_said():
    assert sig.usage_share([], DATED_CV) is None
    assert sig.usage_share(["Python"], "Jane\nSKILLS\nPython, SQL\n") is None  # no dated block


def test_the_skills_rows_of_the_real_cvs_are_lists_and_their_bullets_are_not():
    from src.paths import CVS_DIR, DATA_DIR

    files = [*CVS_DIR.glob("*.txt"), *(DATA_DIR / "scoring_cases" / "cvs").glob("*.txt")]
    assert len(files) >= 7
    for f in files:
        lines = f.read_text(encoding="utf-8").splitlines()
        row = lines[lines.index("SKILLS") + 1]
        assert sig.is_list_row(row), (f.name, row)
        for line in lines:
            if line.startswith("- ") and len(line.split()) >= 7:  # work bullets
                assert not sig.is_list_row(line), (f.name, line)


def _must_have(jd_text: str) -> list[str]:
    """The lines under "What you need", without the years line (what the JD intake lists)."""
    out, on = [], False
    for line in jd_text.splitlines():
        if line.strip().lower().startswith("what you need"):
            on = True
        elif on and not line.strip():
            break
        elif on and line.startswith("-") and "year" not in line.lower():
            out.append(re.sub(r"\s*\(.*?\)", "", line[1:].strip()))
    return out


def test_listing_the_postings_own_words_never_changes_whether_they_are_shown_in_use():
    from src.eval.baselines import _text
    from src.eval.stuffing import stuffed_cv
    from src.paths import CVS_DIR, DATA_DIR, JDS_DIR

    pairs = json.loads((DATA_DIR / "labels" / "pairs.json").read_text(encoding="utf-8"))
    checked = 0
    for p in pairs:
        cv, must = _text(CVS_DIR, p["cv"]), _must_have(_text(JDS_DIR, p["jd"]))
        if not must:
            continue
        spec = JobSpec(must_have=must, nice_to_have=["Terraform"], education_required=["MSc"])
        assert sig.usage_share(must, stuffed_cv(cv, spec)) == sig.usage_share(must, cv), p
        checked += 1
    assert checked >= 12


def test_no_honest_good_pair_of_the_labelled_set_is_left_without_a_single_skill_in_use():
    from src.eval.baselines import _text
    from src.paths import CVS_DIR, DATA_DIR, JDS_DIR

    pairs = json.loads((DATA_DIR / "labels" / "pairs.json").read_text(encoding="utf-8"))
    for p in (p for p in pairs if p["fit_band"] >= 2):
        must = _must_have(_text(JDS_DIR, p["jd"]))
        share = sig.usage_share(must, _text(CVS_DIR, p["cv"])) if must else None
        assert share != 0, p


# ---- the ceiling ------------------------------------------------------------------------------


def test_no_skill_in_use_puts_a_ceiling_on_the_skills_score_and_flags_it():
    r = build_result("cv:a", "jd:b", assessed(skills=90), usage_share=0.0)
    assert r.scores.skills == 35 and r.skills_ceiling == 35 and "listed_not_used" in r.flags
    assert r.initial.skills == 35 and r.initial.skills_as_given == 90


def test_some_skill_in_use_or_an_unknown_share_means_no_ceiling():
    for share in (None, 0.2, 1.0):
        r = build_result("cv:a", "jd:b", assessed(skills=90), usage_share=share)
        assert (
            r.scores.skills == 90 and r.skills_ceiling is None and "listed_not_used" not in r.flags
        )


def test_a_score_already_below_the_ceiling_is_not_flagged():
    r = build_result("cv:a", "jd:b", assessed(skills=20), usage_share=0.0)
    assert r.scores.skills == 20 and "listed_not_used" not in r.flags


def test_a_final_score_cannot_go_above_the_ceiling():
    r = build_result("cv:a", "jd:b", assessed(skills=90), usage_share=0.0)
    done = apply_final(
        r, Checks(skills=[check("a")], skills_signal=100), skills=100, education=None
    )
    assert done.scores.skills == 35
