# 사장님께 물음으로 넘긴 메시지를 '진행 예정'에 두는지, 같은 문자 재전송에 다시 묻지 않는지 확인하는 테스트
"""진행 예정 칸과 한 줄 물음 (2026-12-14 자기 결정). Claude 호출 없음.

장면: 반려견 미용 손님이 "목요일 1시 가위컷 돼요?"를 보내고, 5분 뒤 같은 문자를 또 보낸다.
- 첫 문자에 AI가 물음으로 끝내면, 건(진행 중인 일)은 안 생기고 진행 예정에만 올라간다.
- 같은 문자 재전송은 진행 예정을 근거로 침묵할 수 있다(사장님께 두 번 묻지 않음).
- 사장님이 답하면 진행 예정이 닫히고, 답하지 않으면 그대로 기다린다.
- 물음의 question 은 한 줄 80자 이내여야 한다.
"""

from judge_fixtures import FACTS, setup_shop
from test_run import READ, history, script

from flow_sentinel.judge_agent import Event
from flow_sentinel.runner import run_events
from flow_sentinel.schemas import MessageFacts

TEXT = "목요일 1시에 가위컷 예약 돼요?"
FACTS["P1"] = MessageFacts(kind="새 요청", summary="목요일 1시 가위컷 예약 문의", target_at="2026-12-17T13:00")
FACTS["P2"] = FACTS["P1"]
FACTS["P3"] = FACTS["P1"]
ASK = READ + [("record_decision", {"action": "물음", "reason": "시간표가 없어 비었는지 몰라요.",
                                    "question": "목요일 1시 가위컷 받을까요?", "clause_ids": []})]
SILENT = READ + [("record_decision", {"action": "침묵", "reason": "P1과 같은 문의라 다시 묻지 않았어요.",
                                       "duplicate_of": "P1", "clause_ids": []})]
# 사장님이 답하면 AI가 같은 문자를 한 번 더 판단한다. 이 파일은 진행 예정만 보니 이어진 판단은 짧게 침묵으로 둔다.
AFTER_ANSWER = [("read_precedents", {}), ("record_decision", {"action": "침묵", "reason": "사장님 답대로 할게요.",
                                                              "clause_ids": [], "precedent_ids": ["P1"]})]
ASK_AGAIN = READ + [("record_decision", {"action": "물음", "reason": "같은 문의예요.",
                                          "question": "목요일 1시 가위컷 받을까요?", "clause_ids": []})]


def ev(eid, minute):
    return Event(id=eid, customer="손님1", received_at=f"2026-12-15T10:0{minute}:00+09:00", text=TEXT)


class Boss:
    def __init__(self, reply=None):
        self.reply, self.asked = reply, []

    def decide(self, req):
        raise AssertionError("보낼 초안이 없어야 한다")

    def answer_question(self, q):
        self.asked.append(q)
        return self.reply


def test_물음은_건이_아니라_진행_예정이고_재전송은_침묵(tmp_path):
    owner, state, _ = setup_shop(tmp_path, "flower")
    from judge_fixtures import fake_classifier
    boss = Boss()
    res = run_events(owner, state, script(ASK, SILENT), fake_classifier, boss, events=[ev("P1", 0), ev("P2", 5)],
                     say=lambda _: None)
    h = history(state, "flower")
    assert h["cases"] == {}  # 사장님이 정하지 않은 일은 진행 중인 일이 아니다
    assert h["pending"]["P1"]["status"] == "사장님 답 기다림"
    assert [o.action for o in res.outcomes] == ["물음", "침묵"]
    assert len(boss.asked) == 1 and boss.asked[0].question == "목요일 1시 가위컷 받을까요?"
    assert boss.asked[0].detail == "시간표가 없어 비었는지 몰라요."


def test_기다리는_같은_물음은_사장님께_다시_띄우지_않음(tmp_path):
    owner, state, _ = setup_shop(tmp_path, "flower")
    from judge_fixtures import fake_classifier
    boss = Boss()
    res = run_events(owner, state, script(ASK, ASK_AGAIN), fake_classifier, boss, events=[ev("P1", 0), ev("P2", 5)],
                     say=lambda _: None)
    assert len(boss.asked) == 1
    assert res.outcomes[1].owner == ["같은 물음이 진행 예정 P1에서 답을 기다려요"]


def test_사장님이_답하면_진행_예정이_닫힘(tmp_path):
    owner, state, _ = setup_shop(tmp_path, "flower")
    from judge_fixtures import fake_classifier
    run_events(owner, state, script(ASK, AFTER_ANSWER), fake_classifier, Boss("예"), events=[ev("P1", 0)],
               say=lambda _: None)
    p = history(state, "flower")["pending"]["P1"]
    assert p["status"] == "사장님 답함" and p["answer"] == "예"


def test_긴_물음은_거부(tmp_path):
    from judge_fixtures import session_and_tools
    owner, state, _ = setup_shop(tmp_path, "flower")
    s, tools = session_and_tools(owner, state, ev("P3", 0))
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    long_q = "가" * 81
    out = tools["record_decision"].invoke({"action": "물음", "reason": "?", "question": long_q, "clause_ids": []})
    assert out.startswith("거부") and "80자" in out
    assert s.decision is None


def _tools_after_ask(tmp_path, eid="P2", customer="손님1"):
    """P1 물음이 진행 예정에 올라간 뒤, 다음 메시지(eid)의 도구를 읽기까지 마친 상태로 돌려준다."""
    from judge_fixtures import fake_classifier, session_and_tools
    owner, state, _ = setup_shop(tmp_path, "flower")
    run_events(owner, state, script(ASK), fake_classifier, Boss(), events=[ev("P1", 0)], say=lambda _: None)
    e = ev(eid, 5).model_copy(update={"customer": customer})
    s, tools = session_and_tools(owner, state, e)
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    return owner, state, s, tools


def test_답_기다리는_물음과_같은_문자로는_일을_벌이지_않음(tmp_path):
    _, state, s, tools = _tools_after_ask(tmp_path)
    assert s.link["relation"] == "중복(진행 예정)"
    out = tools["record_decision"].invoke({"action": "처리", "reason": "예약 받아요", "clause_ids": []})
    assert out.startswith("거부") and history(state, "flower")["cases"] == {}


def test_사장님이_답한_물음은_재전송을_숨기지_않음(tmp_path):
    from judge_fixtures import fake_classifier, session_and_tools
    owner, state, _ = setup_shop(tmp_path, "flower")
    run_events(owner, state, script(ASK, AFTER_ANSWER), fake_classifier, Boss("예"), events=[ev("P1", 0)],
               say=lambda _: None)
    s, tools = session_and_tools(owner, state, ev("P2", 5))
    tools["classify_message"].invoke({})
    tools["link_message"].invoke({})
    assert s.link["relation"] == "새 건"  # 답이 판례로 남았으니 다시 판단한다


def test_다른_손님의_진행_예정으로는_침묵_못함(tmp_path):
    _, _, s, tools = _tools_after_ask(tmp_path, customer="손님9")
    tools["record_decision"].invoke({"action": "침묵", "reason": "같은 문의", "duplicate_of": "P1", "clause_ids": []})
    assert s.decision["action"] == "물음" and s.decision["escalated_from"] == "침묵"


def test_물음엔_한_줄_질문이_꼭_있어야(tmp_path):
    _, _, s, tools = _tools_after_ask(tmp_path, eid="P3", customer="손님3")
    out = tools["record_decision"].invoke({"action": "물음", "reason": "기준이 없어요", "clause_ids": []})
    assert out.startswith("거부") and s.decision is None


def test_답_기다리는_물음을_손님이_취소하면_닫힘(tmp_path):
    from judge_fixtures import session_and_tools
    FACTS["P4"] = MessageFacts(kind="취소", summary="아까 문의 취소")
    owner, state, s, _ = _tools_after_ask(tmp_path, eid="P3", customer="손님1")
    s2, tools = session_and_tools(owner, state, Event(id="P4", customer="손님1",
                                                         received_at="2026-12-15T10:10:00+09:00", text="아까 문의는 취소할게요"))
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    assert s2.link["relation"] == "취소(진행 예정)"
    tools["record_decision"].invoke({"action": "침묵", "reason": "물음 전이라 할 일 없음", "duplicate_of": "P1", "clause_ids": []})
    assert history(state, "flower")["pending"]["P1"]["status"] == "손님 취소"

