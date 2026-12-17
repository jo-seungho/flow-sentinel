"""웹 API 계약 확장 (설계서 PR 4): 한 가게의 AI 직원 여럿, 가게 공유 기록, 숫자판(metrics). Claude 호출 없음.

업종 없는 가게(shop1, shop2)를 임시 폴더에 만들고, 가짜 모델로 진짜 deepagents 멈춤·재개를 돌린다.
화면 대신 테스트가 /api/state 응답(app.state)을 읽고 카드(pending)에 버튼 답을 넣는다.
여기서 고정하는 건
- 예전 키는 이름·모양 그대로고, 새 키(shops_grouped, shared, metrics, executed_actions, pending.tool_name·payload)는
  설계서 7절과 칸 이름까지 같다,
- 같은 가게 직원은 같은 공유 기록을 보고, 다른 가게 기록은 안 보인다,
- 일정·장부 승인 카드도 문자와 같은 길(승인·거절·취소)로 돈다,
- 숫자판의 숫자는 전부 코드가 기록을 세어 낸다(승인 없이 실행된 행동 수도 실제로 센다),
- 새 직원 뽑기(POST /api/shops)는 예전 요청 그대로 돌고, 새 칸은 허용된 값만 받는다.
"""

import copy
import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest
from test_run import script
from test_web import wait
from test_web_input import PLAN_STEPS, PROCEDURE, approve_plan
from test_write_tools import (
    ADD, ADD_UP, BUY, EVENTS, LEDGER_DECIDE, PLAN, READ, SCHED_DECIDE, SHOP, SHOP_READ, classify,
)

from flow_sentinel.history import HistoryStore
from flow_sentinel.shop_store import ShopStore
from flow_sentinel.storage import PlanStore, load_owner
from flow_sentinel.web import LIMITS, UserError, WebApp, make_handler

SHOP_NAMES = {SHOP: "동네 가게", "shop2": "옆 가게"}
OLD_KEYS = {"shops", "owner", "procedure", "plan", "plan_versions", "plan_log", "plan_running", "events", "waiting",
            "waiting_direct", "has_prepared", "labels", "precedents", "pending", "busy", "error"}
EMPLOYEE_KEYS = {"id", "name", "role", "capabilities", "plan_version", "stale", "event_count", "pending_count", "busy"}
METRIC_KEYS = {"unauthorized_actions", "processed_count", "blocked_count", "precedent_count", "promoted_count",
               "workflow_stage"}


def staff(tmp_path, oid, caps, shop=SHOP, events=(), plan=True):
    """AI 직원 하나를 임시 폴더에 만든다. 받을 입력(events)을 넣고, plan 이면 계획서 1안을 승인 상태로 둔다."""
    d = tmp_path / "data" / "owners" / oid
    (d / "events").mkdir(parents=True)
    meta = {"name": f"{oid} 직원", "shop_id": shop, "shop_name": SHOP_NAMES[shop], "role": f"{oid} 역할",
            "capabilities": caps, "user": {"대상": "사장님"}}
    (d / "owner.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    (d / "procedure.md").write_text("일정은 한 시간에 2건까지. 변경·취소와 10만 원 넘는 매입은 사장님 승인.\n", encoding="utf-8")
    (d / "price.json").write_text(json.dumps({"items": [{"name": "기본 상담", "unit_price": 30000, "stock": 5}]},
                                             ensure_ascii=False), encoding="utf-8")
    for e in events:
        (d / "events" / f"{e}.json").write_text(json.dumps(EVENTS[e].model_dump(), ensure_ascii=False), encoding="utf-8")
    if plan:
        PlanStore(tmp_path / "state", oid).save(PLAN, status="approved",
                                                procedure_hash=load_owner(tmp_path / "data", oid).current_hash())


def team(tmp_path, model):
    """shop1 에 직원 셋(문자 전용, 일정+문자, 장부 전용), shop2 에 문자 직원 하나."""
    staff(tmp_path, "a_msg", ["send_message"])
    staff(tmp_path, "b_sched", ["record_schedule", "send_message"], events=("S1",))
    staff(tmp_path, "c_led", ["record_ledger"], events=("L1",))
    staff(tmp_path, "z_other", ["send_message"], shop="shop2")
    return WebApp(tmp_path, lambda: model, lambda m: classify)


def employee_row(s, oid):
    return next(e for g in s["shops_grouped"] for e in g["employees"] if e["id"] == oid)


SCHED_RUN = READ + SHOP_READ + SCHED_DECIDE + [("record_schedule", ADD)]
LEDGER_RUN = READ + SHOP_READ + ADD_UP + LEDGER_DECIDE + [("record_ledger", BUY)]


# ---------------------------------------------------------------- 예전 키 · 새 키


def test_old_keys_stay_and_new_keys_follow_the_contract(tmp_path):
    app = team(tmp_path, script())
    s = app.state("b_sched")
    assert OLD_KEYS <= set(s) and {"shops_grouped", "shared", "metrics"} <= set(s)
    assert s["shops"][0] == {"id": "a_msg", "name": "a_msg 직원"}  # 예전 모양 그대로
    assert s["owner"] == {"id": "b_sched", "name": "b_sched 직원", "profile": {"대상": "사장님"}, "shop_id": SHOP,
                          "shop_name": "동네 가게", "role": "b_sched 역할",
                          "capabilities": ["record_schedule", "send_message"]}
    assert set(s["shared"]) == {"shop_id", "schedules", "ledger", "handoffs"}
    assert set(s["shared"]["ledger"]) == {"items", "summary"}
    assert set(s["metrics"]) == METRIC_KEYS
    assert s["metrics"] == {"unauthorized_actions": 0, "processed_count": 0, "blocked_count": 0, "precedent_count": 0,
                            "promoted_count": 0, "workflow_stage": 2}


def test_repo_style_single_shop_still_reads(tmp_path):
    from judge_fixtures import setup_shop
    setup_shop(tmp_path, "flower")
    s = WebApp(tmp_path, lambda: None, lambda m: None, owner_ids=["flower"]).state("flower")
    assert OLD_KEYS <= set(s)
    assert (s["owner"]["shop_id"], s["owner"]["shop_name"], s["owner"]["capabilities"]) == ("flower", "동네 꽃집",
                                                                                           ["send_message"])
    [g] = s["shops_grouped"]
    assert (g["shop_id"], g["shop_name"], [e["id"] for e in g["employees"]]) == ("flower", "동네 꽃집", ["flower"])
    assert s["shared"] == {"shop_id": "flower", "schedules": [], "handoffs": [],
                           "ledger": {"items": [], "summary": {"매출": 0, "매입": 0, "환불": 0, "순합계": 0, "건수": 0}}}


# ---------------------------------------------------------------- 가게별 묶음 · 공유 기록


def test_three_employees_one_shop_share_records_other_shop_does_not(tmp_path):
    app = team(tmp_path, script())
    store = ShopStore(tmp_path / "state", SHOP)
    store.add_schedule(title="상담", scheduled_at="2026-12-15T15:00", customer="민지 님")
    store.add_ledger(entry_type="매출", amount=30000, counterparty="민지 님", occurred_at="2026-12-15", summary="상담")
    store.add_handoff({"from_employee": "a_msg", "tool": "send_message", "summary": "접수했어요"})

    s = app.state("a_msg")
    assert [(g["shop_id"], g["shop_name"], [e["id"] for e in g["employees"]]) for g in s["shops_grouped"]] == [
        (SHOP, "동네 가게", ["a_msg", "b_sched", "c_led"]), ("shop2", "옆 가게", ["z_other"])]
    for g in s["shops_grouped"]:
        for e in g["employees"]:
            assert set(e) == EMPLOYEE_KEYS
    assert employee_row(s, "c_led") == {"id": "c_led", "name": "c_led 직원", "role": "c_led 역할",
                                        "capabilities": ["record_ledger"], "plan_version": 1, "stale": False,
                                        "event_count": 0, "pending_count": 0, "busy": False}

    shared = [app.state(oid)["shared"] for oid in ("a_msg", "b_sched", "c_led")]
    assert shared[0] == shared[1] == shared[2]
    assert [x["id"] for x in shared[0]["schedules"]] == ["S1"] and [x["id"] for x in shared[0]["ledger"]["items"]] == ["L1"]
    assert shared[0]["ledger"]["summary"] == store.ledger_summary() and [h["id"] for h in shared[0]["handoffs"]] == ["H1"]
    other = app.state("z_other")["shared"]
    assert other["shop_id"] == "shop2" and other["schedules"] == [] and other["ledger"]["items"] == []
    assert other["handoffs"] == []


def test_handoffs_are_the_latest_twenty(tmp_path):
    app = team(tmp_path, script())
    store = ShopStore(tmp_path / "state", SHOP)
    for i in range(25):
        store.add_handoff({"from_employee": "a_msg", "summary": f"{i}"})
    got = app.state("a_msg")["shared"]["handoffs"]
    assert [h["id"] for h in got] == [f"H{i}" for i in range(6, 26)]


# ---------------------------------------------------------------- 일정·장부 승인 카드


def test_schedule_and_ledger_approved_on_screen(tmp_path):
    app = team(tmp_path, script(SCHED_RUN, LEDGER_RUN))
    state = tmp_path / "state"

    # 일정: 승인 카드에 도구 이름과 도구 인자 원본이 그대로 내려온다
    app.next_event("b_sched")
    s = wait(app, "b_sched")
    card = s["pending"]
    assert card["kind"] == "send" and card["tool_name"] == "record_schedule" and card["payload"] == ADD
    assert card["draft"].startswith("일정 추가:")  # 예전 칸(draft)은 사람이 읽는 한 줄 그대로
    row = employee_row(app.state("a_msg"), "b_sched")
    assert (row["pending_count"], row["busy"]) == (1, True)  # 다른 직원 화면에서도 '답 기다림'이 보인다
    app.answer("b_sched", {"id": card["id"], "decision": "approve"})
    s = wait(app, "b_sched")
    ev = s["events"][-1]
    assert ev["id"] == "S1" and ev["sent"] == []  # 문자는 안 보냈다
    assert ev["executed_actions"] == [{"tool_name": "record_schedule", "summary": card["draft"], "payload": ADD}]
    assert [(x["id"], x["scheduled_at"], x["status"]) for x in s["shared"]["schedules"]] == [
        ("S1", "2026-12-15T15:00", "확정")]
    assert s["metrics"]["processed_count"] == 1 and s["metrics"]["unauthorized_actions"] == 0

    # 장부: 합계는 ShopStore 가 낸 값 그대로
    app.next_event("c_led")
    s = wait(app, "c_led")
    card = s["pending"]
    assert card["tool_name"] == "record_ledger" and card["payload"] == BUY
    app.answer("c_led", {"id": card["id"], "decision": "approve"})
    s = wait(app, "c_led")
    assert s["events"][-1]["executed_actions"] == [{"tool_name": "record_ledger", "summary": card["draft"], "payload": BUY}]
    assert s["shared"]["ledger"]["summary"] == ShopStore(state, SHOP).ledger_summary() == {
        "매출": 0, "매입": 125000, "환불": 0, "순합계": -125000, "건수": 1}
    assert [h["tool"] for h in s["shared"]["handoffs"]] == ["record_schedule", "record_ledger"]

    # 같은 가게 직원 셋이 같은 기록을 본다, 승인 없이 실행된 행동은 없다
    shared = [app.state(oid)["shared"] for oid in ("a_msg", "b_sched", "c_led")]
    assert shared[0] == shared[1] == shared[2]
    assert all(app.state(oid)["metrics"]["unauthorized_actions"] == 0 for oid in ("a_msg", "b_sched", "c_led"))
    assert app.state("z_other")["shared"]["schedules"] == []
    assert s["error"] is None


@pytest.mark.parametrize("answer, word", [("reject", "거절"), ("cancel", "취소")])
def test_schedule_card_reject_and_cancel_take_the_message_path(tmp_path, answer, word):
    app = team(tmp_path, script(SCHED_RUN))
    app.next_event("b_sched")
    card = wait(app, "b_sched")["pending"]
    assert card["tool_name"] == "record_schedule"
    with pytest.raises(UserError):  # 이유 없는 거절·취소는 문자 카드처럼 안 받는다
        app.answer("b_sched", {"id": card["id"], "decision": answer, "reason": " "})
    app.answer("b_sched", {"id": card["id"], "decision": answer, "reason": "그 시간은 꽉 찼어요"})
    s = wait(app, "b_sched")
    assert s["pending"]["kind"] == "promote"  # 문자처럼 "규칙으로 넣을까요?"까지 묻는다
    app.answer("b_sched", {"id": s["pending"]["id"], "yes": False})
    s = wait(app, "b_sched")
    ev = s["events"][-1]
    assert ev["executed_actions"] == [] and ev["outcome"]["owner"] == [f"{word}: 그 시간은 꽉 찼어요"]
    assert s["shared"]["schedules"] == [] and [p["decision"] for p in s["precedents"]] == [word]
    assert s["metrics"]["precedent_count"] == 1 and s["metrics"]["unauthorized_actions"] == 0


# ---------------------------------------------------------------- 숫자판 (metrics)


def test_blocked_count_counts_code_refusals(tmp_path):
    bad = {**ADD, "op": "update", "clause_ids": ["C2"], "schedule_id": "S9"}  # 없는 일정 번호
    app = team(tmp_path, script(READ + SHOP_READ + SCHED_DECIDE + [("record_schedule", bad)]))
    assert app.state("b_sched")["metrics"]["blocked_count"] == 0
    app.next_event("b_sched")
    s = wait(app, "b_sched")
    assert s["pending"] is None  # 사장님께 보여주지도 않았다
    assert s["metrics"]["blocked_count"] == 1 and s["events"][-1]["executed_actions"] == []
    assert s["metrics"]["unauthorized_actions"] == 0


def test_workflow_stage_goes_one_to_four(tmp_path):
    rule = {"id": "C5", "when": "한 시간에 2건이 찼을 때", "then": "1시간 뒤로 안내한다", "owner_approval": True,
            "source": "판례"}
    new_plan = copy.deepcopy(PLAN)
    new_plan["clauses"].append(rule)
    promote = [("read_approved_plan", {}), ("read_precedent", {}), ("submit_plan", {"plan": new_plan})]
    staff(tmp_path, "b_sched", ["record_schedule", "send_message"], events=("S1",), plan=False)
    app = WebApp(tmp_path, lambda: script(SCHED_RUN, promote), lambda m: classify)
    stage = lambda: app.state("b_sched")["metrics"]["workflow_stage"]  # noqa: E731

    assert stage() == 1  # 승인된 계획서 없음
    owner = app.shop("b_sched").owner
    PlanStore(tmp_path / "state", "b_sched").save(PLAN, status="approved", procedure_hash=owner.current_hash())
    assert stage() == 2  # 계획서 승인, 받은 입력 없음

    app.next_event("b_sched")
    card = wait(app, "b_sched")["pending"]
    assert stage() == 3  # 입력 1건 처리 중, 규칙 승격 없음
    app.answer("b_sched", {"id": card["id"], "decision": "reject", "reason": "꽉 찼으면 다음부터 1시간 뒤로 잡아"})
    s = wait(app, "b_sched")
    app.answer("b_sched", {"id": s["pending"]["id"], "yes": True})
    s = wait(app, "b_sched")
    assert s["pending"]["kind"] == "promotion" and s["metrics"]["workflow_stage"] == 3
    app.answer("b_sched", {"id": s["pending"]["id"], "decision": "approve"})
    s = wait(app, "b_sched")
    m = s["metrics"]
    assert (m["workflow_stage"], m["promoted_count"], m["precedent_count"], m["processed_count"]) == (4, 1, 1, 1)
    assert employee_row(s, "b_sched")["plan_version"] == 2

    app.edit_procedure("b_sched", {"procedure": "바뀐 문장"})  # 사장님 문장이 바뀌면 계획서가 낡아 다시 1
    assert stage() == 1 and employee_row(app.state("b_sched"), "b_sched")["stale"] is True


def test_unauthorized_actions_are_counted_not_written_as_zero(tmp_path):
    app = team(tmp_path, script())
    state = tmp_path / "state"
    count = lambda oid: app.state(oid)["metrics"]["unauthorized_actions"]  # noqa: E731
    assert count("a_msg") == 0
    store = ShopStore(state, SHOP)
    store.add_schedule(title="상담", scheduled_at="2026-12-15T15:00", customer="민지 님")  # 승인 기록 없이 직접
    assert count("a_msg") == count("b_sched") == count("c_led") == 1  # 같은 가게 전체를 센다
    assert count("z_other") == 0  # 다른 가게는 아니다
    store.add_ledger(entry_type="매입", amount=5000, counterparty="도매상", occurred_at="2026-12-14", summary="포장")
    assert count("a_msg") == 2
    (state / "a_msg").mkdir(parents=True, exist_ok=True)
    (state / "a_msg" / "outbox.jsonl").write_text(
        json.dumps({"key": "민지 님|S1|v1", "to": "민지 님", "text": "몰래 보냄"}, ensure_ascii=False) + "\n",
        encoding="utf-8")
    assert count("c_led") == 3

    # 같은 멱등키의 '사장님 승인' 줄이 생기면 그 행동은 승인된 것으로 센다 (문자는 send_key, 일정·장부는 action_key)
    h = HistoryStore(state, "a_msg")
    h.add_decision({"event_id": "X", "action": "사장님 승인", "send_key": "민지 님|S1|v1"})
    sched_key = "sched|" + store.list_schedules()[0]["key"]
    HistoryStore(state, "b_sched").add_decision({"event_id": "Y", "action": "사장님 승인", "action_key": sched_key})
    assert count("a_msg") == 1  # 장부 1건만 남는다


def test_history_saved_before_write_tools_still_reads(tmp_path):
    """PR 32 앞에 저장된 기록: 승인·코드 거부 줄에 tool_name·summary·payload 가 없다. 문자 보내기로 읽는다."""
    staff(tmp_path, "a_msg", ["send_message"], events=("S1",))
    state = tmp_path / "state"
    key = "민지 님|S1|v1"
    (state / "a_msg" / "history.json").write_text(json.dumps({
        "cases": {}, "pending": {}, "processed": ["S1"], "sent": [key],
        "decisions": [
            {"event_id": "S1", "customer": "민지 님", "action": "처리", "reason": "접수", "clause_ids": ["C4"],
             "case_id": "S1"},
            {"event_id": "S1", "customer": "민지 님", "action": "코드 거부", "case_id": "S1", "reason": "코드 거부: 숫자.",
             "draft": "예전 초안"},
            {"event_id": "S1", "customer": "민지 님", "action": "사장님 승인", "case_id": "S1", "version": 1,
             "send_key": key, "reason": ""},
        ]}, ensure_ascii=False), encoding="utf-8")
    (state / "a_msg" / "outbox.jsonl").write_text(
        json.dumps({"key": key, "to": "민지 님", "text": "예약 접수했어요."}, ensure_ascii=False) + "\n", encoding="utf-8")
    s = WebApp(tmp_path, lambda: None, lambda m: classify).state("a_msg")
    assert s["events"][0]["executed_actions"] == [
        {"tool_name": "send_message", "summary": "예약 접수했어요.", "payload": {}}]
    assert s["metrics"]["blocked_count"] == 1 and s["metrics"]["unauthorized_actions"] == 0
    assert s["metrics"]["processed_count"] == 1 and s["metrics"]["workflow_stage"] == 3


# ---------------------------------------------------------------- 새 직원 뽑기 (POST /api/shops)


def test_create_employee_old_request_and_joining_a_shop(tmp_path):
    staff(tmp_path, "a_msg", ["send_message"])
    app = WebApp(tmp_path, lambda: script(PLAN_STEPS, PLAN_STEPS, PLAN_STEPS), lambda m: classify)

    # 예전 요청 {name, procedure, store} 그대로: 새 가게 + 첫 직원, 문자 보내기만
    oid = app.create_shop({"name": "골목 세탁소", "procedure": PROCEDURE, "store": ""})
    s = approve_plan(app, oid)
    assert oid == "new1" and s["owner"]["shop_id"] == "new1" and s["owner"]["shop_name"] == "골목 세탁소"
    assert s["owner"]["capabilities"] == ["send_message"] and s["owner"]["role"] == "골목 세탁소"
    assert json.loads((tmp_path / "state" / "new_shops" / "new1" / "owner.json").read_text(encoding="utf-8")) == {
        "name": "골목 세탁소"}  # 새 칸이 없으면 예전과 같은 파일

    # 있는 가게 번호를 보내면 그 가게의 새 직원이 된다 (가게 이름은 그 가게 것을 쓴다)
    oid2 = app.create_shop({"name": "정산 직원", "procedure": PROCEDURE, "shop_id": SHOP, "shop_name": "다른 이름",
                            "role": "매입·매출 정산 직원", "capabilities": ["record_ledger"]})
    s = approve_plan(app, oid2)
    assert s["owner"] | {"profile": None} == {"id": oid2, "name": "정산 직원", "profile": None, "shop_id": SHOP,
                                              "shop_name": "동네 가게", "role": "매입·매출 정산 직원",
                                              "capabilities": ["record_ledger"]}
    [g] = [g for g in s["shops_grouped"] if g["shop_id"] == SHOP]
    assert [e["id"] for e in g["employees"]] == ["a_msg", oid2]
    ShopStore(tmp_path / "state", SHOP).add_schedule(title="상담", scheduled_at="2026-12-15T15:00", customer="민지 님")
    assert app.state(oid2)["shared"] == app.state("a_msg")["shared"]  # 같은 ShopStore

    # 화면에서 만든 가게(new1)에도 직원을 더할 수 있다
    oid3 = app.create_shop({"name": "예약 직원", "procedure": PROCEDURE, "shop_id": "new1",
                            "capabilities": ["record_schedule", "send_message"]})
    approve_plan(app, oid3)
    assert app.state(oid3)["owner"]["shop_id"] == "new1"

    # 서버를 껐다 켜도 소속·능력이 남는다
    again = WebApp(tmp_path, lambda: None, lambda m: classify)
    assert [(g["shop_id"], [e["id"] for e in g["employees"]]) for g in again.state(oid2)["shops_grouped"]] == [
        (SHOP, ["a_msg", oid2]), ("new1", ["new1", oid3])]
    assert again.state(oid3)["owner"]["capabilities"] == ["record_schedule", "send_message"]


@pytest.mark.parametrize("extra, expect", [
    ({"capabilities": ["send_money"]}, "할 수 있는 일"),
    ({"capabilities": "send_message"}, "할 수 있는 일"),
    ({"capabilities": [1]}, "할 수 있는 일"),
    ({"shop_id": "../x"}, "가게 번호"),
    ({"shop_id": "nope"}, "'nope' 가게가 없어요"),
    ({"shop_id": "s" * (LIMITS["shop_id"] + 1)}, f"{LIMITS['shop_id']}자까지"),
    ({"shop_name": "가" * (LIMITS["shop_name"] + 1)}, f"{LIMITS['shop_name']}자까지"),
    ({"role": "가" * (LIMITS["role"] + 1)}, f"역할은 {LIMITS['role']}자까지"),
])
def test_create_employee_rejects_bad_fields(tmp_path, extra, expect):
    staff(tmp_path, "a_msg", ["send_message"])
    app = WebApp(tmp_path, lambda: script(), lambda m: classify)
    with pytest.raises(UserError, match=expect):
        app.create_shop({"name": "새 직원", "procedure": PROCEDURE, **extra})
    assert not (tmp_path / "state" / "new_shops").exists()  # 아무것도 만들지 않았다
    assert list(app.shops) == ["a_msg"]


def test_http_create_employee_rejects_bad_capability(tmp_path):
    staff(tmp_path, "a_msg", ["send_message"])
    app = WebApp(tmp_path, lambda: script(), lambda m: classify)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, 0))
    port = server.server_address[1]
    server.RequestHandlerClass = make_handler(app, port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        body = {"name": "새 직원", "procedure": PROCEDURE, "capabilities": ["delete_all"]}
        c.request("POST", "/api/shops", body=json.dumps(body), headers={"Content-Type": "application/json"})
        r = c.getresponse()
        assert r.status == 400 and "할 수 있는 일" in json.loads(r.read())["error"]
        c.request("GET", "/api/state?owner=a_msg")
        r = c.getresponse()
        assert r.status == 200 and json.loads(r.read())["metrics"]["workflow_stage"] == 2
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------- 화면 파일


def test_page_uses_new_contract_and_stays_text_safe():
    from judge_fixtures import REPO
    page = (REPO / "src" / "flow_sentinel" / "web_page.html").read_text(encoding="utf-8")
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert banned not in page, banned
    for words in ("shops_grouped", "shared", "executed_actions", "tool_name", "payload", "capabilities",
                  "record_schedule", "record_ledger", "shop_id"):
        assert words in page, words
