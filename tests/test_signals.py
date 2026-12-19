"""The text checks (services/signals.py) and the revision rule (fit_scoring.revise, apply_final)."""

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
