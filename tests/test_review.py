"""--answers 파일과 대화형 입력 (LLM 없음)."""

import json

import pytest

from flow_sentinel.review import InteractiveReviewer, ScriptedReviewer, render_plan

from conftest import CASES, PLAN_V1


def test_scripted_answers_in_order():
    r = ScriptedReviewer({"cases": ["a", "b", "c"], "reviews": [{"decision": "reject", "message": "m"}]},
                         fallback=None, say=lambda s: None)
    assert r.answer_cases(PLAN_V1, CASES) == ["a", "b", "c"]
    assert r.review_plan(PLAN_V1) == ("reject", "m")


def test_scripted_runs_out_without_terminal():
    r = ScriptedReviewer({"cases": ["a"]}, fallback=None, say=lambda s: None)
    with pytest.raises(SystemExit):
        r.answer_cases(PLAN_V1, CASES)


def test_scripted_falls_back_to_interactive():
    typed = iter(["n", "선금은 내가 볼게"])
    fb = InteractiveReviewer(ask=lambda _: next(typed), say=lambda s: None)
    r = ScriptedReviewer({}, fallback=fb, say=lambda s: None)
    assert r.review_plan(PLAN_V1) == ("reject", "선금은 내가 볼게")


def test_example_answer_files_are_valid(tmp_path):
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    for f in (root / "data" / "owners").glob("*/answers.plan.json"):
        data = json.loads(f.read_text(encoding="utf-8"))
        assert len(data["cases"]) == 3
        assert data["reviews"][-1]["decision"] == "approve"


def test_render_marks_owner_approval():
    out = render_plan({**PLAN_V1, "clauses": [{**PLAN_V1["clauses"][0], "owner_approval": True}]})
    assert "[사장님 승인]" in out
