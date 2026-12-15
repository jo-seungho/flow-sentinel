# 두 금액 더하기(calc_add): 견적 합계에 배달비 같은 다른 금액을 더한 값도 코드가 계산하는지 확인하는 테스트
"""AI에게 더하기를 시키지 않는다. 더할 금액은 계산 도구가 낸 값이거나 인용한 조항·조회한 가게 자료에 있는 값만 받는다."""

import json

from judge_fixtures import session_and_tools, setup_shop

F1_QUOTE = {"items": [{"name": "꽃다발", "qty": 4}], "table": "stock", "distance_km": 2,
            "deposit_over": 150000, "deposit_percent": 30, "clause_ids": ["C2", "C3"]}


def ready(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    s, tools = session_and_tools(owner, state, ev["F1"])
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    return s, tools


def test_add_amounts_from_code_and_cited_clause(tmp_path):
    s, tools = ready(tmp_path)
    tools["calc_quote"].invoke(F1_QUOTE)  # 합계 180,000원
    # 조항 C3 의 '7만 원'(배달 무료 기준)을 금액으로 더하는 예. 조항에 적힌 금액이면 받는다
    out = json.loads(tools["calc_add"].invoke({"amounts": [180000, 70000], "clause_ids": ["C3"]}))
    assert out["total"] == 250000 and "180,000원 + 70,000원 = 250,000원" == out["rule"]
    assert 250000 in s.ledger["won"]  # 합계는 초안에 쓸 수 있다
    tools["record_decision"].invoke({"action": "처리", "reason": "견적", "clause_ids": ["C1"]})
    assert s.send_problems("합계 250,000원이에요.", ["C1"], check_approval=False) == []


def test_add_refuses_amounts_not_from_code(tmp_path):
    s, tools = ready(tmp_path)
    tools["calc_quote"].invoke(F1_QUOTE)
    out = tools["calc_add"].invoke({"amounts": [180000, 5000], "clause_ids": ["C3"]})  # 5,000원은 어디에도 없다
    assert out.startswith("거부:") and "5,000원" in out and 185000 not in s.ledger["won"]
    assert tools["calc_add"].invoke({"amounts": [180000], "clause_ids": []}).startswith("거부:")  # 둘 이상
    assert tools["calc_add"].invoke({"amounts": [180000, -1], "clause_ids": []}).startswith("거부:")


def test_add_accepts_amount_written_in_looked_up_shop_text(tmp_path):
    """가게 자료의 글에 금액으로 적힌 값("배달비 5,000원")은 조회한 뒤에 더할 수 있다.
    (전에는 stock.json 의 맨 숫자 칸 unit_price 60000 을 더하는 예였다. 맨 숫자 칸은 이제 금액으로 안 받아서 글 속 금액으로 바꿨다)"""
    s, tools = ready(tmp_path)
    (s.owner.dir / "fees.json").write_text(json.dumps({"note": "시내 배달비 5,000원"}, ensure_ascii=False), encoding="utf-8")
    tools["calc_quote"].invoke(F1_QUOTE)
    assert tools["calc_add"].invoke({"amounts": [180000, 5000], "clause_ids": []}).startswith("거부:")  # 조회 전
    tools["lookup"].invoke({"name": "fees"})
    assert json.loads(tools["calc_add"].invoke({"amounts": [180000, 5000], "clause_ids": []}))["total"] == 185000


def test_add_refuses_bare_number_fields_in_shop_data(tmp_path):
    """가게 자료의 맨 숫자 칸(재고 10, 배달 반경 3, 단가 60000)은 금액이 아니다. 조회했어도 더하지 않는다.
    (AI가 calc_add([180000, 10]) 을 부르면 180,010원이 허용 장부에 들어가 초안 검사를 통과했다)"""
    s, tools = ready(tmp_path)
    tools["calc_quote"].invoke(F1_QUOTE)
    tools["lookup"].invoke({"name": "stock"})
    for bare in (10, 3, 60000):
        out = tools["calc_add"].invoke({"amounts": [180000, bare], "clause_ids": []})
        assert out.startswith("거부:"), bare
    assert 180010 not in s.ledger["won"]


def test_time_gap_refuses_infinite_or_nan_hours(tmp_path):
    """check_time_gap 의 min_hours 에 무한대·NaN 이 오면 예외로 죽었다. 다른 계산 도구처럼 '거부:'를 돌려준다."""
    _, tools = ready(tmp_path)
    for bad in (float("inf"), float("-inf"), float("nan")):
        out = tools["check_time_gap"].invoke({"end": "2026-12-15T15:00:00+09:00", "min_hours": bad, "clause_ids": ["C5"]})
        assert out.startswith("거부:"), bad
