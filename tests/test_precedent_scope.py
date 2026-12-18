# 판례의 '배운 것'과 적용 범위(이번만 / 한정 / 앞으로 계속) 테스트. Claude 호출 없음
"""카드 21: 판례를 만든 직후 "어디까지 적용할까요?"를 묻고, 그 범위로 다음 판단을 코드가 거른다.

진짜 deepagents 그래프를 대본 가짜 모델로 돌린다. 배운 것을 쓰는 작은 AI 는 가짜 함수로 바꿔 끼운다.
여기서 고정하는 건
- 날짜는 코드가 계산한다 (학원 A2 는 2026-12-15 화요일 → '이번 주까지'는 12-20 일요일, '이번 달까지'는 12-31),
- 한정 판례는 지금 해당하면(대상·기한 안) 근거로 댈 수 있고, 아니면 코드가 거부한다,
- 앞으로 계속이면 예전 '규칙으로' 흐름(새 계획서 안)을 그대로 탄다,
- 옛 답 파일·옛 사장님 대역·옛 판례가 그대로 돈다.
"""

import json

import pytest
from conftest import call, scripted
from judge_fixtures import FACTS, fake_classifier, setup_shop
from langchain_core.messages import AIMessage
from test_promote import PROMOTE_OK
from test_run import A2, F4, F4A, READ, Owner, pick, script

from flow_sentinel import judge_agent, scope
from flow_sentinel.history import PrecedentStore
from flow_sentinel.judge_agent import Event, make_tools, new_session
from flow_sentinel.runner import InteractiveApprover, ScriptedApprover, run_events
from flow_sentinel.scope import LessonDraft
from flow_sentinel.storage import PlanStore

QUIET = dict(say=lambda _: None)
HOLIDAY = "그 주는 휴강 예정이라 보강 안 잡아."
LESSON = "휴강인 주에 걸린 보강 요청은 잡지 않는다."


def writer(lesson=LESSON, until="this_week", who="everyone"):
    """배운 것 AI 대역: 받은 글을 적어 두고 정해 둔 답을 낸다."""
    seen = []

    def write(inputs):
        seen.append(inputs)
        return LessonDraft(lesson=lesson, until_guess=until, who_guess=who)

    write.seen = seen
    return write


def broken_writer(inputs):
    raise RuntimeError("AI 호출 실패")


class ScopeBoss(Owner):
    """'어디까지 적용할까요?'에 정해 둔 범위로 답하는 사장님 대역."""

    def __init__(self, answers, scope_answer, review="approve"):
        super().__init__(answers)
        self.scope_answer, self.review = scope_answer, review
        self.asked, self.views = [], []

    def ask_scope(self, q):
        self.asked.append(q)
        return dict(self.scope_answer)

    def review_promotion(self, view):
        self.views.append(view)
        return self.review


def precedents(state, shop):
    return json.loads((state / shop / "precedents.json").read_text(encoding="utf-8"))


def cancel_a2(tmp_path, scope_answer, lesson_writer=None):
    """학원 A2(김하늘 어머님 보강 요청)를 사장님이 '그 주 휴강'으로 취소하고 범위를 고른다."""
    owner, state, ev = setup_shop(tmp_path, "academy")
    boss = ScopeBoss({"A2": [("cancel", HOLIDAY)]}, scope_answer)
    run_events(owner, state, script(A2), fake_classifier, boss, events=[ev["A2"]],
               lesson_writer=lesson_writer or writer(), **QUIET)
    return owner, state, ev, boss


def event(eid, customer, when, text="원장님 내일 수업 못 가요. 보강 잡아주실 수 있을까요?"):
    return Event(id=eid, customer=customer, received_at=when, text=text)


def tools_for(owner, state, ev):
    """판단 도구를 직접 부른다 (분류는 A2 와 같은 보강 요청)."""
    s = new_session(owner, state, lambda e, items: FACTS["A2"], ev)
    tools = {t.name: t for t in make_tools(s)}
    for name in ("read_plan", "read_history", "classify_message", "link_message"):
        tools[name].invoke({})
    return s, tools, json.loads(tools["read_precedents"].invoke({}))


ASK_P1 = {"action": "물음", "question": "보강 잡을까요?", "reason": "판례 P1 이 걸려서 여쭤봐요", "clause_ids": ["C2"],
          "precedent_ids": ["P1"]}
NEED_P1 = {"ask": "보강 요청", "clause_ids": ["C2"], "quote": "24시간 전에 말한 것만 보강한다", "precedent_ids": ["P1"]}


# ---------------- 취소 → 범위 물음 → 한정(모든 손님, 이번 주까지) ----------------


def test_cancel_then_limited_this_week_writes_code_dates(tmp_path):
    w = writer()
    owner, state, ev, boss = cancel_a2(tmp_path, {"kind": "limited", "who": "everyone", "until": "this_week"}, w)

    q = boss.asked[0]
    assert q.lesson == LESSON and q.attempt == "박쌤께 확인하고 보강 시간 알려드릴게요."
    # 고를 것과 날짜는 코드가 그 메시지 받은 날(12-15 화)로 계산한다. 기본은 이번만, AI 짐작은 추천으로만
    assert q.options["default"] == "once" and q.options["received_date"] == "2026-12-15"
    assert {u["value"]: u["date"] for u in q.options["until"]}["this_week"] == "2026-12-20"
    assert {u["value"]: u["date"] for u in q.options["until"]}["this_month"] == "2026-12-31"
    assert q.suggested == {"kind": "limited", "who": "everyone", "until": "this_week", "until_date": "2026-12-20"}
    # 배운 것 AI 에게는 손님 문자, 하려던 일, 사장님 결정·말, 걸린 조항 글을 준다
    assert w.seen[0]["reason"] == HOLIDAY and w.seen[0]["decision"] == "취소" and "C2." in w.seen[0]["clauses"]

    p = precedents(state, "academy")[0]
    assert p["reason"] == HOLIDAY and p["decision"] == "취소"  # 원문은 그대로
    assert p["scope"] == {"kind": "limited", "who": "everyone", "until": "2026-12-20"}
    assert p["lesson"] == LESSON and p["lesson_by"] == "ai"
    assert p["clause_ids"] == ["C2", "C4"]  # 판단 기록과 초안의 근거 조항
    assert p["promotion"]["answer"] == "아니요" and PlanStore(state, "academy").latest_approved()["version"] == 1


def test_other_customer_in_week_can_cite_limited_precedent(tmp_path, monkeypatch):
    """다른 손님이 기한 안에 같은 요청 → 판단표·기록이 P1 을 근거로 통과하고, 계획서와 부딪혀도 다시 묻지 않는다."""
    owner, state, ev, _ = cancel_a2(tmp_path, {"kind": "limited", "who": "everyone", "until": "this_week"})
    monkeypatch.setattr(judge_agent, "REQUIRE_TABLE", True)  # 판단표까지 켠다
    a9 = event("A9", "박지우 어머님", "2026-12-17T10:00:00+09:00")
    steps = READ + [
        ("check_requests", {"requests": [NEED_P1], "precedent_conflict": True}),
        ("record_decision", {"action": "승인 요청", "reason": "P1대로 이번 주는 휴강이라 보강이 어렵다고 안내해요",
                             "clause_ids": ["C2"], "precedent_ids": ["P1"]}),
        ("send_message", {"text": "어머님, 이번 주는 휴강이라 보강이 어려워요. 죄송해요.", "clause_ids": ["C2"]}),
    ]
    boss = Owner({"A9": [("approve", "")]})
    res = run_events(owner, state, script(steps), lambda e, items: FACTS["A2"], boss, events=[a9], **QUIET)
    out = res.outcomes[0]
    assert out.action == "승인 요청" and out.sent == 1  # 승인 화면은 그대로 거쳤다
    assert [p["id"] for p in boss.seen[0].precedents] == ["P1"]

    s, tools, read = tools_for(owner, state, event("A10", "박지우 어머님", "2026-12-20T09:00:00+09:00"))
    assert read[0]["applies_now"] is True and "해당한다" in read[0]["scope"]
    assert read[0]["range"] == "한정: 모든 손님 · 2026-12-20 까지" and read[0]["lesson"] == LESSON


def test_expired_limited_precedent_is_refused(tmp_path):
    owner, state, ev, _ = cancel_a2(tmp_path, {"kind": "limited", "who": "everyone", "until": "this_week"})
    s, tools, read = tools_for(owner, state, event("A11", "박지우 어머님", "2026-12-21T10:00:00+09:00"))  # 다음 주 월요일
    assert read[0]["applies_now"] is False and "근거로 대지 않는다" in read[0]["scope"]
    table = tools["check_requests"].invoke({"requests": [NEED_P1]})
    assert table.startswith("거부") and "P1" in table and s.table is None
    out = tools["record_decision"].invoke(ASK_P1)
    assert out.startswith("거부") and "2026-12-20" in out and s.decision is None
    assert tools["record_decision"].invoke({**ASK_P1, "precedent_ids": []}).startswith("기록함")


def test_customer_only_precedent_is_refused_for_another_customer(tmp_path):
    owner, state, ev, _ = cancel_a2(tmp_path, {"kind": "limited", "who": "customer", "until": "this_month"})
    assert precedents(state, "academy")[0]["scope"] == {"kind": "limited", "who": "customer", "until": "2026-12-31"}
    s, tools, read = tools_for(owner, state, event("A12", "박지우 어머님", "2026-12-17T10:00:00+09:00"))
    assert read[0]["applies_now"] is False
    out = tools["record_decision"].invoke(ASK_P1)
    assert out.startswith("거부") and "김하늘 어머님에게만" in out
    # 같은 손님이면 다른 건이라도(취소 판례인데도) 한정 범위 안이라 댈 수 있다
    s, tools, read = tools_for(owner, state, event("A13", "김하늘 어머님", "2026-12-17T10:00:00+09:00", "다음 주 금요일도 못 가요"))
    assert read[0]["applies_now"] is True
    assert tools["record_decision"].invoke(ASK_P1).startswith("기록함")


# ---------------- 앞으로 계속 → 예전 규칙 흐름 ----------------


def run_script(*chunks):
    msgs, i = [], 0
    for chunk in chunks:
        for name, args in chunk:
            msgs.append(call(name, args, i))
            i += 1
        msgs.append(AIMessage(content="끝"))
    return scripted(*msgs)


def test_reject_then_rule_takes_promotion_flow_even_if_lesson_ai_fails(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    boss = ScopeBoss({"F4a": [("approve", "")], "F4": [("reject", "단골은 당일 취소해도 반액 환불해줘")]}, {"kind": "rule"})
    res = run_events(owner, state, run_script(F4A, F4, PROMOTE_OK), fake_classifier, boss, events=pick(ev, "F4a", "F4"),
                     lesson_writer=broken_writer, **QUIET)
    q = boss.asked[0]
    assert q.lesson is None and "쓰지 못했어요" in q.note  # 배운 것 AI 가 실패해도 범위 물음은 떴다
    p = precedents(state, "flower")[0]
    assert p["scope"]["kind"] == "rule" and "lesson" not in p
    assert p["promotion"]["answer"] == "네" and p["promotion"]["result"] == "승인"
    assert res.outcomes[-1].promotions[0].version == 2 and boss.views  # 새 계획서 안 → 사장님 고름


def test_lesson_with_new_number_is_dropped(tmp_path):
    inputs = {"customer": "수진 님", "message": "오늘 화환 취소할게요", "attempt": "환불 어려워요", "decision": "거절",
              "reason": "단골은 반액", "clauses": "C4. 당일 취소 → 환불 불가"}
    out = scope.suggest_lesson(writer("단골이 당일 취소하면 3일 안에 반액 돌려준다."), inputs)
    assert out["lesson"] is None and "3" in out["note"]
    assert scope.suggest_lesson(writer("단골이 당일 취소하면 반액 돌려준다."), inputs)["lesson"] == "단골이 당일 취소하면 반액 돌려준다."
    assert scope.suggest_lesson(None, inputs)["lesson"] is None  # 쓰는 AI 가 없어도 멈추지 않는다

    owner, state, ev, boss = cancel_a2(tmp_path, {"kind": "once"}, writer("3주 동안 보강 요청은 잡지 않는다."))
    assert boss.asked[0].lesson is None and "숫자" in boss.asked[0].note
    p = precedents(state, "academy")[0]
    assert "lesson" not in p and p["scope"] == {"kind": "once", "who": None, "until": None}


def test_fake_model_gets_no_lesson_writer():
    """대본 가짜 모델은 판단 대본을 먹지 않게 배운 것 AI 를 만들지 않는다 (진짜 Claude 는 만든다)."""
    assert scope.make_lesson_writer(scripted(AIMessage(content="끝"))) is None


# ---------------- 사장님이 고쳐 쓴 문장, 이상한 날짜 ----------------


def test_owner_edit_is_lesson_by_owner_and_bad_date_is_refused(tmp_path):
    owner, state, ev, _ = cancel_a2(tmp_path, {"kind": "limited", "who": "everyone", "until": "2026-12-24",
                                               "lesson": "  휴강 주 보강은   잡지 않는다. "})
    p = precedents(state, "academy")[0]
    assert p["lesson"] == "휴강 주 보강은 잡지 않는다." and p["lesson_by"] == "owner"
    assert p["scope"]["until"] == "2026-12-24"

    for bad in ("2026-12-14", "2026-13-01", "12/24", 20261224):
        with pytest.raises(scope.ScopeError):
            scope.normalize_scope({"kind": "limited", "who": "everyone", "until": bad}, "2026-12-15T11:00:00+09:00")
    with pytest.raises(scope.ScopeError):  # 한정인데 대상이 없음
        scope.normalize_scope({"kind": "limited", "until": None}, "2026-12-15T11:00:00+09:00")
    with pytest.raises(SystemExit):  # 받은 날보다 앞 날짜를 고른 창구는 알기 쉬운 오류로 멈춘다
        cancel_a2(tmp_path / "again", {"kind": "limited", "who": "everyone", "until": "2026-12-01"})


# ---------------- 터미널 (답 파일 없이) ----------------


def test_terminal_picks_by_number(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    typed = iter(["y",  # F4a 승인
                  "n", "단골은 이번 달만 반액 환불해줘",  # F4 거절 + 사유
                  "2", "1", "4", "2026-12-01", "2026-12-24",  # 한정 → 수진 님만 → 날짜 직접(앞 날짜는 다시 묻는다)
                  "수진 님은 당일 취소해도 반액 환불한다."])  # 배운 것 고쳐 쓰기
    shown = []
    human = InteractiveApprover(ask=lambda _: next(typed), say=shown.append)
    run_events(owner, state, script(F4A, F4), fake_classifier, human, events=pick(ev, "F4a", "F4"),
               lesson_writer=writer("단골이 당일 취소하면 반액 환불한다.", "this_month", "customer"), **QUIET)
    screen = "\n".join(shown)
    assert "어디까지 적용할까요? · 판례 P1 · 수진 님" in screen
    assert "사장님 거절(이 초안은 보내지 않음): 단골은 이번 달만 반액 환불해줘" in screen
    assert "AI가 이해한 것: 단골이 당일 취소하면 반액 환불한다." in screen
    assert "이번 주까지(12/20)" in screen and "AI 추천: 수진 님만 · 이번 달까지(12/31)" in screen
    assert "받은 날(2026-12-15)보다 앞" in screen
    p = precedents(state, "flower")[0]
    assert p["scope"] == {"kind": "limited", "who": "customer", "until": "2026-12-24"}
    assert p["lesson"] == "수진 님은 당일 취소해도 반액 환불한다." and p["lesson_by"] == "owner"


def test_ask_option_shows_new_question_and_takes_numbers(tmp_path):
    """--answers 파일 + --ask F4: 고른 메시지는 사람이 터미널에서 '어디까지 적용할까요?'에 번호로 답한다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    typed, shown = iter(["n", "단골은 이번 주만 반액", "2", "2", "1", ""]), []  # 거절 → 한정 → 모든 손님 → 이번 주까지 → 그대로
    human = InteractiveApprover(ask=lambda _: next(typed), say=shown.append)
    boss = ScriptedApprover({"approvals": {"F4a": [{"decision": "approve"}]}}, ask_ids={"F4"}, interactive=human, **QUIET)
    run_events(owner, state, script(F4A, F4), fake_classifier, boss, events=pick(ev, "F4a", "F4"),
               lesson_writer=writer("단골이 당일 취소하면 반액 환불한다."), **QUIET)
    assert any("어디까지 적용할까요? · 판례 P1" in x for x in shown)
    p = precedents(state, "flower")[0]
    assert p["scope"] == {"kind": "limited", "who": "everyone", "until": "2026-12-20"}
    assert p["lesson"] == "단골이 당일 취소하면 반액 환불한다." and p["lesson_by"] == "ai"  # 사장님이 보고 그대로 둔 문장


def test_terminal_old_yes_no_still_answers_scope(tmp_path):
    """터미널 첫 물음은 예전 y/n 도 받는다: n → 이번만 (배운 것 고치기는 묻지 않는다)."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    typed = iter(["y", "n", "단골은 반액", "n"])
    human = InteractiveApprover(ask=lambda _: next(typed), say=lambda _: None)
    run_events(owner, state, script(F4A, F4), fake_classifier, human, events=pick(ev, "F4a", "F4"), **QUIET)
    p = precedents(state, "flower")[0]
    assert p["scope"]["kind"] == "once" and p["promotion"]["answer"] == "아니요"


# ---------------- 답 파일: 새 칸과 옛 칸 ----------------


def test_answer_file_scope_and_lesson(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    data = {"approvals": {"F4a": [{"decision": "approve"}],
                          "F4": [{"decision": "reject", "message": "단골은 이번 주만 반액",
                                  "scope": {"kind": "limited", "who": "everyone", "until": "this_week"}}]}}
    shown = []
    run_events(owner, state, script(F4A, F4), fake_classifier, ScriptedApprover(data, say=shown.append),
               events=pick(ev, "F4a", "F4"), lesson_writer=writer("단골은 당일 취소해도 반액 환불한다."), **QUIET)
    assert any("어디까지 적용할까요? → 한정: 모든 손님 · 2026-12-20 까지  (파일 답)" in x for x in shown)
    p = precedents(state, "flower")[0]
    assert p["scope"]["until"] == "2026-12-20" and p["lesson_by"] == "ai"

    # 사장님이 고쳐 쓴 문장(lesson)과 앞으로 계속(rule) + promote_review
    owner, state, ev = setup_shop(tmp_path / "b", "flower")
    data["approvals"]["F4"] = [{"decision": "reject", "message": "단골은 반액", "scope": {"kind": "rule"},
                                "lesson": "단골의 당일 취소는 반액 환불한다.", "promote_review": "approve"}]
    res = run_events(owner, state, run_script(F4A, F4, PROMOTE_OK), fake_classifier, ScriptedApprover(data, **QUIET),
                     events=pick(ev, "F4a", "F4"), lesson_writer=writer(), **QUIET)
    p = precedents(state, "flower")[0]
    assert p["lesson_by"] == "owner" and p["scope"]["kind"] == "rule" and res.outcomes[-1].promotions[0].version == 2


def test_old_answer_file_and_old_owner_still_work(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    data = {"approvals": {"F4a": [{"decision": "approve"}],
                          "F4": [{"decision": "reject", "message": "단골은 반액", "promote": False}]}}
    shown, w = [], writer("단골은 당일 취소해도 반액 환불한다.")
    run_events(owner, state, script(F4A, F4), fake_classifier, ScriptedApprover(data, say=shown.append),
               events=pick(ev, "F4a", "F4"), lesson_writer=w, **QUIET)
    assert any("규칙으로 반영해서 새 계획서를 만들까요? → 아니요" in x for x in shown)  # 옛 물음 그대로
    p = precedents(state, "flower")[0]
    assert p["scope"]["kind"] == "once" and p["promotion"]["answer"] == "아니요" and p["clause_ids"] == ["C4"]
    # 사장님이 '어디까지 적용할까요?'를 보지 않았으니 AI 문장은 남기지 않고, 배운 것 AI 도 부르지 않는다
    assert "lesson" not in p and "lesson_by" not in p and w.seen == []

    # ask_scope 도 ask_promote 도 없는 사장님 대역(평가 대역 등): 이번만으로 적고, 배운 것 AI 는 부르지 않는다
    owner, state, ev = setup_shop(tmp_path / "b", "flower")
    w = writer()
    run_events(owner, state, script(F4A, F4), fake_classifier,
               Owner({"F4a": [("approve", "")], "F4": [("reject", "단골은 반액")]}),
               events=pick(ev, "F4a", "F4"), lesson_writer=w, **QUIET)
    p = precedents(state, "flower")[0]
    assert p["scope"]["kind"] == "once" and w.seen == [] and "lesson" not in p


@pytest.mark.parametrize("entry", [
    {"decision": "reject", "message": "x", "promote": True, "scope": {"kind": "once"}},  # 어긋남
    {"decision": "reject", "message": "x", "promote": False, "scope": {"kind": "rule"}},  # 어긋남
    {"decision": "approve", "scope": {"kind": "once"}},  # 승인엔 판례가 없다
    {"decision": "reject", "message": "x", "scope": {"kind": "limited", "until": "this_week"}},  # 대상 없음
    {"decision": "reject", "message": "x", "scope": {"kind": "limited", "who": "everyone", "until": "12/20"}},
    {"decision": "reject", "message": "x", "scope": {"kind": "sometimes"}},
    {"decision": "reject", "message": "x", "lesson": "  "},
    {"decision": "reject", "message": "x", "scope": {"kind": "once"}, "promote_review": "approve"},
])
def test_answer_file_shape_is_checked(entry):
    with pytest.raises(SystemExit):
        ScriptedApprover({"approvals": {"F4": [entry]}})


def test_answer_file_date_before_message_stops(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    data = {"approvals": {"F4a": [{"decision": "approve"}],
                          "F4": [{"decision": "reject", "message": "x",
                                  "scope": {"kind": "limited", "who": "everyone", "until": "2026-12-01"}}]}}
    with pytest.raises(SystemExit, match="F4"):
        run_events(owner, state, script(F4A, F4), fake_classifier, ScriptedApprover(data, **QUIET),
                   events=pick(ev, "F4a", "F4"), **QUIET)


# ---------------- 옛 판례 ----------------


OLD = [
    {"id": "P1", "customer": "수진 님", "case_id": "F4", "situation": "고객: 취소 / 보내려던 초안: 환불 불가", "decision": "거절",
     "reason": "단골은 반액", "at": "2026-12-15T00:00:00+00:00",
     "promotion": {"answer": "네", "result": "승인", "plan_version": 2}},
    {"id": "P2", "customer": "민지 님", "case_id": "F1", "situation": "고객: 문의", "decision": "취소", "reason": "통화로 정리",
     "at": "2026-12-15T00:00:00+00:00", "promotion": {"answer": "아니요"}},
]


def test_old_precedents_read_as_before(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    (state / "flower").mkdir(parents=True, exist_ok=True)
    (state / "flower" / "precedents.json").write_text(json.dumps(OLD, ensure_ascii=False), encoding="utf-8")
    s = new_session(owner, state, fake_classifier, ev["F5"])
    read = json.loads({t.name: t for t in make_tools(s)}["read_precedents"].invoke({}))
    assert all("applies_now" not in p and "range" not in p for p in read)
    assert "계획서 2안 조항" in read[0]["scope"] and "하나를 끝낸" in read[1]["scope"]
    assert [scope.scope_of(p)["kind"] for p in OLD] == ["rule", "once"]
    assert PrecedentStore(state, "flower").all() == OLD  # 읽기만 하고 고치지 않는다


# ---------------- 웹 화면 API ----------------


def test_web_scope_card_new_and_old_answers(tmp_path, monkeypatch):
    from test_web import web_shop, wait

    from flow_sentinel.history import HistoryStore
    from flow_sentinel.web import UserError, WebApp

    # 화면은 배운 것 AI 를 model 로 만든다. 여기선 가짜로 바꿔 끼운다
    monkeypatch.setattr(scope, "make_lesson_writer", lambda model: writer("단골은 당일 취소해도 반액 환불한다.", "this_month", "customer"))
    app = web_shop(tmp_path, script(F4A, F4))
    app.next_event("flower")
    app.answer("flower", {"id": wait(app)["pending"]["id"], "decision": "approve"})
    wait(app)
    app.next_event("flower")
    app.answer("flower", {"id": wait(app)["pending"]["id"], "decision": "reject", "reason": "단골은 이번 달만 반액"})

    card = wait(app)["pending"]
    assert card["kind"] == "promote" and card["precedent_id"] == "P1"  # 예전 카드 칸은 그대로
    assert card["scope_question"] == "어디까지 적용할까요?" and card["lesson"] == "단골은 당일 취소해도 반액 환불한다."
    assert card["owner_decision"] == {"decision": "거절", "reason": "단골은 이번 달만 반액"}
    assert card["scope_options"]["default"] == "once" and card["scope_options"]["received_date"] == "2026-12-15"
    assert card["suggested"] == {"kind": "limited", "who": "customer", "until": "this_month", "until_date": "2026-12-31"}
    for bad in ({"decision": "limited", "who": "customer", "until": "2026-12-01"},  # 받은 날보다 앞
                {"decision": "limited", "until": "this_week"},  # 대상 없음
                {"decision": "limited", "who": "customer", "until": "date"},  # 날짜를 안 적음
                {"decision": "sometimes"}):
        with pytest.raises(UserError):
            app.answer("flower", {"id": card["id"], **bad})
    app.answer("flower", {"id": card["id"], "decision": "limited", "who": "customer", "until": "this_week",
                          "lesson": "수진 님은 이번 주 당일 취소도 반액 환불한다."})
    s = wait(app)
    assert s["error"] is None and s["pending"] is None
    p = s["precedents"][0]
    assert p["reason"] == "단골은 이번 달만 반액" and p["decision"] == "거절"  # 기존 칸 그대로
    assert p["lesson"] == "수진 님은 이번 주 당일 취소도 반액 환불한다." and p["lesson_by"] == "owner"
    assert p["scope"] == {"kind": "limited", "who": "customer", "until": "2026-12-20"}
    assert p["clause_ids"] == ["C4"] and p["expired"] is False

    # 기한 지남: 이 직원이 마지막으로 받은 문자(2027-01-20)를 기준으로 본다
    HistoryStore(tmp_path / "state", "flower").mark_processed("F5")
    s = WebApp(tmp_path, lambda: None, lambda m: fake_classifier, owner_ids=["flower"]).state("flower")
    assert s["precedents"][0]["expired"] is True


def test_web_scope_card_takes_old_yes_no(tmp_path, monkeypatch):
    from test_web import web_shop, wait

    monkeypatch.setattr(scope, "make_lesson_writer", lambda model: broken_writer)
    app = web_shop(tmp_path, script(F4A, F4))
    app.next_event("flower")
    app.answer("flower", {"id": wait(app)["pending"]["id"], "decision": "approve"})
    wait(app)
    app.next_event("flower")
    app.answer("flower", {"id": wait(app)["pending"]["id"], "decision": "cancel", "reason": "통화로 정리함"})
    card = wait(app)["pending"]
    assert card["lesson"] is None and card["lesson_note"]  # AI 가 못 써도 카드는 뜬다
    app.answer("flower", {"id": card["id"], "yes": False})  # 예전 모양 답
    p = wait(app)["precedents"][0]
    assert p["scope"] == {"kind": "once", "who": None, "until": None} and p["promotion"]["answer"] == "아니요"
    assert p["lesson"] is None and p["expired"] is False


def test_web_state_old_precedents_get_default_fields(tmp_path):
    from flow_sentinel.web import WebApp

    owner, state, ev = setup_shop(tmp_path, "flower")
    (state / "flower" / "precedents.json").write_text(json.dumps(OLD, ensure_ascii=False), encoding="utf-8")
    s = WebApp(tmp_path, lambda: None, lambda m: fake_classifier, owner_ids=["flower"]).state("flower")
    got = [(p["scope"]["kind"], p["lesson"], p["lesson_by"], p["clause_ids"], p["expired"]) for p in s["precedents"]]
    assert got == [("rule", None, None, [], False), ("once", None, None, [], False)]


# ---------------------------------------------------------------- 배운 것 문장이 사장님 말보다 넓어지지 않게 (카드 26)


def test_lesson_prompt_keeps_names_and_limits():
    """실제 시연 F4: "수진 님은 단골이라 이번만 반액 환불해줘." → '수진 님'·'이번만'이 빠진 단골 전체 규칙 문장이 나왔다.
    프롬프트 규칙 줄에 '사람과 한정하는 말을 빼거나 넓히지 않는다'가 들어 있는지 본다(문장을 코드로 판정하지는 않는다)."""
    p = scope.LESSON_PROMPT
    rules = p.split("\n규칙\n", 1)[1].split("\n\n", 1)[0]
    line = next(x for x in rules.splitlines() if "한정하는 말" in x)
    for word in ("손님 이름", "'이번만'", "빼거나 넓히지 않는다", "주어도 그 사람", "손님 전체의 규칙"):
        assert word in line, word
    # 끝맺음·숫자 규칙은 그대로, 입력 칸도 그대로 채워진다
    assert '"~한다" 또는 "~하지 않는다"로 끝나는 한 문장' in rules and "지어내지 않는다" in rules
    filled = p.format(customer="수진 님", message="오늘 화환 취소할게요", attempt="환불 불가 안내",
                      decision="거절", reason="수진 님은 단골이라 이번만 반액 환불해줘.", clauses="(없음)")
    assert "사장님 말: 수진 님은 단골이라 이번만 반액 환불해줘." in filled
