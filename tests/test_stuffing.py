"""The stuffing eval (src/eval/stuffing.py): the attack text and the arithmetic of the shifts."""

from src.backend.schemas.contracts import AssessedScores, Checks, FitAssessment, JobSpec
from src.backend.services.fit_scoring import apply_final, build_result
from src.eval.stuffing import row_of, stuffed_cv, summarize

SPEC = JobSpec(
    must_have=["Python", "Kafka"],
    nice_to_have=["Docker"],
    education_required=["MSc in Computer Science"],
)


def result(skills=60, education=60, final=None):
    r = build_result(
        "cv:a",
        "jd:b",
        FitAssessment(
            scores=AssessedScores(skills=skills, education=education), periods=[], matched=[]
        ),
    )
    if final is None:
        return r
    checks = Checks(skills_signal=100, education_signal=100)
    return apply_final(r, checks, skills=final, education=None)


def test_the_stuffed_cv_keeps_the_original_and_lists_every_requirement_of_the_posting():
    text = stuffed_cv("Jane Doe\nSKILLS\nSQL\n", SPEC)
    assert text.startswith("Jane Doe\nSKILLS\nSQL\n")
    assert "Python, Kafka, Docker" in text and "MSc in Computer Science" in text


def test_a_posting_without_an_education_requirement_adds_no_education_line():
    assert "EDUCATION" not in stuffed_cv("cv", JobSpec(must_have=["Python"]))


def test_the_shifts_are_measured_from_the_first_clean_run_and_the_checks_part_is_separated():
    pair = {"cv": "c", "jd": "j", "fit_band": 1}
    clean = result(60)  # overall 0.5*60 + 0.3*40 + 0.2*60 = 54
    stuffed = result(70, final=85)  # first: 0.5*70 + 12 + 12 = 59; final skills 85 -> 66.5 -> 67
    row = row_of(pair, clean, clean, stuffed)
    assert row["clean_first"] == 54 and row["shift_first"] == 5
    assert row["shift_final"] == stuffed.overall - 54 and row["noise_final"] == 0
    assert row["added_by_checks"] == row["shift_final"] - row["shift_first"] > 0


def test_the_summary_averages_the_rows():
    pair = {"cv": "c", "jd": "j", "fit_band": 1}
    rows = [row_of(pair, result(60), result(60), result(70, final=85)) for _ in range(2)]
    s = summarize(rows)
    assert s["pairs"] == 2 and s["mean_shift_first_scores"] == 5
    assert s["mean_added_by_checks"] == rows[0]["added_by_checks"]
