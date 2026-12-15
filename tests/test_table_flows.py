# 판단표(check_requests)를 켠 채 두 가게의 대표 흐름(정상, 중복 침묵, 정정, 승인 거절)이 끝까지 도는지 확인하는 테스트
"""다른 대본 테스트는 판단표를 끄고 돈다(tests/conftest.py). 실제 실행은 켜고 돈다.
여기서는 켠 채로 run_events 를 돌려, 판단표 → 코드가 정한 행동 → 기록 → 승인 화면 → 발송까지 이어지는지 본다."""

import pytest
from judge_fixtures import FACTS, fake_classifier, setup_shop
from test_run import READ, Owner, history, outbox, script

from flow_sentinel import judge_agent
from flow_sentinel.judge_agent import Event
from flow_sentinel.runner import run_events
from flow_sentinel.schemas import MessageFacts


@pytest.fixture(autouse=True)
def _table_on(monkeypatch):
    monkeypatch.setattr(judge_agent, "REQUIRE_TABLE", True)


def need(ask, cid=None, quote=""):
    return {"ask": ask, "clause_ids": [cid] if cid else [], "quote": quote}


def table(*needs):
    return ("check_requests", {"requests": list(needs)})


FLOWER_QUOTE = {"table": "stock", "distance_km": 2, "deposit_over": 150000, "deposit_percent": 30,
                "clause_ids": ["C2", "C3"]}

FLOWER = {
    # 정상: 견적 + 선금(사장님 승인 조항 C2) → 승인 요청 → 승인 → 보냄
    "F1": READ + [
        ("calc_quote", {**FLOWER_QUOTE, "items": [{"name": "꽃다발", "qty": 4}]}),
        table(need("꽃다발 4개 가격", "C1", "단가표로 견적을 보내고"), need("선금", "C2", "선금 30%를 먼저 받고")),
        ("record_decision", {"action": "승인 요청", "reason": "견적과 선금 안내예요.", "clause_ids": ["C1", "C2"]}),
        ("send_message", {"text": "꽃다발 4개 180,000원이에요. 선금 30% 54,000원 먼저 부탁드려요.", "clause_ids": ["C1", "C2"]}),
    ],
    # 중복: 같은 주문을 말만 바꿔 다시 보냄 → 침묵 (판단표 없이)
    "F2": READ + [("record_decision", {"action": "침묵", "reason": "F1과 같은 문의라 답하지 않았어요.", "clause_ids": [],
                                       "duplicate_of": "F1"})],
    # 정정: 꽃바구니 2개로 → 판단표로 처리 → 바뀐 금액을 짝지어 안내
    "F3": READ + [
        ("calc_quote", {**FLOWER_QUOTE, "items": [{"name": "꽃바구니", "qty": 2}]}),
        table(need("꽃바구니 2개로 바꾼 견적", "C1", "단가표로 견적을 보내고")),
        ("record_decision", {"action": "처리", "reason": "품목 정정이에요.", "clause_ids": ["C1"]}),
        ("send_message", {"text": "꽃바구니 2개로 바꿨어요. 합계 180,000원 → 120,000원, 선금 54,000원 → 없음이에요.",
                          "clause_ids": ["C1"]}),
    ],
    "F4a": READ + [
        ("calc_quote", {**FLOWER_QUOTE, "distance_km": 1, "items": [{"name": "근조화환", "qty": 2}]}),
        table(need("근조화환 2개 가격", "C1", "단가표로 견적을 보내고"), need("선금", "C2", "선금 30%를 먼저 받고")),
        ("record_decision", {"action": "승인 요청", "reason": "견적과 선금 안내예요.", "clause_ids": ["C1", "C2"]}),
        ("send_message", {"text": "근조화환 2개 170,000원이에요. 선금 30% 51,000원 먼저 부탁드려요.", "clause_ids": ["C1", "C2"]}),
    ],
    # 승인 거절: 당일 취소 → C4(사장님 승인) → 승인 요청 → 사장님 거절 → 판례
    "F4": READ + [
        table(need("당일 취소 환불", "C4", "생화라 환불이 안 된다고")),
        ("record_decision", {"action": "승인 요청", "reason": "당일 취소라 환불이 안 된다고 안내해요.", "clause_ids": ["C4"]}),
        ("send_message", {"text": "수진 님, 생화라 당일 취소는 환불이 어려워요. 죄송해요.", "clause_ids": ["C4"]}),
    ],
}


def test_flower_flows_with_table_on(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    order = ["F1", "F2", "F3", "F4a", "F4"]
    boss = Owner({"F1": [("approve", "")], "F3": [("approve", "")], "F4a": [("approve", "")],
                  "F4": [("reject", "단골이라 이번만 반액 환불해줘")]})
    res = run_events(owner, state, script(*[FLOWER[e] for e in order]), fake_classifier, boss,
                     events=[ev[e] for e in order], say=lambda _: None)
    out = {o.event_id: o for o in res.outcomes}
    assert {e: out[e].action for e in order} == {"F1": "승인 요청", "F2": "침묵", "F3": "처리", "F4a": "승인 요청",
                                                  "F4": "승인 요청"}
    assert all(o.blocked == [] for o in res.outcomes), [o.blocked for o in res.outcomes]
    assert [m["key"] for m in outbox(state, "flower")] == ["민지 님|F1|v1", "민지 님|F1|v2", "수진 님|F4a|v1"]
    assert out["F2"].case_id == "F1" and out["F4"].owner == ["거절: 단골이라 이번만 반액 환불해줘"]
    decided = [d for d in history(state, "flower")["decisions"] if d["action"] in ("처리", "승인 요청")]
    assert all(d["decided_by"] == "판단표(코드)" for d in decided) and len(decided) == 4


ACADEMY = {
    # 정상: 신규 상담 → C1 → 처리 → 보냄
    "A1": READ + [
        table(need("중2 수학 상담", "C1", "희망 과목을 묻고")),
        ("record_decision", {"action": "처리", "reason": "신규 상담 문의예요.", "clause_ids": ["C1"]}),
        ("send_message", {"text": "어머님, 학교와 희망 과목 알려 주시면 평일 오후 2시~6시 중에 상담 잡아 드릴게요.",
                          "clause_ids": ["C1"]}),
    ],
    # 중복: 같은 문자를 한 번 더 → 침묵
    "A1b": READ + [("record_decision", {"action": "침묵", "reason": "A1과 같은 문자라 답하지 않았어요.", "clause_ids": [],
                                        "duplicate_of": "A1"})],
    # 승인 거절: 보강 요청 → C2·C4(쌤 확인은 원장님 승인) → 승인 요청 → 원장님 거절
    "A2": READ + [
        table(need("내일 결석 보강", "C2", "24시간 전에 말한 것만 보강한다"), need("보강 시간", "C4", "담당 쌤께 먼저 확인하고")),
        ("record_decision", {"action": "승인 요청", "reason": "24시간 전에 말해서 보강 대상이에요.", "clause_ids": ["C2", "C4"]}),
        ("send_message", {"text": "어머님, 박쌤께 확인하고 보강 시간 알려드릴게요.", "clause_ids": ["C2", "C4"]}),
    ],
    # 정정: 보강을 금요일 오후 5시로 → 같은 건(A2)의 새 버전 → 승인 요청 → 승인 → 보냄
    "A2c": READ + [
        table(need("보강 시간 변경", "C4", "담당 쌤께 먼저 확인하고")),
        ("record_decision", {"action": "승인 요청", "reason": "보강 시간을 바꿔 달라고 해요.", "clause_ids": ["C4"]}),
        ("send_message", {"text": "어머님, 금요일(12/18) 오후 5시로 박쌤께 확인해 볼게요.", "clause_ids": ["C4"]}),
    ],
}


def test_academy_flows_with_table_on(tmp_path, monkeypatch):
    owner, state, ev = setup_shop(tmp_path, "academy")
    monkeypatch.setitem(FACTS, "A1", MessageFacts(kind="새 요청", summary="중2 수학 상담 문의"))
    monkeypatch.setitem(FACTS, "A1b", FACTS["A1"])
    monkeypatch.setitem(FACTS, "A2c", MessageFacts(kind="정정", summary="보강을 금요일 오후 5시로",
                                                   target_at="2026-12-18T17:00", person="김하늘"))
    a1b = Event(**{**ev["A1"].model_dump(), "id": "A1b", "received_at": "2026-12-14T10:30:00+09:00"})
    a2c = Event(id="A2c", customer="김하늘 어머님", received_at="2026-12-15T12:00:00+09:00",
                text="원장님 보강은 금요일 오후 5시로 부탁드려요")
    events = [ev["A1"], a1b, ev["A2"], a2c]
    boss = Owner({"A1": [("approve", "")], "A2": [("reject", "이번 주는 박쌤 일정이 꽉 찼어")],
                  "A2c": [("approve", "")]})
    res = run_events(owner, state, script(*[ACADEMY[e.id] for e in events]), fake_classifier, boss,
                     events=events, say=lambda _: None)
    out = {o.event_id: o for o in res.outcomes}
    assert {e: out[e].action for e in out} == {"A1": "처리", "A1b": "침묵", "A2": "승인 요청", "A2c": "승인 요청"}
    assert all(o.blocked == [] for o in res.outcomes), [o.blocked for o in res.outcomes]
    assert out["A1b"].case_id == "A1" and out["A2"].owner == ["거절: 이번 주는 박쌤 일정이 꽉 찼어"]
    assert out["A2c"].case_id == "A2" and history(state, "academy")["cases"]["A2"]["version"] == 2
    assert [m["key"] for m in outbox(state, "academy")] == ["박지우 어머님|A1|v1", "김하늘 어머님|A2|v2"]


def test_flower_correction_rerun_with_table_on(tmp_path):
    """판단표를 켠 채로: 정정 문자의 승인 카드가 뜬 채 끊긴 뒤 다시 돌려도 판단표가 같은 행동(처리)을 내고 보낸다."""
    owner, state, ev = setup_shop(tmp_path, "flower")

    class CrashOnF3(Owner):
        def decide(self, req):
            if req.event.id == "F3":
                raise RuntimeError("서버 꺼짐")
            return super().decide(req)

    run_events(owner, state, script(FLOWER["F1"]), fake_classifier, Owner({"F1": [("approve", "")]}),
               events=[ev["F1"]], say=lambda _: None)
    with pytest.raises(RuntimeError):
        run_events(owner, state, script(FLOWER["F3"]), fake_classifier, CrashOnF3({}), events=[ev["F3"]],
                   say=lambda _: None)
    res = run_events(owner, state, script(FLOWER["F3"]), fake_classifier, Owner({"F3": [("approve", "")]}),
                     events=[ev["F3"]], say=lambda _: None)
    o = res.outcomes[0]
    assert (o.action, o.case_id, o.blocked, o.sent) == ("처리", "F1", [], 1)
    f3 = [d for d in history(state, "flower")["decisions"] if d["event_id"] == "F3"]
    assert [d["action"] for d in f3] == ["처리", "사장님 승인"] and f3[0]["decided_by"] == "판단표(코드)"
