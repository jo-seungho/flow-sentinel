"""비율 금액(calc_share): '선금의 반액 환불' 같은 금액도 코드가 계산해야 초안에 쓸 수 있다. Claude 호출 없음.

실제 실행(12/14, '네' 경로): 판례를 규칙으로 올려 'C4. 단골 당일 취소 → 선금 반액 환불'이 생겼다.
F5 에서 AI가 반액 27,000원을 맞게 썼는데, 반을 계산해 주는 도구가 없어 '출처 없는 숫자'로 막혔다. 그걸 고친다.
"""

import copy
from fractions import Fraction

from judge_fixtures import FLOWER_PLAN, fake_classifier, session_and_tools, setup_shop
from test_run import F5A, READ, Owner, history, pick, script

from flow_sentinel import calc, numbers
from flow_sentinel.runner import run_events
from flow_sentinel.storage import PlanStore

HALF_RULE = {"id": "C4", "when": "당일 취소",
             "then": "단골 손님이면 선금 반액을 환불해준다. 아니면 생화라 환불이 안 된다고 기분 안 상하게 설명한다",
             "owner_approval": True, "source": "판례"}
F5A_QUOTE = {"items": [{"name": "꽃다발", "qty": 4}], "table": "stock", "distance_km": 1,
             "deposit_over": 150000, "deposit_percent": 30, "clause_ids": ["C2", "C3"]}
DRAFT = "수진 님, 단골이시라 선금 54,000원의 반액인 27,000원을 환불해 드릴게요."


def shop_with_half_rule(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    plan = copy.deepcopy(FLOWER_PLAN)
    plan["clauses"] = [HALF_RULE if c["id"] == "C4" else c for c in plan["clauses"]]
    PlanStore(state, "flower").save(plan, status="approved", procedure_hash=owner.current_hash(), promoted_from="P1")
    return owner, state, ev


def test_half_words_and_share_math():
    assert Fraction(1, 2) in numbers.ratios("선금 반액을 환불해준다")
    assert calc.share(54000, Fraction(1, 2)).amount == 27000
    assert calc.share(51000, Fraction(1, 3)).amount == 17000
    assert calc.share(10001, Fraction(1, 2)).amount == 5000  # 원 단위 내림


def test_half_refund_draft_reaches_owner_screen(tmp_path):
    owner, state, ev = shop_with_half_rule(tmp_path)
    f5 = READ + [
        ("calc_quote", F5A_QUOTE),  # 앞선 건(F5a) 품목으로 선금부터 코드가 다시 낸다
        ("calc_share", {"base_won": 54000, "ratio": "1/2", "clause_ids": ["C4"]}),
        ("record_decision", {"action": "승인 요청", "reason": "단골 당일 취소라 C4대로 반액 안내", "clause_ids": ["C4"]}),
        ("send_message", {"text": DRAFT, "clause_ids": ["C4"]}),
    ]
    boss = Owner({"F5a": [], "F5": [("approve", "")]})
    res = run_events(owner, state, script(F5A, f5), fake_classifier, boss, events=pick(ev, "F5a", "F5"),
                     say=lambda _: None)
    f5_out = res.outcomes[-1]
    assert f5_out.blocked == [] and len(boss.seen) == 1 and boss.seen[0].text == DRAFT
    assert f5_out.sent == 1 and history(state, "flower")["decisions"][-2]["clause_ids"] == ["C4"]


def test_share_needs_code_base_and_clause_ratio(tmp_path):
    owner, state, ev = shop_with_half_rule(tmp_path)
    s, tools = session_and_tools(owner, state, ev["F5"])
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    # 이력에서 읽은 54,000원을 그대로 넣으면 안 된다: 이번에 코드가 계산한 값이 아님
    out = tools["calc_share"].invoke({"base_won": 54000, "ratio": "1/2", "clause_ids": ["C4"]})
    assert out.startswith("거부") and "calc_quote" in out
    tools["calc_quote"].invoke(F5A_QUOTE)
    # 조항에 없는 비율은 안 된다
    assert "조항" in tools["calc_share"].invoke({"base_won": 54000, "ratio": "30%", "clause_ids": ["C4"]})
    ok = tools["calc_share"].invoke({"base_won": 54000, "ratio": "반액", "clause_ids": ["C4"]})
    assert '"amount": 27000' in ok and 27000 in s.ledger["won"]


def test_half_without_rule_is_still_blocked(tmp_path):
    """규칙이 없으면(1안 그대로) 반액 숫자는 여전히 코드가 막는다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    s, tools = session_and_tools(owner, state, ev["F5"])
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    tools["calc_quote"].invoke(F5A_QUOTE)
    assert tools["calc_share"].invoke({"base_won": 54000, "ratio": "1/2", "clause_ids": ["C4"]}).startswith("거부")
