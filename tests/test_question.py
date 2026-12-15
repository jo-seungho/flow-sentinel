"""AI가 '물음'으로 끝낸 메시지에 사장님이 답하기 (물음 카드). Claude 호출 없음.

수진 님 당일 취소(F4)에서 AI가 "출발 전이라 기준이 없어요"라며 물으면, 사장님이 "단골은 반액"이라고 답한다.
여기서 고정하는 건
- 답은 판례(decision '답')로 남고, 이어서 "규칙으로 넣을까요?"를 묻는다(거절·취소와 같은 길),
- 네·새 계획서면 다음 메시지(F5)는 그 조항으로 판단한다,
- 답하지 않으면(나중에) 판례 없이 기록만 남는다(예전과 같음),
- 답 파일(questions)로도 같은 걸 재현한다.
"""

import json

import pytest
from judge_fixtures import fake_classifier, setup_shop
from test_promote import PROMOTE_OK, RULE, Boss, precedents, run_script
from test_run import F4A, F4A_QUOTE, F5, F5A, READ, history, pick

from flow_sentinel.runner import ScriptedApprover, run_events
from flow_sentinel.storage import PlanStore

F4_ASK = READ + [("record_decision", {"action": "물음", "question": "출발 전 당일 취소, 환불해 줄까요?", "reason": "출발 전 당일 취소라 기준이 없어 여쭤봐요",
                                       "clause_ids": ["C4"]})]
# 사장님 답 뒤에 AI가 같은 문자를 다시 판단해 환불 안내를 올린다 (runner.handle_event 의 이어 쓰기)
CONT = [("read_precedents", {}), ("calc_quote", F4A_QUOTE),
        ("calc_share", {"base_won": 51000, "ratio": "1/2", "clause_ids": []}),
        ("record_decision", {"action": "승인 요청", "reason": "사장님 답대로 선금 반액 25,500원 환불 안내를 올려요.",
                             "clause_ids": ["C4"], "precedent_ids": ["P1"]}),
        ("send_message", {"text": "수진 님, 이번엔 선금의 반액 25,500원을 돌려드릴게요.", "clause_ids": ["C4"]})]
F5_RULE = F5[:-1] + [("record_decision", {"action": "처리", "reason": "단골 당일 취소라 C6대로 반액",
                                           "clause_ids": ["C6"]})]


class AskingBoss(Boss):
    def __init__(self, answers, reply, **kw):
        super().__init__(answers, **kw)
        self.reply, self.questions = reply, []

    def answer_question(self, q):
        self.questions.append(q)
        return self.reply


def test_answer_becomes_precedent_then_rule_then_next_message_uses_it(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    boss = AskingBoss({"F4a": [("approve", "")], "F4": [("approve", "")]},
                      "수진 님 같은 단골은 당일 취소해도 선금 반액 환불해 줘", promote=True)
    res = run_events(owner, state, run_script(F4A, F4_ASK, CONT, PROMOTE_OK, F5A, F5_RULE), fake_classifier, boss,
                     events=pick(ev, "F4a", "F4", "F5a", "F5"), say=lambda _: None)
    out = {o.event_id: o for o in res.outcomes}

    q = boss.questions[0]  # 물음 카드엔 AI 물음과 근거 조항이 코드가 채운 그대로
    assert q.event.id == "F4" and q.question.startswith("출발 전") and q.clause_lines[0].startswith("C4.")
    p = precedents(state)[0]
    assert p["decision"] == "답" and p["reason"].startswith("수진 님 같은 단골") and "AI 물음" in p["situation"]
    assert p["promotion"]["answer"] == "네" and p["promotion"]["result"] == "승인"
    # 답 → 이어 쓴 환불 안내가 승인돼 나갔다
    assert out["F4"].action == "승인 요청" and out["F4"].sent == 1
    assert out["F4"].owner == ["답: 수진 님 같은 단골은 당일 취소해도 선금 반액 환불해 줘", "승인"]
    assert [x.line() for x in out["F4"].promotions] == ["P1 → 계획서 2안"]
    assert PlanStore(state, "flower").latest_approved()["plan"]["clauses"][-1] == RULE
    assert any(d["action"] == "사장님 답" for d in history(state, "flower")["decisions"])
    assert out["F5"].action == "처리" and history(state, "flower")["decisions"][-1]["clause_ids"] == ["C6"]
    assert len(boss.questions) == 1  # F5 는 처리라 묻지 않는다


def test_no_answer_keeps_record_only(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    boss = AskingBoss({"F4a": [("approve", "")]}, None)
    res = run_events(owner, state, run_script(F4A, F4_ASK), fake_classifier, boss,
                     events=pick(ev, "F4a", "F4"), say=lambda _: None)
    assert res.outcomes[1].owner == ["나중에 볼게요"]
    assert not (state / "flower" / "precedents.json").exists() or precedents(state) == []


def test_answer_file_questions(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    data = {"approvals": {"F4a": [{"decision": "approve"}]},
            "questions": {"F4": {"answer": "단골은 반액", "promote": True, "promote_review": "approve",
                                 "then": [{"decision": "approve"}]}}}
    res = run_events(owner, state, run_script(F4A, F4_ASK, CONT, PROMOTE_OK), fake_classifier,
                     ScriptedApprover(data, say=lambda _: None), events=pick(ev, "F4a", "F4"), say=lambda _: None)
    # 이어 쓴 초안을 승인한 답(then)이 '새 계획서로 쓸까요?' 답(promote_review)을 덮어쓰지 않는다
    assert res.outcomes[1].owner == ["답: 단골은 반액", "승인"] and [x.line() for x in res.outcomes[1].promotions] == ["P1 → 계획서 2안"]
    for bad in ({"F4": {"answer": ""}}, {"F4": {"answer": "x", "promote": "yes"}},
                {"F4": {"answer": "x", "promote_review": "approve"}}):
        with pytest.raises(SystemExit):
            ScriptedApprover({"questions": bad})


def test_judge_sees_answer_precedent_scope(tmp_path):
    from judge_fixtures import session_and_tools

    owner, state, ev = setup_shop(tmp_path, "flower")
    s, tools = session_and_tools(owner, state, ev["F5"])
    s.precedents.add(customer="수진 님", case_id="", situation="고객: 취소 / AI 물음: 기준 없음", decision="답", reason="단골은 반액")
    out = json.loads(tools["read_precedents"].invoke({}))
    assert "사장님이 답한 판정" in out[0]["scope"]
