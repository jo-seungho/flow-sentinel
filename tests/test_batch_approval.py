"""한 메시지에 쓰기 도구 둘(일정·장부 + 손님 답장)을 같이 올렸을 때 사장님 답이 카드마다 지켜지는가 (카드 26). Claude 호출 없음.

실제 시연(2026-12-18, 일정 직원 FS5)에서 AI 가 일정 반영(record_schedule)과 손님 답장(send_message)을 한 메시지에 같이 올렸다.
사장님이 일정은 승인하고 답장엔 답하지 않았더니(보류) 승인한 일정까지 반영되지 않았다. 기록엔 '사장님 승인'이 남았다.
여기서 고정하는 건
- 사장님이 승인한 것은 같은 묶음의 다른 카드를 보류·거절해도 반영된다,
- 같은 묶음에서 '취소'(이 건을 끝냄)가 나오면 취소가 이긴다: 승인한 것도 실행하지 않고 코드가 그 사실을 기록한다,
- 보류·거절·취소한 것은 나가지도 반영되지도 않는다,
- '사장님 승인' 기록이 남은 행동은 실행돼 있거나, 같은 멱등키로 '건 취소로 실행 안 함' 줄이 있다,
- 한 묶음 안에서는 일정·장부 카드를 답장 카드보다 먼저 보여 주고, 답은 AI 가 올린 원래 자리로 돌려준다,
- 답 파일·터미널·화면 세 창구에서 결과와 카드 순서가 같다.
"""

import json

import pytest
from conftest import call, scripted
from langchain_core.messages import AIMessage
from test_web import wait
from test_web_employees import team
from test_write_tools import (
    ADD, ADD_UP, BUY, EVENTS, READ, SHOP, SHOP_READ, Boss, classify, employee, history, precedents,
)

from flow_sentinel.runner import NOT_RUN_FOR_CANCEL, InteractiveApprover, ScriptedApprover, run_events
from flow_sentinel.shop_store import ShopStore

SEND = {"text": "12월 15일 오후 3시 상담 잡아 드렸어요.", "clause_ids": ["C4"]}
DECIDE = [("record_decision", {"action": "처리", "reason": "일정 등록 요청이에요", "clause_ids": ["C1", "C4"]})]
STEPS = READ + SHOP_READ + DECIDE
SCHED, MSG = ("record_schedule", ADD), ("send_message", SEND)


def together(*calls, start=100):
    """AI 가 도구 여럿을 한 메시지에 같이 부른다(deepagents 는 이걸 승인 대기 한 번에 카드 여러 장으로 멈춘다)."""
    return AIMessage(content="", tool_calls=[{"name": n, "args": a, "id": f"call-{start + i}"}
                                             for i, (n, a) in enumerate(calls)])


def model(steps, batch, after=()):
    """steps 를 하나씩 부르고, batch 를 한 메시지에 같이 부르고, after 를 하나씩 더 부른 뒤 끝낸다."""
    msgs = [call(n, a, i) for i, (n, a) in enumerate(steps)]
    msgs.append(together(*batch))
    msgs += [call(n, a, 200 + i) for i, (n, a) in enumerate(after)]
    msgs.append(AIMessage(content="끝"))
    return scripted(*msgs)


def go(owner, state, approver, batch, steps=STEPS, after=(), event="S1"):
    return run_events(owner, state, model(steps, batch, after), classify, approver, events=[EVENTS[event]],
                      say=lambda _: None).outcomes[0]


def sched_staff(tmp_path, oid="sched"):
    return employee(tmp_path, oid, ["record_schedule", "send_message"])


def outbox(state, oid):
    p = state / oid / "outbox.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def schedules(state):
    return ShopStore(state, SHOP).list_schedules(active_only=False)


def assert_approved_were_done(state, oid):
    """'사장님 승인' 줄마다 그 행동이 실행돼 있거나(실행 기록 sent 에 멱등키), 같은 멱등키로 '건 취소로 실행 안 함' 줄이
    있다(둘 중 하나만). 승인 기록만 남고 까닭 없이 실행 안 된 행동이 없다. 실행된 승인 줄을 돌려준다."""
    h = history(state, oid)
    undone = {d["action_key"] for d in h["decisions"] if d["action"] == NOT_RUN_FOR_CANCEL}
    done = []
    for d in (d for d in h["decisions"] if d["action"] == "사장님 승인"):
        key = d.get("send_key") or d.get("action_key")
        assert (key in h["sent"]) != (key in undone), d
        if key in h["sent"]:
            done.append(d)
    return done


def actions(state, oid):
    return [d["action"] for d in history(state, oid)["decisions"]
            if d["action"].startswith("사장님") or d["action"] == NOT_RUN_FOR_CANCEL]


# ---------------------------------------------------------------- 실제 시연 장면 (FS5): 일정 승인 + 답장 보류


def test_approved_schedule_is_saved_even_when_reply_is_held(tmp_path):
    owner, state = sched_staff(tmp_path)
    boss = Boss({"S1": [("approve", ""), ("hold", "답 파일에 답이 없음")]})
    # 보류 뒤에 AI 가 답장을 다시 올려도 코드가 막는다(사장님께 다시 묻지 않는다)
    out = go(owner, state, boss, [SCHED, MSG], after=[MSG])
    assert [r.tool_name for r in boss.seen] == ["record_schedule", "send_message"]
    assert [(x["title"], x["status"]) for x in schedules(state)] == [("상담", "확정")]  # 승인한 일정은 반영
    assert outbox(state, "sched") == [] and out.sent == 0  # 보류한 답장은 안 나감
    assert len(out.blocked) == 1 and "이미 보류" in out.blocked[0]  # 다시 올린 답장
    assert actions(state, "sched") == ["사장님 승인", "사장님 답 없음"]
    assert precedents_or_empty(state, "sched") == []  # 보류는 사람이 판정한 게 아니라 판례가 없다
    assert [a["tool_name"] for a in assert_approved_were_done(state, "sched")] == ["record_schedule"]
    assert [h["tool"] for h in ShopStore(state, SHOP).recent_handoffs()] == ["record_schedule"]


def precedents_or_empty(state, oid):
    return precedents(state, oid) if (state / oid / "precedents.json").exists() else []


def test_answer_file_without_reply_answer_saves_approved_schedule(tmp_path):
    """답 파일 창구(ScriptedApprover): 실제 시연과 같은 모양. 일정 답만 적고 답장 답은 없다."""
    owner, state = sched_staff(tmp_path)
    approver = ScriptedApprover({"approvals": {"S1": [{"decision": "approve"}]}}, say=lambda _: None)
    out = go(owner, state, approver, [SCHED, MSG])
    assert len(schedules(state)) == 1 and outbox(state, "sched") == [] and out.sent == 0
    assert out.owner == ["승인", "보류: 답 파일에 답이 없음"]
    assert_approved_were_done(state, "sched")


def test_approved_schedule_cancel_is_applied_when_reply_is_held(tmp_path):
    """FS6 모양: 이미 잡힌 일정을 취소(op cancel)하는 일정 승인 + 답장 보류 → 일정표에서 빠진다."""
    owner, state = sched_staff(tmp_path)
    ShopStore(state, SHOP).add_schedule(title="상담", scheduled_at="2026-12-15T15:00", customer="민지 님")
    cancel = {**ADD, "op": "cancel", "clause_ids": ["C2"], "schedule_id": "S1"}
    steps = READ + SHOP_READ + [("record_decision", {"action": "승인 요청", "reason": "일정 취소라 여쭤봐요",
                                                     "clause_ids": ["C2", "C4"]})]
    boss = Boss({"S1": [("approve", ""), ("hold", "답 파일에 답이 없음")]})
    go(owner, state, boss, [("record_schedule", cancel), MSG], steps=steps)
    assert [(x["id"], x["status"]) for x in schedules(state)] == [("S1", "취소")]
    assert outbox(state, "sched") == []
    assert_approved_were_done(state, "sched")


def test_approved_ledger_is_saved_even_when_reply_is_held(tmp_path):
    owner, state = employee(tmp_path, "led", ["record_ledger", "send_message"])
    steps = READ + SHOP_READ + ADD_UP + [("record_decision", {"action": "승인 요청", "reason": "10만 원 넘는 매입이라 여쭤봐요",
                                                              "clause_ids": ["C3", "C4"]})]
    reply = {"text": "영수증 잘 받았어요.", "clause_ids": ["C4"]}
    boss = Boss({"L1": [("approve", ""), ("hold", "답 파일에 답이 없음")]})
    out = go(owner, state, boss, [("record_ledger", BUY), ("send_message", reply)], steps=steps, event="L1")
    assert [(x["entry_type"], x["amount"]) for x in ShopStore(state, SHOP).list_ledger()] == [("매입", 125000)]
    assert outbox(state, "led") == [] and out.sent == 0
    assert_approved_were_done(state, "led")


# ---------------------------------------------------------------- 요청문의 다섯 경우 (+ 취소, 순서 바꿈)


NOT_RUN = NOT_RUN_FOR_CANCEL


@pytest.mark.parametrize("batch, answers, n_sched, n_sent, seen, acts", [
    # 1. 일정 승인, 답장 보류 → 일정만 반영
    ([SCHED, MSG], [("approve", ""), ("hold", "답 파일에 답이 없음")], 1, 0, 2, ["사장님 승인", "사장님 답 없음"]),
    # 1'. AI 가 답장을 먼저 올려도 일정 카드가 먼저 뜬다. 답은 원래 자리로 돌아가서 승인한 일정만 실행된다
    ([MSG, SCHED], [("approve", ""), ("hold", "답 파일에 답이 없음")], 1, 0, 2, ["사장님 승인", "사장님 답 없음"]),
    # 2. 일정 승인, 답장 거절 → 일정만 반영, 답장 거절은 판례
    ([SCHED, MSG], [("approve", ""), ("reject", "문자는 내가 직접 할게")], 1, 0, 2, ["사장님 승인", "사장님 거절"]),
    # 3. 일정 거절 → 일정 반영 안 됨. 같은 묶음의 답장은 사장님께 보이지도 않고 코드가 막는다
    ([SCHED, MSG], [("reject", "그 시간은 꽉 찼어요")], 0, 0, 1, ["사장님 거절"]),
    # 3'. 답장이 먼저 올라와도 일정 카드가 먼저 뜬다 → 일정 거절이면 답장은 코드가 막아 "일정표에 올렸어요"가 안 나간다
    ([MSG, SCHED], [("reject", "그 시간은 꽉 찼어요")], 0, 0, 1, ["사장님 거절"]),
    # 4. 둘 다 보류(첫 카드 보류 → 둘째는 코드가 막음) → 아무것도 안 됨
    ([SCHED, MSG], [("hold", "답 파일에 답이 없음")], 0, 0, 1, ["사장님 답 없음"]),
    # 5. 둘 다 승인 → 둘 다 실행 (순서가 반대여도 같다)
    ([SCHED, MSG], [("approve", ""), ("approve", "")], 1, 1, 2, ["사장님 승인", "사장님 승인"]),
    ([MSG, SCHED], [("approve", ""), ("approve", "")], 1, 1, 2, ["사장님 승인", "사장님 승인"]),
    # 6. 일정 승인, 답장 취소 → 취소가 이긴다: 일정도 반영 안 됨, 코드가 '건 취소로 실행 안 함'을 남긴다
    ([SCHED, MSG], [("approve", ""), ("cancel", "손님과 통화로 끝냈어요")], 0, 0, 2, ["사장님 승인", "사장님 취소", NOT_RUN]),
    # 6'. 답장이 먼저 올라와도 일정 카드가 먼저 뜬다 → 일정 취소면 답장은 코드가 막아 안 나간다
    ([MSG, SCHED], [("cancel", "손님과 통화로 끝냈어요")], 0, 0, 1, ["사장님 취소"]),
])
def test_each_card_answer_is_kept(tmp_path, batch, answers, n_sched, n_sent, seen, acts):
    owner, state = sched_staff(tmp_path)
    boss = Boss({"S1": answers})
    out = go(owner, state, boss, batch)
    assert [r.tool_name for r in boss.seen] == ["record_schedule", "send_message"][:seen]  # 일정 카드가 늘 먼저
    assert len(schedules(state)) == n_sched and len(outbox(state, "sched")) == n_sent == out.sent
    assert actions(state, "sched") == acts
    # 승인 기록이 남은 것은 실행돼 있거나 건 취소 줄이 있고, 실행된 것은 전부 승인 기록이 있다
    done = assert_approved_were_done(state, "sched")
    assert len(done) == n_sched + n_sent == len(history(state, "sched")["sent"])
    if "cancel" in [a for a, _ in answers]:
        assert history(state, "sched")["cases"]["S1"]["status"] == "취소"


def test_cancel_wins_record_and_no_retry(tmp_path):
    """일정 승인 + 답장 취소: 승인 줄은 그대로 두고, 같은 멱등키로 코드가 '건 취소로 실행 안 함' 줄을 남긴다.
    그 뒤에 AI 가 같은 일정을 다시 올려도 코드가 막는다(사장님께 다시 묻지 않는다)."""
    owner, state = sched_staff(tmp_path)
    boss = Boss({"S1": [("approve", ""), ("cancel", "손님과 통화로 끝냈어요")]})
    out = go(owner, state, boss, [SCHED, MSG], after=[SCHED, MSG])
    assert len(boss.seen) == 2 and schedules(state) == [] and outbox(state, "sched") == []
    assert len(out.blocked) == 2 and all("이미 취소" in b for b in out.blocked)
    decs = history(state, "sched")["decisions"]
    ok = next(d for d in decs if d["action"] == "사장님 승인")
    [undo] = [d for d in decs if d["action"] == NOT_RUN]
    assert undo["action_key"] == ok["action_key"] and undo["tool_name"] == "record_schedule"
    assert undo["summary"] == ok["summary"] and undo["ended_by"] == "코드" and undo["case_id"] == "S1"
    assert out.owner[:2] == ["승인", "취소: 손님과 통화로 끝냈어요"] and out.owner[-1].startswith(NOT_RUN)
    assert history(state, "sched")["sent"] == [] and ShopStore(state, SHOP).recent_handoffs() == []


# ---------------------------------------------------------------- 승인 안 한 것은 도구 본문도 안 돈다


@pytest.mark.parametrize("stop", ["보류", "거절", "취소"])
def test_unapproved_write_body_still_refuses_after_owner_stop(tmp_path, stop):
    """승인한 행동만 '같은 묶음의 멈춤'을 비켜 간다. 다른 행동이 승인됐다고 승인 안 한 행동이 실행되지 않는다."""
    from flow_sentinel.judge_agent import make_tools, new_session
    owner, state = sched_staff(tmp_path)
    s = new_session(owner, state, classify, EVENTS["S1"])
    tools = {t.name: t for t in make_tools(s)}
    for name, args in STEPS:
        tools[name].invoke(args)
    s.owner_approved.add(s.action_key("send_message", SEND))  # 답장만 승인
    s.owner_stopped = stop
    if stop == "취소":
        s.history.set_status("S1", "취소")
    out = tools["record_schedule"].invoke(ADD)
    assert out.startswith("거부") and "사장님 승인 기록이 없어요" in out and schedules(state) == []
    # 승인 화면 앞 검사(check_approval=False)는 승인 여부와 상관없이 멈춤·건 취소로 막는다
    s.owner_approved.add(s.action_key("record_schedule", ADD))
    assert any("이미" in p for p in s.action_problems("record_schedule", ADD, check_approval=False))
    if stop == "취소":  # 취소는 승인한 행동도 실행 단계에서 막는다(취소가 이긴다. 보류·거절만 비켜 간다)
        assert tools["record_schedule"].invoke(ADD).startswith("거부") and schedules(state) == []


# ---------------------------------------------------------------- 터미널 창구 (InteractiveApprover)


@pytest.mark.parametrize("batch, keys, n_sched, n_sent", [
    ([SCHED, MSG], ["y", "n", "문자는 내가 직접 할게", "", ""], 1, 0),  # 일정 승인, 답장 거절 → 이번만(Enter), 배운 것 그대로(Enter)
    ([SCHED, MSG], ["y", "c", "손님과 통화로 끝냈어요", "", ""], 0, 0),  # 일정 승인, 답장 취소 → 취소가 이긴다
    ([SCHED, MSG], ["y", "y"], 1, 1),  # 둘 다 승인
    ([SCHED, MSG], ["n", "그 시간은 꽉 찼어요", "", ""], 0, 0),  # 일정 거절 → 답장은 코드가 막는다
    ([MSG, SCHED], ["n", "그 시간은 꽉 찼어요", "", ""], 0, 0),  # 답장이 먼저 올라와도 첫 카드는 일정
    ([MSG, SCHED], ["y", "n", "문자는 내가 직접 할게", "", ""], 1, 0),  # 첫 'y'는 일정, 'n'은 답장
])
def test_terminal_owner_gets_same_result(tmp_path, batch, keys, n_sched, n_sent):
    owner, state = sched_staff(tmp_path)
    feed = iter(keys)
    screens = []
    say = screens.append
    out = go(owner, state, InteractiveApprover(ask=lambda _: next(feed), say=say), batch)
    assert next(feed, None) is None  # 준비한 입력을 다 썼다(더 묻지 않았다)
    first = next(x for x in screens if "승인 화면" in x)
    assert "스케줄 반영 내용" in first  # 첫 승인 화면은 일정
    assert len(schedules(state)) == n_sched and len(outbox(state, "sched")) == n_sent == out.sent
    assert_approved_were_done(state, "sched")


def test_answer_file_pairs_by_shown_order(tmp_path):
    """답 파일은 한 메시지의 답 목록을 카드가 뜬 순서대로 꺼낸다(내용으로 짝짓지 않는다).
    카드는 늘 일정·장부가 먼저라, AI 가 답장을 먼저 올려도 첫 답은 일정 카드에 간다."""
    owner, state = sched_staff(tmp_path)
    approver = ScriptedApprover({"approvals": {"S1": [{"decision": "approve"}]}}, say=lambda _: None)
    out = go(owner, state, approver, [MSG, SCHED])
    assert len(schedules(state)) == 1 and outbox(state, "sched") == [] and out.sent == 0
    assert out.owner == ["승인", "보류: 답 파일에 답이 없음"]
    assert_approved_were_done(state, "sched")


# ---------------------------------------------------------------- 화면 창구 (WebOwner, /api/answer)


BATCH_RUN = [READ + SHOP_READ + DECIDE, [SCHED, MSG]]


@pytest.mark.parametrize("batch, second, n_sent", [
    ([SCHED, MSG], {"decision": "reject", "reason": "문자는 내가 직접 할게"}, 0),
    ([SCHED, MSG], {"decision": "approve"}, 1),
    ([MSG, SCHED], {"decision": "approve"}, 1),  # 답장이 먼저 올라와도 화면의 첫 카드는 일정
])
def test_screen_owner_gets_same_result(tmp_path, batch, second, n_sent):
    app = team(tmp_path, model(BATCH_RUN[0], batch))
    state = tmp_path / "state"
    app.next_event("b_sched")
    s = wait(app, "b_sched")
    assert s["pending"]["tool_name"] == "record_schedule"
    app.answer("b_sched", {"id": s["pending"]["id"], "decision": "approve"})
    s = wait(app, "b_sched")
    assert s["pending"]["tool_name"] == "send_message"
    app.answer("b_sched", {"id": s["pending"]["id"], **second})
    s = wait(app, "b_sched")
    if s["pending"]:  # 거절이면 '어디까지 적용할까요?' 카드 → 이번만
        assert s["pending"]["kind"] == "promote"
        app.answer("b_sched", {"id": s["pending"]["id"], "yes": False})
        s = wait(app, "b_sched")
    assert not s["busy"] and s["error"] is None
    assert [(x["title"], x["status"]) for x in s["shared"]["schedules"]] == [("상담", "확정")]
    assert len(outbox(state, "b_sched")) == n_sent
    ev = s["events"][-1]
    assert [a["tool_name"] for a in ev["executed_actions"]] == ["record_schedule"] + ["send_message"] * n_sent
    assert s["metrics"]["unauthorized_actions"] == 0
    assert_approved_were_done(state, "b_sched")
