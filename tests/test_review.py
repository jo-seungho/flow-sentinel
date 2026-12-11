"""--answers 파일, 가짜 사장님 프롬프트, 대화형 입력 (LLM 없음)."""

import json
from pathlib import Path

import pytest

from flow_sentinel.fake_owner import NO_MEMO_ANSWER, build_prompt
from flow_sentinel.review import InteractiveReviewer, ScriptedReviewer, render_plan

from conftest import CASES, PLAN_V1

QUIET = lambda s: None  # noqa: E731


def test_scripted_passes_memo_and_questions_to_fake_owner():
    seen = {}

    def fake_owner(memo, draft, cases):
        seen.update(memo=memo, questions=[c["question"] for c in cases])
        return ["a", "b", "c"]

    r = ScriptedReviewer({"owner_memo": ["규칙1"], "reviews": [{"decision": "reject", "message": "m"}]},
                         answer_fn=fake_owner, fallback=None, say=QUIET)
    assert r.answer_cases(PLAN_V1, CASES) == ["a", "b", "c"]
    assert seen == {"memo": ["규칙1"], "questions": ["사례 1?", "사례 2?", "사례 3?"]}
    assert r.review_plan(PLAN_V1) == ("reject", "m")


def test_fake_owner_wrong_count_is_error():
    r = ScriptedReviewer({"owner_memo": ["x"]}, answer_fn=lambda m, d, c: ["하나"], fallback=None, say=QUIET)
    with pytest.raises(RuntimeError):
        r.answer_cases(PLAN_V1, CASES)


def test_no_memo_without_terminal_stops():
    r = ScriptedReviewer({}, answer_fn=lambda m, d, c: [], fallback=None, say=QUIET)
    with pytest.raises(SystemExit):
        r.answer_cases(PLAN_V1, CASES)


def test_scripted_falls_back_to_interactive():
    typed = iter(["n", "선금은 내가 볼게"])
    fb = InteractiveReviewer(ask=lambda _: next(typed), say=QUIET)
    r = ScriptedReviewer({}, answer_fn=None, fallback=fb, say=QUIET)
    assert r.review_plan(PLAN_V1) == ("reject", "선금은 내가 볼게")


def test_fake_owner_prompt_has_memo_questions_and_no_invention_rule():
    p = build_prompt(["3키로 밖은 퀵 착불"], PLAN_V1, CASES)
    assert "1. 3키로 밖은 퀵 착불" in p and "Q3. 사례 3?" in p and NO_MEMO_ANSWER in p


def test_example_answer_files_are_valid():
    root = Path(__file__).resolve().parents[1]
    files = list((root / "data" / "owners").glob("*/answers.plan.json"))
    assert len(files) == 2
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8"))
        assert data["owner_memo"]
        assert data["reviews"][0]["decision"] == "reject"
        assert data["reviews"][-1]["decision"] == "approve"


def test_render_marks_owner_approval():
    out = render_plan({**PLAN_V1, "clauses": [{**PLAN_V1["clauses"][0], "owner_approval": True}]})
    assert "[사장님 승인]" in out


def test_fake_owner_answer_without_memo_id_becomes_no_memo():
    from flow_sentinel.fake_owner import OwnerAnswer, OwnerAnswers, finalize

    r = OwnerAnswers(answers=[
        OwnerAnswer(memo_ids=[2], answer="절반 돌려줘"),
        OwnerAnswer(memo_ids=[], answer="지어낸 규칙"),
        OwnerAnswer(memo_ids=[9], answer="없는 번호"),
    ])
    assert finalize(r, memo_count=3) == ["절반 돌려줘 (메모 2)", NO_MEMO_ANSWER, NO_MEMO_ANSWER]
