"""카드 35 후속: 목록 딱지는 지금 상태, AI 가 물었던 문자 찾기, 요청 상세의 사장님 결정, 한국 시각, 나간 것 내역."""

import json

from judge_fixtures import fake_classifier, setup_shop

from flow_sentinel.history import HistoryStore, PrecedentStore
from flow_sentinel.storage import PlanStore
from flow_sentinel.web import WebApp, event_status, kst_iso, owner_actions

SENT = [{"tool_name": "send_message", "summary": "보냈어요", "payload": {}}]


def st(decisions, executed=(), pending=None, *, running=False, card_up=False, eid="F1"):
    return event_status(eid, decisions, list(executed), pending or {}, running=running, card_up=card_up)


def d(action, **kw):
    return {"event_id": "F1", "action": action, **kw}


# ---------------------------------------------------------------- 지금 상태를 가르는 표


def test_status_follows_what_happened_not_the_first_judgment():
    ask = [d("승인 요청")]
    assert st(ask, running=True)["key"] == "running"
    assert st(ask, card_up=True) == {"key": "waiting", "text": "사장님 답 기다림", "asked": False}
    assert st(ask + [d("사장님 승인")], SENT) == {"key": "done", "text": "승인해서 보냄", "asked": False}
    rej = st(ask + [d("사장님 거절", reason="안 돼", precedent_ids=["P1"])])
    assert rej == {"key": "stopped", "text": "사장님이 안 보내기로 함", "asked": False}
    assert st(ask + [d("사장님 거절", tool_name="record_schedule")])["text"] == "사장님이 안 하기로 함"
    assert st(ask + [d("사장님 취소")])["text"] == "사장님이 이 문자 일을 끝냄"
    assert st([d("침묵")])["text"] == "답 안 함"
    assert st([d("처리")])["text"] == "할 일 없이 끝남"
    # 사장님 결정 기록이 없는 승인 요청은 '기다리는 중'이라고 지어내지 않고 비워 둔다
    assert st(ask) == {"key": "unknown", "text": "", "asked": False}
    # 일정·장부를 승인해서 한 일
    sched = [{"tool_name": "record_schedule"}, {"tool_name": "record_ledger"}]
    assert st(ask, sched)["text"] == "승인해서 일정에 넣음 · 승인해서 장부에 적음"


def test_asked_messages_can_be_found_even_after_the_answer():
    answered = [d("물음"), d("사장님 답", reason="반액", precedent_ids=["P1"]), d("침묵")]
    assert st(answered) == {"key": "answered", "text": "사장님이 답함", "asked": True}
    # 답한 뒤 이어 쓴 초안을 승인해 보냈으면 결과는 '보냄', 물었던 표시는 남는다
    assert st(answered[:2] + [d("승인 요청"), d("사장님 승인")], SENT) == {"key": "done", "text": "승인해서 보냄", "asked": True}
    # '나중에 볼게요': 진행 예정이 사장님 답을 기다리는 중이면 기다림
    waiting = {"F1": {"status": HistoryStore.WAITING, "events": ["F1"]}}
    assert st([d("물음")], pending=waiting) == {"key": "waiting", "text": "사장님 답 기다림", "asked": True}
    assert st([d("물음"), d("사장님 답 없음")])["key"] == "held"


def test_owner_actions_in_order():
    decisions = [d("물음"), d("사장님 답", reason="반액", precedent_ids=["P3"]), d("승인 요청"),
                 d("사장님 승인", tool_name="send_message", summary="x"),
                 {"event_id": "F2", "action": "사장님 거절", "reason": "다른 문자"}]
    assert owner_actions(decisions, "F1") == [
        {"action": "답", "reason": "반액", "tool_name": "send_message", "precedent_ids": ["P3"]},
        {"action": "승인", "reason": "", "tool_name": "send_message", "precedent_ids": []},
    ]


def test_korean_time_for_saved_times():
    assert kst_iso("2026-12-18T04:18:00+00:00") == "2026-12-18T13:18:00+09:00"
    assert kst_iso("2026-12-15T15:00") == "2026-12-15T15:00"  # 시간대 없는 글(일정 시각)은 적힌 그대로
    assert kst_iso(None) is None and kst_iso("어제") == "어제"


# ---------------------------------------------------------------- 화면 상태 (판단 기록에서 코드가 읽는다)


def test_screen_state_has_status_owner_actions_and_breakdown(tmp_path):
    _, state, _ = setup_shop(tmp_path, "flower")
    h = HistoryStore(state, "flower")
    pid = PrecedentStore(state, "flower").add(customer="수진 님", case_id="F4", situation="고객: 환불돼요?",
                                              decision="거절", reason="단골이라 반액")
    for rec in [{"event_id": "F1", "customer": "민지 님", "action": "승인 요청", "reason": "견적", "clause_ids": ["C1"]},
                {"event_id": "F1", "customer": "민지 님", "action": "사장님 승인", "send_key": "k1", "reason": ""},
                {"event_id": "F4", "customer": "수진 님", "action": "승인 요청", "reason": "환불 불가"},
                {"event_id": "F4", "customer": "수진 님", "action": "사장님 거절", "reason": "단골이라 반액",
                 "precedent_ids": [pid], "draft": "안 돼요"}]:
        h.add_decision(rec)
    h.mark_sent("k1")
    for eid in ("F1", "F4"):
        h.mark_processed(eid)
    (state / "flower" / "outbox.jsonl").write_text(json.dumps({"key": "k1", "to": "민지 님", "text": "4만원대예요"},
                                                              ensure_ascii=False) + "\n", encoding="utf-8")
    s = WebApp(tmp_path, lambda: None, lambda m: fake_classifier, owner_ids=["flower"]).state("flower")
    ev = {e["id"]: e for e in s["events"]}
    assert ev["F1"]["status"]["text"] == "승인해서 보냄" and ev["F1"]["decision"]["action"] == "승인 요청"
    assert ev["F4"]["status"]["text"] == "사장님이 안 보내기로 함"
    assert ev["F4"]["owner_actions"] == [{"action": "거절", "reason": "단골이라 반액", "tool_name": "send_message",
                                          "precedent_ids": [pid]}]
    assert s["executed_breakdown"] == {"send_message": 1, "record_schedule": 0, "record_ledger": 0}
    assert s["labels"][pid] == "1번 결정"
    saved = PlanStore(state, "flower").versions()[0]["saved_at"]
    assert s["plan_history"][0]["saved_at_kst"] == kst_iso(saved) and s["plan_history"][0]["saved_at_kst"].endswith("+09:00")
