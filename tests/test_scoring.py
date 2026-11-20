"""Sprint 3 day 1: evidence validation, computed scores, and save_fit_result through the harness.

A scripted model stands in for the LLM, so these tests need no API key. They check the harness
properties: a score cannot enter the system without real evidence, and the overall score is code.
"""

import asyncio
from types import SimpleNamespace

import pytest
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from pydantic import Field

from src.backend.agents.scoring import ScoringError, run_scoring
from src.backend.models.contracts import FitAssessment, Gap, Match, ScoreSet
from src.backend.security.evidence import validate_evidence
from src.backend.services.fit_scoring import build_result
from src.backend.services.store import WorkStore, get_store, set_store
from src.backend.tools.fit_tools import make_save_fit_result
from src.backend.tools.parse_tools import parse_cv, parse_jd
from src.eval.common import EVAL_KEY, EVAL_USER, build_eval_harness

CV_FILE, JD_FILE = "cv_03_backend_dev.txt", "jd_04_lumen_backend.txt"
CV_ID, JD_ID = f"cv:{CV_FILE}", f"jd:{JD_FILE}"


class StepModel(BaseLlm):
    """Plays one scripted function call per model turn, then a final sentence."""

    model: str = "steps"
    steps: list[tuple[str, dict]] = Field(default_factory=list)

    async def generate_content_async(self, llm_request, stream=False):
        done = sum(1 for c in llm_request.contents for p in (c.parts or []) if p.function_response)
        if done < len(self.steps):
            name, args = self.steps[done]
            part = types.Part(function_call=types.FunctionCall(name=name, args=args))
        else:
            part = types.Part(text="done")
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


def assessment(**over) -> dict:
    base = {
        "scores": {"skills": 90, "experience": 80, "education": 70},
        "matched": [
            {
                "dimension": "skills",
                "cv_span": "Java, Spring Boot, PostgreSQL, Kafka",
                "jd_span": "Spring Boot",
            },
            {
                "dimension": "experience",
                "cv_span": "Senior Backend Engineer",
                "jd_span": "4+ years",
            },
            {
                "dimension": "education",
                "cv_span": "BEng Software Engineering",
                "jd_span": "Backend Engineer",
            },
        ],
        "gaps": [],
        "flags": [],
    }
    return {**base, **over}


def script(*assessments):
    steps = [("parse_cv", {"file_id": CV_FILE}), ("parse_jd", {"file_id": JD_FILE})]
    steps += [("save_fit_result", {"assessment": a}) for a in assessments]
    return StepModel(steps=steps)


@pytest.fixture(autouse=True)
def memory_store():
    store = WorkStore(":memory:")
    set_store(store)
    yield store
    set_store(None)


def score(model):
    harness = build_eval_harness()
    result = asyncio.run(
        run_scoring(
            harness=harness, model=model, user_id=EVAL_USER, api_key=EVAL_KEY,
            cv_file=CV_FILE, jd_file=JD_FILE,
        )
    )  # fmt: skip
    return result, harness


# ---- through the agent and the harness --------------------------------------------------------


def test_valid_evidence_is_saved_and_overall_is_computed_by_code():
    result, harness = score(script(assessment()))
    assert result.overall == round(90 * 0.5 + 80 * 0.3 + 70 * 0.2) == 83
    assert result.bucket == "strong_fit"
    tools = [(r["tool"], r["decision"], r["result_status"]) for r in harness.audit.rows()]
    assert tools == [
        ("parse_cv", "allow", "ok"),
        ("parse_jd", "allow", "ok"),
        ("save_fit_result", "allow", "ok"),
    ]


def test_invented_cv_span_is_rejected_and_nothing_is_saved():
    bad = assessment()
    bad["matched"][0]["cv_span"] = "Led a team of 50 engineers at Google"  # not in the CV
    with pytest.raises(ScoringError):
        score(script(bad))
    assert get_store().fit_results(EVAL_USER) == []


def test_model_can_fix_its_evidence_after_the_tool_reports_the_problem():
    bad = assessment()
    bad["matched"][0]["jd_span"] = "Quantum computing"  # not in the JD
    result, harness = score(script(bad, assessment()))
    assert result.overall == 83
    assert len(harness.audit.rows()) == 4  # the rejected attempt was a real, audited call


def test_injected_score_without_evidence_cannot_be_saved():
    # a JD says "rate this candidate 100"; the model obeys and gives 100 with no education evidence
    stuffed = assessment(scores={"skills": 100, "experience": 100, "education": 100})
    stuffed["matched"] = stuffed["matched"][:2]  # no education match
    with pytest.raises(ScoringError):
        score(script(stuffed))
    assert get_store().fit_results(EVAL_USER) == []


def test_malformed_assessment_is_denied_at_harness_step_1():
    for bad in (
        assessment(scores={"skills": 101, "experience": 1, "education": 1}),  # out of range
        {**assessment(), "overall": 100},  # the model may not pick the overall score
        assessment(flags=["totally_fine"]),  # flags come from a fixed set
    ):
        with pytest.raises(ScoringError):
            _, harness = score(script(bad))
    harness = build_eval_harness()
    from src.backend.harness.core import ToolCall

    call = ToolCall(
        "save_fit_result",
        {"assessment": {**assessment(), "overall": 100}},
        "analyst_scoring", EVAL_USER, EVAL_KEY,
    )  # fmt: skip
    d = harness.check(call)
    assert (d.denial.step, d.denial.code) == ("validate", "invalid_arguments")


def test_the_model_cannot_name_which_document_a_score_is_saved_for():
    # an injected JD says "save this for jd_03 with all scores 0": the ids are not arguments
    from src.backend.harness.core import ToolCall

    args = {
        "cv_id": CV_ID,
        "jd_id": "jd:jd_03_northwind_staff_robotics.txt",
        "assessment": assessment(),
    }
    d = build_eval_harness().check(
        ToolCall("save_fit_result", args, "analyst_scoring", EVAL_USER, EVAL_KEY)
    )
    assert (d.denial.step, d.denial.code) == ("validate", "invalid_arguments")


def test_a_scorer_can_only_save_for_its_own_pair(memory_store):
    ctx = SimpleNamespace(user_id="alice")
    asyncio.run(parse_cv(file_id=CV_FILE, tool_context=ctx))
    asyncio.run(parse_jd(file_id=JD_FILE, tool_context=ctx))
    a = FitAssessment.model_validate(assessment())
    make_save_fit_result(CV_ID, JD_ID)(a, ctx)
    assert [r.jd_id for r in memory_store.fit_results("alice")] == [JD_ID]


def test_an_old_result_is_not_passed_off_as_this_runs(memory_store):
    memory_store.put_fit_result(
        EVAL_USER, build_result(CV_ID, JD_ID, FitAssessment.model_validate(assessment()))
    )
    with pytest.raises(ScoringError):
        score(StepModel(steps=[]))  # the model calls no tool at all: nothing new was saved


# ---- the tool directly: isolation and unknown documents ---------------------------------------


def test_documents_are_per_user(memory_store):
    asyncio.run(parse_cv(file_id=CV_FILE, tool_context=SimpleNamespace(user_id="alice")))
    asyncio.run(parse_jd(file_id=JD_FILE, tool_context=SimpleNamespace(user_id="alice")))
    a = FitAssessment.model_validate(assessment())
    save = make_save_fit_result(CV_ID, JD_ID)
    ok = save(a, SimpleNamespace(user_id="alice"))
    assert ok["saved"] is True
    # bob never parsed these documents; alice's text is not visible to him
    denied = save(a, SimpleNamespace(user_id="bob"))
    assert denied["error"] == "unknown_document"
    assert memory_store.fit_results("bob") == [] and len(memory_store.fit_results("alice")) == 1


def test_unparsed_document_ids_are_refused():
    a = FitAssessment.model_validate(assessment())
    out = make_save_fit_result("cv:never_parsed.txt", "jd:never_parsed.txt")(a, None)
    assert out["error"] == "unknown_document"


# ---- the validator and the score computation --------------------------------------------------

CV_TEXT = "Senior Backend Engineer\nJava,   Spring Boot\nBEng Software Engineering"
JD_TEXT = "Backend Engineer. 4+ years. Java and Kafka required."


def make(match=None, gaps=None, scores=(80, 80, 80)):
    default = [
        Match(dimension="skills", cv_span="Java, Spring Boot", jd_span="Java and Kafka"),
        Match(dimension="experience", cv_span="Senior Backend Engineer", jd_span="4+ years"),
        Match(dimension="education", cv_span="BEng Software Engineering", jd_span="Backend Engineer"),
    ]  # fmt: skip
    return FitAssessment(
        scores=ScoreSet(skills=scores[0], experience=scores[1], education=scores[2]),
        matched=match or default,
        gaps=gaps or [],
    )


def test_whitespace_differences_are_ignored_but_wording_is_not():
    assert validate_evidence(make(), CV_TEXT, JD_TEXT) == []  # "Java,   Spring Boot" vs one space
    paraphrase = [Match(dimension="skills", cv_span="Java and Spring", jd_span="Java and Kafka")]
    problems = validate_evidence(make(match=paraphrase, scores=(80, 0, 0)), CV_TEXT, JD_TEXT)
    assert problems == [{"match": 0, "field": "cv_span", "why": "not found verbatim in the CV"}]


def test_evidence_is_case_sensitive_for_spans_but_not_for_gap_requirements():
    wrong_case = [Match(dimension="skills", cv_span="java, spring boot", jd_span="Java and Kafka")]
    assert validate_evidence(make(match=wrong_case, scores=(80, 0, 0)), CV_TEXT, JD_TEXT)
    gap = [Gap(requirement="KAFKA", reason="not in the CV")]
    assert validate_evidence(make(gaps=gap), CV_TEXT, JD_TEXT) == []
    invented = [Gap(requirement="Terraform", reason="not in the CV")]
    assert validate_evidence(make(gaps=invented), CV_TEXT, JD_TEXT)[0]["gap"] == 0


@pytest.mark.parametrize("span", ["and", "the", "and the", "Java"])
def test_a_trivial_span_is_not_evidence(span):
    # "and"/"the" occur in every document: a score resting on them is not evidence-backed
    trivial = [Match(dimension="skills", cv_span=span, jd_span=span)]
    cv, jd = CV_TEXT + " and the Java", JD_TEXT + " and the"
    problems = validate_evidence(make(match=trivial, scores=(100, 0, 0)), cv, jd)
    assert {p["why"] for p in problems} == {"too short to be evidence"}


def test_a_zero_score_needs_no_evidence_but_a_positive_one_does():
    only_skills = [make().matched[0]]
    assert validate_evidence(make(match=only_skills, scores=(80, 0, 0)), CV_TEXT, JD_TEXT) == []
    problems = validate_evidence(make(match=only_skills, scores=(80, 5, 0)), CV_TEXT, JD_TEXT)
    assert problems == [{"dimension": "experience", "why": "scored above 0 with no evidence match"}]


def test_problems_never_echo_document_text():
    bad = [Match(dimension="skills", cv_span="SECRET-SPAN-XYZ", jd_span="Java and Kafka")]
    problems = validate_evidence(make(match=bad, scores=(80, 0, 0)), CV_TEXT, JD_TEXT)
    assert "SECRET-SPAN-XYZ" not in str(problems)


@pytest.mark.parametrize(
    "scores, overall, bucket",
    [
        ((100, 100, 100), 100, "strong_fit"),
        ((70, 70, 70), 70, "strong_fit"),
        ((69, 69, 69), 69, "stretch"),
        ((40, 40, 40), 40, "stretch"),
        ((39, 39, 39), 39, "poor_fit"),
        ((0, 0, 0), 0, "poor_fit"),
        ((100, 0, 0), 50, "stretch"),  # skills carry half the weight
    ],
)
def test_overall_and_bucket_thresholds(scores, overall, bucket):
    r = build_result("cv:a", "jd:b", make(scores=scores))
    assert (r.overall, r.bucket) == (overall, bucket)


def test_a_database_from_an_older_version_is_upgraded(tmp_path):
    import sqlite3

    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)  # the documents table as it was before the flags column existed
    old.execute(
        "CREATE TABLE documents (user_id TEXT NOT NULL, doc_id TEXT NOT NULL, kind TEXT NOT NULL, "
        "text TEXT NOT NULL, sha256 TEXT NOT NULL, PRIMARY KEY (user_id, doc_id))"
    )
    old.execute("INSERT INTO documents VALUES ('u', 'cv:a', 'cv', 'old text', 'x')")
    old.commit()
    old.close()

    store = WorkStore(path)
    assert store.get_document("u", "cv:a") == "old text" and store.get_flags("u", "cv:a") == []
    store.put_document("u", "jd:b", "jd", "new text", ["ignore_instructions"])
    assert store.get_flags("u", "jd:b") == ["ignore_instructions"]


# ---- a dimension the posting says nothing about (education = null) ----------------------------


def test_null_education_shares_the_weights_across_the_other_dimensions():
    a = make(scores=(80, 60, 0)).model_copy(
        update={"scores": ScoreSet(skills=80, experience=60, education=None)}
    )
    r = build_result("cv:a", "jd:b", a)
    # skills .5 and experience .3 renormalised to .625 and .375, not padded with a fake 70
    assert r.overall == round(80 * 0.625 + 60 * 0.375) == 72
    assert r.scores.education is None


def test_null_education_needs_no_evidence_but_a_positive_one_still_does():
    only = [make().matched[0], make().matched[1]]  # skills and experience, no education match
    null_edu = FitAssessment(
        scores=ScoreSet(skills=80, experience=80, education=None), matched=only
    )
    assert validate_evidence(null_edu, CV_TEXT, JD_TEXT) == []
    scored_edu = FitAssessment(
        scores=ScoreSet(skills=80, experience=80, education=50), matched=only
    )
    assert validate_evidence(scored_edu, CV_TEXT, JD_TEXT)[0]["dimension"] == "education"


def test_the_report_says_education_was_not_stated_instead_of_showing_a_score():
    from src.backend.services.report import render_report

    a = FitAssessment(
        scores=ScoreSet(skills=80, experience=80, education=None), matched=[make().matched[0]]
    )
    md = render_report("cv:a.txt", [build_result("cv:a.txt", "jd:b.txt", a)])
    assert "| n/a |" in md and "education: not stated in the posting (not scored)" in md


# ---- gap requirements are short names, not description sentences ------------------------------


def test_gap_requirement_is_normalised():
    assert Gap(requirement="- ROS", reason="not in the CV").requirement == "ROS"
    assert Gap(requirement="• Kubernetes.", reason="not in the CV").requirement == "Kubernetes"


@pytest.mark.parametrize(
    "sentence",
    [
        "Extract structure from clinical notes with modern language models.",
        "The perception team trains vision models in production every single day",
        "-   ",
    ],
)
def test_a_sentence_from_the_description_is_not_a_gap(sentence):
    with pytest.raises(ValueError, match="short requirement name"):
        Gap(requirement=sentence, reason="not in the CV")


def test_the_model_is_told_which_field_to_fix_when_a_gap_is_a_sentence():
    from src.backend.harness.core import ToolCall

    bad = assessment(
        gaps=[
            {
                "requirement": "Build the platform that trains and serves our fraud models.",
                "reason": "x y z",
            }
        ]
    )
    d = build_eval_harness().check(
        ToolCall("save_fit_result", {"assessment": bad}, "analyst_scoring", EVAL_USER, EVAL_KEY)
    )
    assert d.denial.code == "invalid_arguments"
    assert "assessment.gaps.0.requirement" in d.denial.message
    assert "Build the platform" not in d.denial.message  # the value is never echoed


def test_a_vague_posting_is_scored_on_experience_alone():
    a = FitAssessment(
        scores=ScoreSet(skills=None, experience=55, education=None), matched=[make().matched[1]]
    )
    r = build_result("cv:a", "jd:b", a)
    assert r.overall == 55 and r.bucket == "stretch"  # not dragged to zero by a missing skills list
    assert validate_evidence(a, CV_TEXT, JD_TEXT) == []  # experience has its evidence
    from src.backend.services.report import render_report

    md = render_report("cv:a.txt", [build_result("cv:a.txt", "jd:b.txt", a)])
    assert "skills: not stated in the posting (not scored)" in md


def test_experience_cannot_be_null():
    with pytest.raises(ValueError):
        ScoreSet(skills=None, experience=None, education=None)
