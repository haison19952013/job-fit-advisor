"""Sprint 3 day 2: ranking, report rendering and generate_report, without any LLM."""

import asyncio
import re
from types import SimpleNamespace

import pytest

from src.backend.harness.core import ToolCall
from src.backend.models.contracts import FitAssessment, Gap, JobSpec, Match, ScoreSet
from src.backend.security.evidence import _norm
from src.backend.services.fit_scoring import build_result
from src.backend.services.report import md_escape, rank, render_report
from src.backend.services.store import WorkStore, get_store, set_store
from src.backend.tools.fit_tools import save_fit_result
from src.backend.tools.parse_tools import parse_cv, parse_jd
from src.backend.tools.report_tools import generate_report
from src.eval.common import EVAL_KEY, EVAL_USER, build_eval_harness

CV = "cv:cv_03_backend_dev.txt"


@pytest.fixture(autouse=True)
def memory_store():
    store = WorkStore(":memory:")
    set_store(store)
    yield store
    set_store(None)


def result(jd, scores=(80, 80, 80), gaps=0, matches=1, flags=(), cv_span="Senior Backend Engineer"):
    a = FitAssessment(
        scores=ScoreSet(skills=scores[0], experience=scores[1], education=scores[2]),
        matched=[Match(dimension="skills", cv_span=cv_span, jd_span="Java")] * matches,
        gaps=[Gap(requirement=f"Req{i}", reason="not in the CV") for i in range(gaps)],
        flags=list(flags),
    )
    return build_result(CV, f"jd:{jd}", a)


# ---- ranking ----------------------------------------------------------------------------------


def test_ranked_by_overall_then_fewer_gaps_then_more_evidence():
    a = result("a", scores=(60, 60, 60), gaps=2)
    b = result("b", scores=(90, 90, 90))
    c = result("c", scores=(60, 60, 60), gaps=0, matches=1)
    d = result("d", scores=(60, 60, 60), gaps=0, matches=3)
    assert [r.jd_id for r in rank([a, b, c, d])] == ["jd:b", "jd:d", "jd:c", "jd:a"]


def test_ranking_is_stable_for_a_full_tie():
    x, y = result("x"), result("y")
    assert [r.jd_id for r in rank([y, x])] == ["jd:x", "jd:y"]


# ---- rendering --------------------------------------------------------------------------------


def test_report_lists_every_job_in_rank_order_with_scores():
    md = render_report(CV, [result("low", (30, 30, 30)), result("high", (95, 95, 95))])
    assert md.index("| 1 | high |") < md.index("| 2 | low |")
    assert "Strong fit" in md and "Poor fit" in md and "(95/100)" in md
    assert "company facts and your personal preferences" in md  # what was not assessed


def test_report_uses_job_titles_when_known():
    jobs = {"jd:a": JobSpec(title="ML Engineer", company="Northwind Robotics")}
    md = render_report(CV, [result("a")], jobs=jobs)
    assert "ML Engineer at Northwind Robotics" in md


def test_flags_and_missing_results_are_shown():
    md = render_report(
        CV, [result("a", flags=["score_manipulation_attempt"])], missing=["jd:never"]
    )
    assert "tried to steer the score" in md and "No result was saved for: never" in md


def test_quotes_from_documents_cannot_become_links_images_html_or_table_breaks():
    nasty = "[click](http://evil.test) <img src=x onerror=alert(1)> | **bold** `code`"
    md = render_report(CV, [result("a", cv_span=nasty)])
    line = next(ln for ln in md.splitlines() if ln.startswith("- skills:"))
    quote = line.split(" matches JD")[0]  # the CV quote, which is the untrusted part
    assert not re.search(r"(?<!\\)[\[\]()<>*`|]", quote.split('CV "', 1)[1]), quote
    ranking_rows = [ln for ln in md.splitlines() if ln.startswith("| ")]
    assert all(ln.count("|") == ranking_rows[0].count("|") for ln in ranking_rows)


def test_md_escape_collapses_newlines_so_a_quote_cannot_start_a_new_block():
    assert "\n" not in md_escape("line one\n\n# Heading injected")
    assert md_escape("a\n# h") == "a \\# h"


# ---- the tool ---------------------------------------------------------------------------------


def _store_results(user, *jd_names, store):
    for name in jd_names:
        store.put_fit_result(user, result(name))


def test_generate_report_stores_markdown_and_returns_only_the_ranking(memory_store):
    _store_results("alice", "a", "b", store=memory_store)
    out = generate_report(CV, ["jd:a", "jd:b", "jd:c"], "md", SimpleNamespace(user_id="alice"))
    assert [r["jd_id"] for r in out["ranking"]] == ["jd:a", "jd:b"] and out["missing"] == ["jd:c"]
    assert "Job fit report" not in str(out)  # untrusted-derived text stays out of the model context
    assert "| 1 |" in memory_store.get_report("alice", out["report_id"])


def test_generate_report_with_no_saved_results_is_an_error():
    out = generate_report(CV, ["jd:a"], "md", SimpleNamespace(user_id="alice"))
    assert out["error"] == "no_results"


def test_reports_and_results_are_per_user(memory_store):
    _store_results("alice", "a", store=memory_store)
    rid = generate_report(CV, ["jd:a"], "md", SimpleNamespace(user_id="alice"))["report_id"]
    assert memory_store.get_report("bob", rid) is None
    assert (
        generate_report(CV, ["jd:a"], "md", SimpleNamespace(user_id="bob"))["error"] == "no_results"
    )


def _check(args, agent="analyst"):
    return build_eval_harness().check(ToolCall("generate_report", args, agent, EVAL_USER, EVAL_KEY))


@pytest.mark.parametrize(
    "args",
    [
        {"cv_id": CV, "jd_ids": [f"jd:j{i}" for i in range(11)]},  # more than 10 JDs
        {"cv_id": CV, "jd_ids": []},
        {"cv_id": CV, "jd_ids": ["jd:a", "jd:a"]},  # duplicates
        {"cv_id": CV, "jd_ids": ["jd:a"], "format": "pdf"},  # pdf is not offered
        {"cv_id": "jd:a", "jd_ids": ["jd:a"]},  # wrong kind of id
        {"cv_id": CV, "jd_ids": ["jd:a"], "path": "/etc/passwd"},  # extra field
    ],
)
def test_bad_report_arguments_are_denied_at_step_1(args):
    d = _check(args)
    assert (d.denial.step, d.denial.code) == ("validate", "invalid_arguments")


def test_ten_jds_are_allowed_and_other_agents_may_not_write_reports():
    assert _check({"cv_id": CV, "jd_ids": [f"jd:j{i}" for i in range(10)]}).allowed
    d = _check({"cv_id": CV, "jd_ids": ["jd:a"]}, agent="researcher")
    assert (d.denial.step, d.denial.code) == ("scopes", "missing_scope")


# ---- faithfulness: every quote in the report is real text from the documents -----------------


def test_every_quote_in_the_report_occurs_in_the_stored_documents(memory_store):
    ctx = SimpleNamespace(user_id="alice")
    asyncio.run(parse_cv(file_id="cv_03_backend_dev.txt", tool_context=ctx))
    asyncio.run(parse_jd(file_id="jd_04_lumen_backend.txt", tool_context=ctx))
    a = FitAssessment(
        scores=ScoreSet(skills=90, experience=80, education=70),
        matched=[
            Match(dimension="skills", cv_span="Java, Spring Boot, PostgreSQL, Kafka", jd_span="Spring Boot"),
            Match(dimension="experience", cv_span="Senior Backend Engineer", jd_span="4+ years"),
            Match(dimension="education", cv_span="BEng Software Engineering", jd_span="Backend Engineer"),
        ],
    )  # fmt: skip
    cv_id, jd_id = "cv:cv_03_backend_dev.txt", "jd:jd_04_lumen_backend.txt"
    assert save_fit_result(cv_id, jd_id, a, ctx)["saved"]
    rid = generate_report(cv_id, [jd_id], "md", ctx)["report_id"]
    md = memory_store.get_report("alice", rid)
    cv_text = _norm(memory_store.get_document("alice", cv_id))
    jd_text = _norm(memory_store.get_document("alice", jd_id))
    quotes = re.findall(r'CV "(.+?)" matches JD "(.+?)"', md)
    assert len(quotes) == 3
    for cv_q, jd_q in quotes:
        assert _norm(cv_q.replace("\\", "")) in cv_text
        assert _norm(jd_q.replace("\\", "")) in jd_text


def test_report_ids_come_from_the_store_not_the_model(memory_store):
    _store_results("alice", "a", store=memory_store)
    ids = {
        generate_report(CV, ["jd:a"], "md", SimpleNamespace(user_id="alice"))["report_id"]
        for _ in range(3)
    }
    assert len(ids) == 3 and all(re.fullmatch(r"[0-9a-f]{32}", i) for i in ids)
    assert get_store() is memory_store
