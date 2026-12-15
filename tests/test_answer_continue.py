# 사장님이 AI 물음에 답하면 같은 문자를 이어서 다시 판단해 답장 초안까지 가는지 확인하는 테스트
"""물음 → 사장님 답 → 이어진 판단 → 승인 → 보냄 (한 이벤트 안). Claude 호출 없음.

장면: 단골 수진 님이 근조화환을 주문하고(F4a) 당일 취소하며 선금 환불을 묻는다(F4). 계획서엔 '당일 취소는 환불 안 됨'만
있어 AI가 사장님께 묻는다. 사장님이 "단골은 선금 반액 환불해 줘"라고 답하면, 그 답이 판례로 남고 AI가 그 판례를 근거로
같은 문자를 다시 판단해 환불 안내 초안을 쓴다. 금액은 계산 도구로 내고, 초안은 승인 화면을 거쳐야 나간다.
"""

import json

import pytest
from judge_fixtures import fake_classifier, session_and_tools, setup_shop
from test_question import AskingBoss
from test_run import F4A, F4A_QUOTE, READ, history, outbox, pick, script

from flow_sentinel import runner
from flow_sentinel.runner import run_events

ANSWER = "단골은 당일 취소해도 선금 반액 환불해 줘"
QUOTE_C4 = "생화라 환불이 안 된다"
F4A_T = F4A[:-2] + [("check_requests", {"requests": [{"ask": "근조화환 2개 주문", "clause_ids": ["C1", "C2"],
                                                       "quote": "선금 30%를 먼저 받고"}]})] + F4A[-2:]
F4_ASK_T = READ + [
    ("check_requests", {"requests": [{"ask": "당일 취소한 선금 환불", "clause_ids": ["C4"], "quote": QUOTE_C4,
                                      "missing": "단골에게 예외로 환불해 줄지"}]}),
    ("record_decision", {"action": "물음", "question": "단골 당일 취소, 선금 환불해 줄까요?",
                         "reason": "계획서엔 당일 취소 환불이 안 된다고만 있어 여쭤봐요", "clause_ids": ["C4"]}),
]
DRAFT = "수진 님, 단골이셔서 이번엔 선금 51,000원의 반액인 25,500원을 돌려드릴게요."
CONT_SEND_T = [
    ("read_precedents", {}),
    ("calc_quote", F4A_QUOTE),
    ("calc_share", {"base_won": 51000, "ratio": "1/2", "clause_ids": []}),  # 비율은 사장님 답("반액")에서
    ("check_requests", {"requests": [{"ask": "당일 취소한 선금 환불", "clause_ids": ["C4"], "quote": QUOTE_C4,
                                      "precedent_ids": ["P1"]}], "precedent_conflict": True}),
    ("record_decision", {"action": "승인 요청", "clause_ids": ["C4"], "precedent_ids": ["P1"],
                         "reason": "사장님 답(P1)대로 선금 51,000원의 반 25,500원을 돌려드리는 안내를 올려요."}),
    ("send_message", {"text": DRAFT, "clause_ids": ["C4"]}),
]
F4_ASK = [x for x in F4_ASK_T if x[0] != "check_requests"]
CONT_SEND = [x for x in CONT_SEND_T if x[0] != "check_requests"]


def actions(state, eid):
    return [d["action"] for d in history(state, "flower")["decisions"] if d["event_id"] == eid]


def precedents(state):
    p = state / "flower" / "precedents.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def test_question_answer_continue_approve_send_in_one_event(tmp_path, monkeypatch):
    """한 이벤트 안에서 물음 → 사장님 답 → 이어진 판단(승인 요청) → 승인 → 보냄. 판단표(코드)도 켜고 돈다.
    LangSmith 에선 물음 전·후가 같은 run:<가게>:<이벤트> 이름과 thread_id 로 묶인다."""
    from flow_sentinel import judge_agent
    monkeypatch.setattr(judge_agent, "REQUIRE_TABLE", True)
    calls = []
    real = runner.build_judge_agent

    def spy(model, s):
        agent = real(model, s)

        class Spy:
            def invoke(self, payload, config, **kw):
                calls.append((s.event.id, config["run_name"], config["metadata"]["thread_id"],
                              config["configurable"]["thread_id"]))
                return agent.invoke(payload, config, **kw)

        return Spy()

    monkeypatch.setattr(runner, "build_judge_agent", spy)
    owner, state, ev = setup_shop(tmp_path, "flower")
    boss = AskingBoss({"F4a": [("approve", "")], "F4": [("approve", "")]}, ANSWER)
    said = []
    res = run_events(owner, state, script(F4A_T, F4_ASK_T, CONT_SEND_T), fake_classifier, boss,
                     events=pick(ev, "F4a", "F4"), say=said.append)
    o = res.outcomes[1]

    assert [m["text"] for m in outbox(state, "flower")] == [F4A[-1][1]["text"], DRAFT]
    assert (o.action, o.case_id, o.sent, o.blocked) == ("승인 요청", "F4a", 1, [])
    assert o.owner == [f"답: {ANSWER}", "승인"]
    assert len(boss.questions) == 1  # 사장님께는 한 번만 묻는다
    card = boss.seen[1]  # 이어 쓴 초안도 승인 화면을 거쳤다. 근거 판례로 사장님 답이 뜬다
    assert card.text == DRAFT and [p["id"] for p in card.precedents] == ["P1"] and card.version == 2
    # 판단 기록: 물음 → 답 → 이어진 판단 → 승인 순서
    assert actions(state, "F4") == ["물음", "사장님 답", "승인 요청", "사장님 승인"]
    assert history(state, "flower")["decisions"][-2]["decided_by"] == "판단표(코드)"
    p = precedents(state)
    assert [x["decision"] for x in p] == ["답"] and p[0]["reason"] == ANSWER
    pend = history(state, "flower")["pending"]["F4"]
    assert (pend["status"], pend["answer"], pend["precedent_id"]) == ("사장님 답함", ANSWER, "P1")
    assert "F4" in history(state, "flower")["processed"]
    log = "\n".join(said)
    assert "같은 문자를 다시 판단해요" in log and "calc_share" in log
    # LangSmith: F4 의 호출(물음 전, 이어서 판단, 승인 뒤 재개)이 전부 같은 이름·같은 thread
    f4 = [c for c in calls if c[0] == "F4"]
    assert len(f4) == 3 and len({c[1:] for c in f4}) == 1 and f4[0][1] == "run:flower:F4"
    assert f4[0][2] == f4[0][3] == o.thread_id


def test_continued_judgment_asks_again_stops_after_one_round(tmp_path):
    """다시 판단해도 물음이면 더 묻지 않고 진행 예정에 다시 둔다(끝없이 묻지 않게)."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    again = [("read_precedents", {}),
             ("record_decision", {"action": "물음", "question": "반액이면 선금 기준인가요, 주문금액 기준인가요?",
                                  "reason": "반액의 기준 금액이 정해지지 않았어요", "clause_ids": ["C4"],
                                  "precedent_ids": ["P1"]})]
    boss = AskingBoss({"F4a": [("approve", "")]}, ANSWER)
    res = run_events(owner, state, script(F4A, F4_ASK, again), fake_classifier, boss,
                     events=pick(ev, "F4a", "F4"), say=lambda _: None)
    o = res.outcomes[1]
    assert len(boss.questions) == 1 and o.action == "물음" and o.owner == [f"답: {ANSWER}"] and o.sent == 0
    assert actions(state, "F4") == ["물음", "사장님 답", "물음"]
    pend = history(state, "flower")["pending"]["F4"]
    assert pend["status"] == "사장님 답 기다림" and pend["question"].startswith("반액이면")
    assert pend["earlier"][0]["answer"] == ANSWER and pend["earlier"][0]["precedent_id"] == "P1"
    assert "F4" in history(state, "flower")["processed"]


def test_later_does_not_continue(tmp_path):
    """'나중에 볼게요'면 이어 쓰지 않는다. 대본에 이어 쓸 몫이 없어도 끝까지 돈다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    boss = AskingBoss({"F4a": [("approve", "")]}, None)
    res = run_events(owner, state, script(F4A, F4_ASK), fake_classifier, boss,
                     events=pick(ev, "F4a", "F4"), say=lambda _: None)
    assert res.outcomes[1].owner == ["나중에 볼게요"] and res.outcomes[1].action == "물음"
    assert actions(state, "F4") == ["물음"] and precedents(state) == []
    assert history(state, "flower")["pending"]["F4"]["status"] == "사장님 답 기다림"


def test_continued_draft_needs_approval_and_reject_leaves_precedent(tmp_path):
    """답 뒤에 이어 쓴 초안도 승인 없이는 안 나간다. 거절하면 안 나가고, 거절 사유가 판례로 남는다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    boss = AskingBoss({"F4a": [("approve", "")], "F4": [("reject", "금액은 내가 직접 말할게")]}, ANSWER)
    res = run_events(owner, state, script(F4A, F4_ASK, CONT_SEND), fake_classifier, boss,
                     events=pick(ev, "F4a", "F4"), say=lambda _: None)
    o = res.outcomes[1]
    assert boss.seen[1].text == DRAFT  # 승인 화면에는 떴다
    assert [m["text"] for m in outbox(state, "flower")] == [F4A[-1][1]["text"]] and o.sent == 0
    assert o.owner == [f"답: {ANSWER}", "거절: 금액은 내가 직접 말할게"]
    assert [(p["id"], p["decision"]) for p in precedents(state)] == [("P1", "답"), ("P2", "거절")]
    assert actions(state, "F4") == ["물음", "사장님 답", "승인 요청", "사장님 거절"]


def test_rerun_after_crash_does_not_ask_again_or_duplicate_precedent(tmp_path):
    """이어 쓴 초안의 승인 카드가 뜬 채 끊기면, 다시 돌릴 때 사장님께 같은 물음을 다시 묻지 않고
    판례도 새로 만들지 않는다. 앞 시도에서 받은 답으로 이어 가서 보낸다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    run_events(owner, state, script(F4A), fake_classifier, AskingBoss({"F4a": [("approve", "")]}, None),
               events=[ev["F4a"]], say=lambda _: None)

    class CrashOnDraft(AskingBoss):
        def decide(self, req):
            raise RuntimeError("서버 꺼짐")

    with pytest.raises(RuntimeError):
        run_events(owner, state, script(F4_ASK, CONT_SEND), fake_classifier, CrashOnDraft({}, ANSWER),
                   events=[ev["F4"]], say=lambda _: None)
    assert actions(state, "F4") == ["물음", "사장님 답", "승인 요청"] and len(precedents(state)) == 1
    assert "F4" not in history(state, "flower")["processed"]

    boss = AskingBoss({"F4": [("approve", "")]}, "다른 답")
    said = []
    res = run_events(owner, state, script(F4_ASK, CONT_SEND), fake_classifier, boss, events=[ev["F4"]],
                     say=said.append)
    o = res.outcomes[0]
    assert boss.questions == []  # 이미 답한 물음을 다시 묻지 않는다
    assert "끊기기 전에 받은 사장님 답(판례 P1)" in "\n".join(said)
    assert [p["id"] for p in precedents(state)] == ["P1"]  # 판례는 하나
    assert o.owner == [f"답: {ANSWER}", "승인"] and o.sent == 1
    assert [m["text"] for m in outbox(state, "flower")][-1] == DRAFT
    h = history(state, "flower")
    f4 = [d for d in h["decisions"] if d["event_id"] == "F4"]
    assert [d["action"] for d in f4] == ["물음", "사장님 답", "승인 요청", "사장님 승인"]
    assert f4[1]["precedent_ids"] == ["P1"] and f4[1]["earlier_answer"] is True
    assert [d["action"] for d in h["retried"] if d["event_id"] == "F4"] == ["물음", "사장님 답", "승인 요청"]


def test_owner_says_dont_reply_ai_records_silence(tmp_path):
    """사장님 답이 '답장하지 마'면 AI가 침묵을 고른다(코드가 낱말로 가르지 않는다). 그 답 판례가 침묵의 근거다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    reply = "답장하지 마, 내가 직접 전화할게"
    silent = [("read_precedents", {}),
              ("record_decision", {"action": "침묵", "reason": "사장님이 직접 연락하신대서 답장하지 않았어요.",
                                   "clause_ids": [], "precedent_ids": ["P1"]})]
    boss = AskingBoss({"F4a": [("approve", "")]}, reply)
    res = run_events(owner, state, script(F4A, F4_ASK, silent), fake_classifier, boss,
                     events=pick(ev, "F4a", "F4"), say=lambda _: None)
    o = res.outcomes[1]
    assert (o.action, o.sent, len(boss.seen)) == ("침묵", 0, 1)
    d = history(state, "flower")["decisions"][-1]
    assert d["action"] == "침묵" and d["precedent_ids"] == ["P1"] and "escalated_from" not in d


def test_silence_in_continuation_needs_owner_answer_cited(tmp_path):
    """이어서 판단할 때도 근거 없는 침묵은 코드가 물음으로 올린다. 사장님 답 판례를 대야 침묵이 된다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    s, tools = session_and_tools(owner, state, ev["F4"])
    pid = s.precedents.add(customer=s.event.customer, case_id="", situation="물음", decision="답", reason="답장하지 마")
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    s.start_continuation("답장하지 마", pid)
    tools["read_precedents"].invoke({})
    tools["record_decision"].invoke({"action": "침묵", "reason": "그냥", "clause_ids": []})
    assert s.decision["action"] == "물음" and s.decision["escalated_from"] == "침묵"
