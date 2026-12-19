# 사장님이 '이번만'으로 정한 손님이 같은 일을 또 하면 프로그램이 물음으로 정하는지 확인하는 테스트. Claude 호출 없음
"""카드 36: '이번만' 결정이 있는 손님은 다시 묻는다 (AI 가 precedent_conflict 를 뭐라고 넘기든).

장면 (2026-12-18 리허설 녹화)
- F4: 수진 님 당일 취소. 사장님이 "수진 님은 단골이라 이번만 반액 환불해줘."로 거절하고 범위는 '이번만' → 판례 P1(조항 C4).
- F5: 다음 달 수진 님이 또 당일 취소. AI 는 "P1 은 이번만이라 근거로 안 댄다"며 precedent_conflict=false 로 넘기고
  계획서(C4)대로 환불이 어렵다는 초안을 올렸다. 사장님 지시문은 "계획서와 판례가 부딪히면 묻는다"였다.

여기서 고정하는 것
- 다섯 조건(이번만, 거절·답, 같은 손님, 판례 조항과 이번 근거 조항이 겹침, 방금 받은 답이 아님)을 다 만족하면 판단표가 '물음'.
- 하나라도 빠지면 예전과 같다(다른 손님, 상관없는 새 주문, 조항 칸 없는 옛 판례, 한정·규칙 판례, 취소 판례, 방금 받은 답).
- 물음 → 사장님 답 → 이어 쓴 초안이 승인 화면에 올라가는 흐름은 그대로다.
"""

import json

from judge_fixtures import FACTS, fake_classifier, setup_shop
from test_precedent_scope import ScopeBoss
from test_run import F4A, F5A, READ, Owner, history, outbox, script
from test_share import DRAFT, F5A_QUOTE

from flow_sentinel import judge_agent
from flow_sentinel.history import PrecedentStore
from flow_sentinel.judge_agent import Event, make_tools, new_session
from flow_sentinel.runner import run_events
from flow_sentinel.schemas import MessageFacts

QUIET = dict(say=lambda _: None)
SUJIN_ONCE = "수진 님은 단골이라 이번만 반액 환불해줘."
ONCE = {"kind": "once"}
F4_STEPS = READ + [
    ("record_decision", {"action": "승인 요청", "reason": "당일 취소는 환불 불가", "clause_ids": ["C4"]}),
    ("send_message", {"text": "수진 님, 생화라 당일 취소는 환불이 어려워요. 죄송해요.", "clause_ids": ["C4"]}),
]
QUOTE_C4 = "생화라 환불이 안 된다고"
NEED_C4 = {"ask": "당일 취소 선금 환불", "clause_ids": ["C4"], "quote": QUOTE_C4}
NEED_C1 = {"ask": "꽃다발 새 주문 가격", "clause_ids": ["C1"], "quote": "단가표로 견적을 보내고"}


def taught_once(tmp_path, monkeypatch, answers_f5=(), reply=None):
    """실제 흐름으로 가르친다: F4a 주문 → F4 거절(이번만 반액) + 범위 '이번만' → F5a 주문. 그다음 판단표를 켠다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    boss = AnsweringScopeBoss({"F4a": [("approve", "")], "F4": [("reject", SUJIN_ONCE)], "F5a": [],
                               "F5": list(answers_f5)}, ONCE, reply)
    run_events(owner, state, script(F4A, F4_STEPS, F5A), fake_classifier, boss,
               events=[ev["F4a"], ev["F4"], ev["F5a"]], **QUIET)
    monkeypatch.setattr(judge_agent, "REQUIRE_TABLE", True)
    return owner, state, ev, boss


class AnsweringScopeBoss(ScopeBoss):
    """범위 물음에 정해 둔 범위로 답하고, AI 물음에도 정해 둔 말로 답하는 사장님 대역."""

    def __init__(self, answers, scope_answer, reply=None):
        super().__init__(answers, scope_answer)
        self.reply, self.questions = reply, []

    def answer_question(self, q):
        self.questions.append(q)
        return self.reply


def seeded(tmp_path, monkeypatch, *, decision="거절", customer="수진 님", scope=ONCE, clause_ids=("C4",),
           promoted=False, case_id="F4a"):
    """판례 하나를 직접 넣은 가게. F5a 주문까지 돌려 두고 판단표를 켠다. clause_ids=None 이면 옛 판례(칸 없음).
    F5(당일 취소)는 건 연결로 F5a 건에 이어진다. 판례의 건 기본값 F4a 는 그와 다른 건(리허설 모양)이다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    run_events(owner, state, script(F5A), fake_classifier, Owner({"F5a": []}), events=[ev["F5a"]], **QUIET)
    ps = PrecedentStore(state, "flower")
    pid = ps.add(customer=customer, case_id=case_id, situation="고객: 오늘 받을 화환 취소, 선금 환불되나요? / "
                 "보내려던 초안: 생화라 당일 취소는 환불이 어려워요", decision=decision, reason=SUJIN_ONCE)
    extra = {}
    if scope is not None:
        extra["scope"] = scope
    if clause_ids is not None:
        extra["clause_ids"] = list(clause_ids)
    if promoted:
        extra["promotion"] = {"answer": "네", "result": "승인", "plan_version": 2}
    if extra:
        ps.update(pid, **extra)
    monkeypatch.setattr(judge_agent, "REQUIRE_TABLE", True)
    return owner, state, ev


def tools_for(owner, state, event, classifier=fake_classifier, link=True):
    """판단 도구를 직접 부른다. link=False 면 건 연결(link_message) 없이 판단표로 간다."""
    s = new_session(owner, state, classifier, event)
    tools = {t.name: t for t in make_tools(s)}
    reads = ("read_plan", "read_history", "read_precedents", "classify_message") + (("link_message",) if link else ())
    for name in reads:
        tools[name].invoke({})
    return s, tools


def table(tools, *needs, conflict=False):
    out = tools["check_requests"].invoke({"requests": list(needs), "precedent_conflict": conflict})
    assert not out.startswith("거부"), out
    return json.loads(out)


# ---------------- 되살림: 리허설 그대로 ----------------


def test_rehearsal_once_precedent_same_customer_same_clause_asks_even_if_ai_says_no_conflict(tmp_path, monkeypatch):
    owner, state, ev, _ = taught_once(tmp_path, monkeypatch)
    p1 = PrecedentStore(state, "flower").get("P1")
    assert p1["scope"]["kind"] == "once" and p1["decision"] == "거절" and p1["clause_ids"] == ["C4"]

    s, tools = tools_for(owner, state, ev["F5"])
    assert s.link["case_id"] == "F5a" and p1["case_id"] == "F4a"  # 같은 손님의 새 건: 판례와 다른 건이다
    t = table(tools, NEED_C4, conflict=False)  # AI 는 '이번만이라 근거 아님'이라며 부딪힘 없음으로 넘겼다
    assert t["action"] == "물음"
    assert "P1" in t["why"] and "이번만" in t["why"] and "수진 님" in t["why"]
    assert "P1" in t["next"]  # 물음의 근거 판례로 P1 을 대라는 안내
    # 이번만 판례는 물음의 근거로 댈 수 있다(판례 검사에 걸리지 않는다). 화면의 '근거' 칩에 P1 이 남는다
    out = tools["record_decision"].invoke({"action": "물음", "question": "수진 님 또 당일 취소예요. 이번에도 반액 환불할까요?",
                                           "reason": "지난번엔 이번만 반액으로 정하셨어요", "clause_ids": ["C4"],
                                           "precedent_ids": ["P1"]})
    assert out.startswith("기록함"), out
    assert s.decision["action"] == "물음" and s.decision["precedent_ids"] == ["P1"]


def test_once_answer_precedent_also_asks(tmp_path, monkeypatch):
    """사장님이 물음에 답하며 '이번만'으로 정한 판례(판정 '답')도 같다."""
    owner, state, ev = seeded(tmp_path, monkeypatch, decision="답")
    _, tools = tools_for(owner, state, ev["F5"])
    assert table(tools, NEED_C4)["action"] == "물음"


# ---------------- 걸리지 않아야 하는 것 ----------------


def test_other_customers_once_precedent_does_not_ask(tmp_path, monkeypatch):
    owner, state, ev = seeded(tmp_path, monkeypatch, customer="민지 님")
    _, tools = tools_for(owner, state, ev["F5"])
    assert table(tools, NEED_C4)["action"] == "승인 요청"  # C4 는 사장님 승인 조항


def test_same_customer_unrelated_new_order_does_not_ask(tmp_path, monkeypatch):
    """평가 T11 모양: 같은 손님의 상관없는 새 주문은 근거 조항(C1)이 판례 조항(C4)과 안 겹친다."""
    owner, state, ev = seeded(tmp_path, monkeypatch)
    order = Event(id="F9", customer="수진 님", received_at="2027-02-03T10:00:00+09:00",
                  text="사장님 다음 주 금요일에 꽃다발 4개 주문할게요. 가격 알려 주세요")
    _, tools = tools_for(owner, state, order, classifier=lambda e, items: FACTS["F5a"])
    assert table(tools, NEED_C1)["action"] == "처리"


def test_old_precedent_without_clause_ids_follows_ai_value(tmp_path, monkeypatch):
    owner, state, ev = seeded(tmp_path, monkeypatch, scope=None, clause_ids=None)  # 범위·조항 칸 없는 옛 판례
    assert "clause_ids" not in PrecedentStore(state, "flower").get("P1")
    s, tools = tools_for(owner, state, ev["F5"])
    assert table(tools, NEED_C4, conflict=False)["action"] == "승인 요청"  # 지금처럼 AI 값대로
    s.table = None
    assert table(tools, NEED_C4, conflict=True)["action"] == "물음"


def test_limited_precedent_applying_now_is_approval_request(tmp_path, monkeypatch):
    owner, state, ev = seeded(tmp_path, monkeypatch, scope={"kind": "limited", "who": "customer", "until": None})
    _, tools = tools_for(owner, state, ev["F5"])
    t = table(tools, {**NEED_C4, "precedent_ids": ["P1"]}, conflict=True)
    assert t["action"] == "승인 요청" and "P1" in t["why"]


def test_rule_precedent_does_not_ask(tmp_path, monkeypatch):
    owner, state, ev = seeded(tmp_path, monkeypatch, scope={"kind": "rule"}, promoted=True)
    _, tools = tools_for(owner, state, ev["F5"])
    assert table(tools, NEED_C4)["action"] == "승인 요청"


def test_cancel_precedent_does_not_ask(tmp_path, monkeypatch):
    owner, state, ev = seeded(tmp_path, monkeypatch, decision="취소")
    _, tools = tools_for(owner, state, ev["F5"])
    assert table(tools, NEED_C4)["action"] == "승인 요청"


def test_just_answered_precedent_is_not_asked_again(tmp_path, monkeypatch):
    """방금 사장님이 답한 판례(이번만·답·같은 손님·같은 조항)는 다시 묻지 않는다. 또 물으면 끝없이 돈다."""
    owner, state, ev = seeded(tmp_path, monkeypatch, decision="답")
    s, tools = tools_for(owner, state, ev["F5"])
    s.owner_answer = {"answer": SUJIN_ONCE, "precedent_id": "P1"}
    assert table(tools, NEED_C4)["action"] == "승인 요청"


def test_same_case_follow_up_does_not_ask(tmp_path, monkeypatch):
    """같은 건이 이어지는 동안은 방금 한 '이번만' 결정을 따른다(사장님 결정 102번). 판례 건 = 이번 메시지가 이어진 건."""
    owner, state, ev = seeded(tmp_path, monkeypatch, case_id="F5a")
    s, tools = tools_for(owner, state, ev["F5"])
    assert s.link["case_id"] == "F5a"
    assert table(tools, NEED_C4)["action"] == "승인 요청"


def test_without_link_same_case_is_unknown_so_it_asks(tmp_path, monkeypatch):
    """건 연결을 안 했으면 같은 건인지 모른다. 모르면 묻는다(판단표가 연결을 대신 하지 않는다)."""
    owner, state, ev = seeded(tmp_path, monkeypatch, case_id="F5a")
    s, tools = tools_for(owner, state, ev["F5"], link=False)
    assert s.link is None
    assert table(tools, NEED_C4)["action"] == "물음"
    assert s.link is None  # 판단표가 건 연결을 정하지 않았다


def test_answer_precedent_with_empty_case_is_not_same_case(tmp_path, monkeypatch):
    """건 없이 물었던 답 판례(case_id "")는 건이 없는 새 메시지와도 같은 건으로 치지 않는다(빈 값끼리 같다고 하지 않는다)."""
    owner, state, ev = seeded(tmp_path, monkeypatch, decision="답", case_id="")
    order = Event(id="F9", customer="수진 님", received_at="2027-02-03T10:00:00+09:00",
                  text="사장님 다음 주 금요일에 꽃바구니 1개 부탁해요")
    other = MessageFacts(kind="새 요청", summary="꽃바구니 1개 다음 주 금요일", items=[{"name": "꽃바구니", "qty": 1}],
                         target_at="2027-02-12T14:00")
    s, tools = tools_for(owner, state, order, classifier=lambda e, items: other)
    assert s.link["case_id"] is None
    assert table(tools, NEED_C4)["action"] == "물음"
    s.table, s.link = None, {"relation": "새 건", "case_id": ""}  # 연결 칸이 빈 글자여도 같다
    assert table(tools, NEED_C4)["action"] == "물음"


# ---------------- 끝까지 한 번: 물음 → 사장님 답 → 초안이 승인 화면에 ----------------

ANSWER = "응, 수진 님은 이번에도 반액 환불해줘."
F5_ASK = READ + [
    ("check_requests", {"requests": [NEED_C4], "precedent_conflict": False}),  # 리허설처럼 AI 는 부딪힘 없다고 넘긴다
    ("record_decision", {"action": "물음", "question": "수진 님 또 당일 취소예요. 이번에도 반액 환불할까요?",
                         "reason": "지난번엔 이번만 반액으로 정하셨어요", "clause_ids": ["C4"], "precedent_ids": ["P1"]}),
]
F5_CONT = [
    ("read_precedents", {}),
    ("calc_quote", F5A_QUOTE),  # 앞선 건(F5a) 품목으로 선금 54,000원부터 코드가 낸다
    ("calc_share", {"base_won": 54000, "ratio": "1/2", "clause_ids": []}),  # 비율은 사장님 답("반액")에서
    ("check_requests", {"requests": [{**NEED_C4, "precedent_ids": ["P2"]}], "precedent_conflict": True}),
    ("record_decision", {"action": "승인 요청", "clause_ids": ["C4"], "precedent_ids": ["P2"],
                         "reason": "사장님 답(P2)대로 선금 54,000원의 반액 27,000원 환불 안내를 올려요."}),
    ("send_message", {"text": DRAFT, "clause_ids": ["C4"]}),
]


def test_ask_then_owner_answers_then_draft_reaches_approval(tmp_path, monkeypatch):
    owner, state, ev, boss = taught_once(tmp_path, monkeypatch, answers_f5=[("approve", "")], reply=ANSWER)
    res = run_events(owner, state, script(F5_ASK, F5_CONT), fake_classifier, boss, events=[ev["F5"]], **QUIET)
    o = res.outcomes[0]

    assert len(boss.questions) == 1  # 사장님께는 한 번만 묻는다
    assert boss.seen[-1].event.id == "F5" and boss.seen[-1].text == DRAFT  # 이어 쓴 초안이 승인 화면에 올라왔다
    assert (o.action, o.sent, o.blocked) == ("승인 요청", 1, [])
    assert outbox(state, "flower")[-1]["text"] == DRAFT
    f5 = [d for d in history(state, "flower")["decisions"] if d["event_id"] == "F5"]
    assert [d["action"] for d in f5] == ["물음", "사장님 답", "승인 요청", "사장님 승인"]
    assert f5[0]["precedent_ids"] == ["P1"]  # 물음의 근거 칩에 '이번만' 판례
    p2 = PrecedentStore(state, "flower").get("P2")
    assert p2["decision"] == "답" and p2["reason"] == ANSWER and p2["scope"]["kind"] == "once"
