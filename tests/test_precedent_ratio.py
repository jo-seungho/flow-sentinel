# 한정 판례에 사장님이 적은 비율을 비율 계산 도구(calc_share)가 받는지 확인하는 테스트. Claude 호출 없음
"""카드 25: 지금 해당하는 한정 판례의 사장님 말(reason)에 적힌 비율('반액')을 calc_share 가 받는다. 비율만이다.

장면 (꽃집)
- F4: 수진 님 당일 취소. 사장님이 "수진 님은 단골이라 당일 취소해도 반액 환불해줘."로 거절하고 범위를 '한정(수진 님만, 기한 없음)'으로 골랐다 → P1.
- F5: 한 달 뒤 수진 님이 또 당일 취소. AI 가 P1 을 근거로 선금 54,000원의 반액 27,000원을 계산해 초안을 쓴다.

여기서 고정하는 것
- 네 조건(AI 가 판례 번호를 넘김, 한정 판례, 지금 해당, 사장님 말 원문에 그 비율)을 다 만족해야 계산한다.
- 판례 비율로 계산한 초안은 판단 기록이 그 판례를 근거로 댄 '승인 요청'일 때만 승인 화면에 올라간다.
- 판례 속 금액은 여전히 받지 않는다. 판례 번호를 안 넘긴 옛 호출은 예전과 똑같다.
"""

import json

from judge_fixtures import FACTS, fake_classifier, setup_shop
from test_precedent_scope import ScopeBoss
from test_run import F4A, F5A, READ, Owner, history, outbox, script
from test_share import DRAFT, F5A_QUOTE, shop_with_half_rule

from flow_sentinel import judge_agent
from flow_sentinel.history import PrecedentStore
from flow_sentinel.judge_agent import Event, make_tools, new_session
from flow_sentinel.runner import run_events

QUIET = dict(say=lambda _: None)
SUJIN = "수진 님은 단골이라 당일 취소해도 반액 환불해줘."
LIMITED = {"kind": "limited", "who": "customer", "until": None}  # 수진 님만, 기한 없음
F4_STEPS = READ + [
    ("record_decision", {"action": "승인 요청", "reason": "당일 취소는 환불 불가", "clause_ids": ["C4"]}),
    ("send_message", {"text": "수진 님, 생화라 당일 취소는 환불이 어려워요. 죄송해요.", "clause_ids": ["C4"]}),
]
CALC_P1 = [("calc_quote", F5A_QUOTE),  # 앞선 건(F5a) 품목으로 선금 54,000원부터 코드가 낸다
           ("calc_share", {"base_won": 54000, "ratio": "1/2", "clause_ids": [], "precedent_ids": ["P1"]})]
QUOTE_C4 = "생화라 환불이 안 된다고"
NEED_P1 = {"ask": "당일 취소 선금 환불", "clause_ids": ["C4"], "quote": QUOTE_C4, "precedent_ids": ["P1"]}
NEED_C4 = {"ask": "당일 취소 선금 환불", "clause_ids": ["C4"], "quote": QUOTE_C4}
DECIDE_P1 = ("record_decision", {"action": "승인 요청", "reason": "한정 판례 P1대로 선금 반액 27,000원 환불을 올려요",
                                 "clause_ids": ["C4"], "precedent_ids": ["P1"]})
SEND = ("send_message", {"text": DRAFT, "clause_ids": ["C4"]})
F5_OK = READ + CALC_P1 + [("check_requests", {"requests": [NEED_P1], "precedent_conflict": True}), DECIDE_P1, SEND]


def taught(tmp_path, monkeypatch, answers_f5):
    """F4a 주문 → F4 거절(반액) + 범위 '한정(수진 님만)' → F5a 주문까지 실제 흐름으로 가르친다. 그다음 판단표를 켠다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    boss = ScopeBoss({"F4a": [("approve", "")], "F4": [("reject", SUJIN)], "F5a": [], "F5": list(answers_f5)}, LIMITED)
    run_events(owner, state, script(F4A, F4_STEPS, F5A), fake_classifier, boss,
               events=[ev["F4a"], ev["F4"], ev["F5a"]], **QUIET)
    monkeypatch.setattr(judge_agent, "REQUIRE_TABLE", True)  # 이제부터는 판단표까지 거친다
    return owner, state, ev, boss


def seeded(tmp_path, monkeypatch, reason=SUJIN, scope=LIMITED, lesson=None, customer="수진 님"):
    """판례를 직접 넣은 가게. F5a 주문까지 돌려 두고 판단표를 켠다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    run_events(owner, state, script(F5A), fake_classifier, Owner({"F5a": []}), events=[ev["F5a"]], **QUIET)
    ps = PrecedentStore(state, "flower")
    pid = ps.add(customer=customer, case_id="F4a", situation="고객: 오늘 받을 화환 취소, 선금 환불되나요? / "
                 "보내려던 초안: 생화라 당일 취소는 환불이 어려워요", decision="거절", reason=reason)
    ps.update(pid, scope=scope, **({"lesson": lesson, "lesson_by": "ai"} if lesson else {}))
    monkeypatch.setattr(judge_agent, "REQUIRE_TABLE", True)
    return owner, state, ev


def run_f5(owner, state, ev, steps, answers=()):
    boss = Owner({"F5": list(answers)})
    res = run_events(owner, state, script(steps), fake_classifier, boss, events=[ev["F5"]], **QUIET)
    return res.outcomes[0], boss


def tools_after_quote(owner, state, event, classifier=fake_classifier):
    """판단 도구를 직접 부른다: 읽기·분류·연결 다음 F5a 품목으로 견적(선금 54,000원)까지."""
    s = new_session(owner, state, classifier, event)
    tools = {t.name: t for t in make_tools(s)}
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    tools["calc_quote"].invoke(F5A_QUOTE)
    return s, tools


def share_p1(tools, ratio="1/2"):
    return tools["calc_share"].invoke({"base_won": 54000, "ratio": ratio, "clause_ids": [], "precedent_ids": ["P1"]})


def f5_decisions(state):
    return [d["action"] for d in history(state, "flower")["decisions"] if d["event_id"] == "F5"]


# ---------------- 1. 받는 길: 한정·지금 해당·사장님 말에 '반액' ----------------


def test_limited_precedent_half_reaches_owner_and_is_sent_after_approval(tmp_path, monkeypatch):
    owner, state, ev, boss = taught(tmp_path, monkeypatch, [("approve", "")])
    p1 = PrecedentStore(state, "flower").get("P1")
    assert p1["reason"] == SUJIN and p1["scope"] == LIMITED  # 실제 흐름으로 생긴 한정 판례

    res = run_events(owner, state, script(F5_OK), fake_classifier, boss, events=[ev["F5"]], **QUIET)
    out = res.outcomes[0]
    assert out.blocked == [] and out.action == "승인 요청"
    assert boss.seen[-1].event.id == "F5" and boss.seen[-1].text == DRAFT  # 숫자 검사를 통과해 승인 화면에 올라갔다
    assert [p["id"] for p in boss.seen[-1].precedents] == ["P1"]
    assert out.sent == 1 and outbox(state, "flower")[-1]["text"] == DRAFT  # 사장님이 승인해서 나갔다
    assert f5_decisions(state) == ["승인 요청", "사장님 승인"]


# ---------------- 2. 판단 기록에 그 판례가 없으면 막힌다 ----------------


def test_same_draft_without_precedent_in_decision_is_blocked(tmp_path, monkeypatch):
    owner, state, ev = seeded(tmp_path, monkeypatch)
    steps = READ + CALC_P1 + [
        ("check_requests", {"requests": [NEED_C4]}),  # C4 는 사장님 승인 조항이라 '승인 요청'
        ("record_decision", {"action": "승인 요청", "reason": "선금 반액 27,000원 환불을 올려요", "clause_ids": ["C4"]}),
        SEND,
    ]
    out, boss = run_f5(owner, state, ev, steps)
    assert boss.seen == [] and out.sent == 0  # 승인 화면에 올리지도 않았다
    assert "precedent_ids 에 P1" in out.blocked[0] and "27,000원" in out.blocked[0]
    assert f5_decisions(state) == ["승인 요청", "코드 거부"]


# ---------------- 3~7. 네 조건 중 하나라도 빠지면 calc_share 가 받지 않는다 ----------------


def test_other_customer_cannot_use_sujin_limited_ratio(tmp_path, monkeypatch):
    owner, state, ev = seeded(tmp_path, monkeypatch)
    minji = Event(id="F9", customer="민지 님", received_at="2027-01-20T09:00:00+09:00",
                  text="사장님 오늘 받기로 한 꽃다발 취소할게요")
    s, tools = tools_after_quote(owner, state, minji, classifier=lambda e, items: FACTS["F5"])
    out = share_p1(tools)
    assert out.startswith("거부") and "해당하지 않아요" in out and "수진 님에게만" in out
    assert 27000 not in s.ledger["won"] and s.precedent_calc == {}
    # 판단표도 그 판례를 근거로 못 댄다 (카드 21 그대로)
    assert tools["check_requests"].invoke({"requests": [NEED_P1]}).startswith("거부")


def test_expired_limited_precedent_ratio_is_refused(tmp_path, monkeypatch):
    owner, state, ev = seeded(tmp_path, monkeypatch, scope={"kind": "limited", "who": "customer", "until": "2026-12-31"})
    s, tools = tools_after_quote(owner, state, ev["F5"])  # F5 는 2027-01-20
    out = share_p1(tools)
    assert out.startswith("거부") and "기한 2026-12-31" in out and 27000 not in s.ledger["won"]


def test_once_and_rule_precedents_are_refused(tmp_path, monkeypatch):
    for kind in ("once", "rule"):
        owner, state, ev = seeded(tmp_path / kind, monkeypatch, scope={"kind": kind, "who": None, "until": None})
        s, tools = tools_after_quote(owner, state, ev["F5"])
        out = share_p1(tools)
        assert out.startswith("거부") and "'한정'으로 정한 판례의 비율만" in out, kind
        assert "기준값 1/2" in out and 27000 not in s.ledger["won"]  # 조항에 없다는 예전 까닭도 그대로 보인다


def test_ratio_not_in_owner_words_is_refused(tmp_path, monkeypatch):
    owner, state, ev = seeded(tmp_path, monkeypatch)  # 사장님 말은 '반액'
    s, tools = tools_after_quote(owner, state, ev["F5"])
    out = share_p1(tools, ratio="30%")
    assert out.startswith("거부") and "비율 30% 이(가) 판례 P1 의 사장님 말에 없어요" in out
    assert 16200 not in s.ledger["won"]


def test_ratio_only_in_lesson_is_refused(tmp_path, monkeypatch):
    owner, state, ev = seeded(tmp_path, monkeypatch, reason="수진 님은 단골이라 이번엔 봐줘.",
                              lesson="단골 수진 님의 당일 취소는 선금 반액을 환불한다.")
    s, tools = tools_after_quote(owner, state, ev["F5"])
    out = share_p1(tools)
    assert out.startswith("거부") and "사장님 말에 없어요" in out and 27000 not in s.ledger["won"]


# ---------------- 8. 판례 속 금액은 여전히 받지 않는다 (범위 밖) ----------------


def test_amount_in_precedent_is_still_blocked(tmp_path, monkeypatch):
    owner, state, ev = seeded(tmp_path, monkeypatch, reason="수진 님은 단골이라 당일 취소해도 3,000원만 받아.")
    s, tools = tools_after_quote(owner, state, ev["F5"])
    assert share_p1(tools).startswith("거부")  # 사장님 말에 비율이 없다
    steps = READ + [
        ("check_requests", {"requests": [NEED_P1], "precedent_conflict": True}),
        ("record_decision", {"action": "승인 요청", "reason": "한정 판례 P1대로 안내해요", "clause_ids": ["C4"],
                             "precedent_ids": ["P1"]}),
        ("send_message", {"text": "수진 님, 단골이시라 3,000원만 받고 나머지는 돌려드릴게요.", "clause_ids": ["C4"]}),
    ]
    out, boss = run_f5(owner, state, ev, steps)
    assert boss.seen == [] and out.sent == 0 and "3,000원" in out.blocked[0]


# ---------------- 9. 판례 비율로 계산한 문자가 승인 없이 나가는 길이 없다 ----------------


def test_precedent_ratio_request_is_always_approval_request(tmp_path, monkeypatch):
    owner, state, ev = seeded(tmp_path, monkeypatch)
    # (가) 판단표가 P1 을 근거로 대면 코드가 '승인 요청'으로 정한다. AI 가 '처리'로 기록하려 하면 거부
    s, tools = tools_after_quote(owner, state, ev["F5"])
    assert '"amount": 27000' in share_p1(tools)
    table = json.loads(tools["check_requests"].invoke({"requests": [NEED_P1], "precedent_conflict": True}))
    assert table["action"] == "승인 요청"
    refused = tools["record_decision"].invoke({"action": "처리", "reason": "반액 환불", "clause_ids": ["C4"],
                                               "precedent_ids": ["P1"]})
    assert refused.startswith("거부") and s.decision is None

    # (나) 판단표엔 P1 이 없어 '처리'가 됐는데 기록에만 P1 을 대고 판례 비율 금액을 보내려 하면 승인 화면 전에 막힌다
    need_c1 = {"ask": "주문 건 안내", "clause_ids": ["C1"], "quote": "단가표로 견적을 보내고"}
    steps = READ + CALC_P1 + [
        ("check_requests", {"requests": [need_c1]}),
        ("record_decision", {"action": "처리", "reason": "주문 건을 안내해요", "clause_ids": ["C1"], "precedent_ids": ["P1"]}),
        SEND,
    ]
    out, boss = run_f5(owner, state, ev, steps)
    assert boss.seen == [] and out.sent == 0 and outbox(state, "flower") == []
    assert "'승인 요청'으로만 보낼 수 있어요" in out.blocked[0]
    assert f5_decisions(state) == ["처리", "코드 거부"]


# ---------------- 10. 승인 카드 '코드가 확인한 것'에 출처가 보인다 ----------------


def test_approval_card_checks_show_limited_precedent_source(tmp_path, monkeypatch):
    owner, state, ev, boss = taught(tmp_path, monkeypatch, [("reject", "이번엔 전액 환불 안 해")])
    run_events(owner, state, script(F5_OK), fake_classifier, boss, events=[ev["F5"]], **QUIET)
    details = [c["detail"] for c in boss.seen[-1].checks]
    assert "27,000원 = 한정 판례 P1(사장님 말)" in details
    assert "50% = 한정 판례 P1(사장님 말)" in details
    assert any(d.startswith("P1: 사장님이 정한 '한정: 수진 님만 · 기한 없음' 범위 안이에요") for d in details)
    assert boss.seen[-1].checks[-1] == judge_agent.NOT_CHECKED


# ---------------- 11. 판례 번호를 안 넘긴 옛 호출은 예전과 똑같다 ----------------


def test_old_call_without_precedent_ids_is_unchanged(tmp_path, monkeypatch):
    # 조항(C4 '반액' 규칙)이 있는 가게: 예전처럼 계산하고, 결과 모양·출처 이름도 예전 그대로
    owner, state, ev = shop_with_half_rule(tmp_path / "rule")
    s, tools = tools_after_quote(owner, state, ev["F5"])
    ok = tools["calc_share"].invoke({"base_won": 54000, "ratio": "1/2", "clause_ids": ["C4"]})
    assert json.loads(ok).keys() == {"amount", "rule"} and json.loads(ok)["amount"] == 27000
    assert s.origin[("won", 27000)] == ["계산 도구(비율)"] and s.precedent_calc == {}

    # 지금 해당하는 한정 판례가 있어도 번호를 안 넘기면(빈 목록도) 예전처럼 막힌다. 판례를 저절로 쓰지 않는다
    owner, state, ev = seeded(tmp_path / "limited", monkeypatch)
    s, tools = tools_after_quote(owner, state, ev["F5"])
    old = tools["calc_share"].invoke({"base_won": 54000, "ratio": "1/2", "clause_ids": ["C4"]})
    empty = tools["calc_share"].invoke({"base_won": 54000, "ratio": "1/2", "clause_ids": ["C4"], "precedent_ids": []})
    assert old == empty == "거부: 기준값 1/2 이(가) 조항 C4에 없다"
    assert 27000 not in s.ledger["won"]


# ---------------- 보완: 계산 없이 '반액'만 쓴 초안이 막히면 갈 길을 알려 준다 (판정은 그대로) ----------------

WORD_ONLY = "수진 님, 단골이셔서 반액 환불해 드릴게요."  # 계산 도구를 안 부르고 '반액'만 쓴 초안
WORD_ONLY_STEPS = READ + [
    ("check_requests", {"requests": [NEED_C4]}),
    ("record_decision", {"action": "승인 요청", "reason": "단골이라 반액 환불을 올려요", "clause_ids": ["C4"]}),
    ("send_message", {"text": WORD_ONLY, "clause_ids": ["C4"]}),
]
BLOCKED_50 = "초안의 50% 은(는) 코드가 계산하거나 계획서에 있는 값이 아니에요"
HINT_P1 = ("초안의 50% 은(는) 한정 판례 P1 의 사장님 말에 있어요. "
           "calc_share 에 precedent_ids 로 P1 을(를) 넘겨 금액을 계산하고, 판단 기록에도 P1 을(를) 대세요")


def test_blocked_ratio_hints_the_limited_precedent_that_applies(tmp_path, monkeypatch):
    owner, state, ev = seeded(tmp_path, monkeypatch)
    out, boss = run_f5(owner, state, ev, WORD_ONLY_STEPS)
    assert boss.seen == [] and out.sent == 0  # 막히는 건 그대로다
    assert BLOCKED_50 in out.blocked[0] and HINT_P1 in out.blocked[0]


def test_no_hint_when_the_precedent_does_not_apply(tmp_path, monkeypatch):
    cases = {
        "expired": dict(scope={"kind": "limited", "who": "customer", "until": "2026-12-31"}),
        "other_customer": dict(customer="민지 님"),
        "once": dict(scope={"kind": "once", "who": None, "until": None}),
        "rule": dict(scope={"kind": "rule", "who": None, "until": None}),
    }
    for name, kw in cases.items():
        owner, state, ev = seeded(tmp_path / name, monkeypatch, **kw)
        out, boss = run_f5(owner, state, ev, WORD_ONLY_STEPS)
        assert boss.seen == [] and out.sent == 0, name
        assert BLOCKED_50 in out.blocked[0] and "한정 판례" not in out.blocked[0], name
