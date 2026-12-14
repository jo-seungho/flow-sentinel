# 판단표(check_requests): AI는 요청별 근거만 적고, 행동은 코드가 정하는지 확인하는 테스트
"""AI는 제안하고 코드가 정한다 (2026-12-14 흔들림 잡기, 대회 참고 예시 '타이리' 구조).

장면: 꽃집에 "내일 꽃다발 4개 가격이요?"가 오면 AI는 판단표에 '가격 문의 → C1, 인용 "단가표로 견적"'만 적는다.
행동(처리)은 코드가 정한다. AI가 다른 행동으로 기록하려 하면 코드가 돌려보낸다.
"""

import json

import pytest
from judge_fixtures import session_and_tools, setup_shop

from flow_sentinel import judge_agent

READS = ("read_plan", "read_history", "read_precedents", "classify_message", "link_message")


@pytest.fixture(autouse=True)
def _table_on(monkeypatch):
    monkeypatch.setattr(judge_agent, "REQUIRE_TABLE", True)


def tools_for(tmp_path, eid="F1"):
    owner, state, ev = setup_shop(tmp_path, "flower")
    s, tools = session_and_tools(owner, state, ev[eid])
    for name in READS:
        tools[name].invoke({})
    return s, tools


def table(tools, *needs, conflict=False):
    out = tools["check_requests"].invoke({"requests": list(needs), "precedent_conflict": conflict})
    return out if out.startswith("거부") else json.loads(out)


def test_근거가_다_있으면_코드가_처리_또는_승인_요청(tmp_path):
    s, tools = tools_for(tmp_path)
    assert table(tools, {"ask": "꽃다발 가격", "clause_ids": ["C1"], "quote": "단가표로 견적을 보내고"})["action"] == "처리"
    s.table = None
    t = table(tools, {"ask": "선금", "clause_ids": ["C2"], "quote": "선금 30%를 먼저 받고"})
    assert t["action"] == "승인 요청"  # C2 는 사장님 승인 조항


def test_근거가_없거나_사장님이_정할_게_있으면_물음(tmp_path):
    s, tools = tools_for(tmp_path)
    assert table(tools, {"ask": "포장 추가금", "clause_ids": []})["action"] == "물음"
    s.table = None
    t = table(tools, {"ask": "당일 취소 환불", "clause_ids": ["C4"], "quote": "생화라 환불이 안 된다고",
                      "missing": "사고 사정이라 예외를 줄지"})
    assert t["action"] == "물음" and "예외" in t["why"]
    s.table = None
    assert table(tools, {"ask": "가격", "clause_ids": ["C1"], "quote": "단가표로 견적"}, conflict=True)["action"] == "물음"


def test_조항에_없는_인용은_거부(tmp_path):
    _, tools = tools_for(tmp_path)
    out = table(tools, {"ask": "가격", "clause_ids": ["C1"], "quote": "단골은 10% 할인"})
    assert out.startswith("거부") and "인용" in out


def test_판단표와_다른_행동은_기록_못함(tmp_path):
    s, tools = tools_for(tmp_path)
    out = tools["record_decision"].invoke({"action": "처리", "reason": "견적", "clause_ids": ["C1"]})
    assert out.startswith("거부") and "판단표" in out  # 판단표 없이 기록 못 함
    table(tools, {"ask": "포장 추가금", "clause_ids": []})
    out = tools["record_decision"].invoke({"action": "처리", "reason": "견적", "clause_ids": ["C1"]})
    assert out.startswith("거부") and "'물음'" in out
    tools["record_decision"].invoke({"action": "물음", "question": "포장 추가금 얼마로 할까요?", "reason": "기준 없음",
                                     "clause_ids": []})
    assert s.decision["action"] == "물음" and s.decision["decided_by"] == "판단표(코드)"
    assert s.decision["requests"][0]["ask"] == "포장 추가금"


def test_판단표는_한_번만_내고_기록_조항도_판단표_것(tmp_path):
    s, tools = tools_for(tmp_path)
    table(tools, {"ask": "선금", "clause_ids": ["C2"], "quote": "선금 30%를 먼저 받고"})
    again = table(tools, {"ask": "가격", "clause_ids": ["C1"], "quote": "단가표로 견적"})
    assert again.startswith("거부") and s.table["action"] == "승인 요청"  # 결과를 보고 표를 바꿀 수 없다
    tools["record_decision"].invoke({"action": "승인 요청", "reason": "선금 안내", "clause_ids": ["C1"]})
    assert s.decision["clause_ids"] == ["C2"]  # 기록 근거는 판단표 조항


def test_물음_글의_암산_금액은_거부(tmp_path):
    s, tools = tools_for(tmp_path)
    table(tools, {"ask": "포장 추가금", "clause_ids": []})
    out = tools["record_decision"].invoke({"action": "물음", "question": "포장비 받을까요?",
                                           "reason": "꽃다발 45,000원에 포장 3,000원이면 48,000원이에요.", "clause_ids": []})
    assert out.startswith("거부") and "48,000원" in out
    out = tools["record_decision"].invoke({"action": "물음", "question": "포장비 받을까요?",
                                           "reason": "포장비 기준이 계획서에 없어요.", "clause_ids": []})
    assert out.startswith("기록함")
