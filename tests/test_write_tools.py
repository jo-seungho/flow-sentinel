"""쓰기 도구(일정 반영 record_schedule, 장부 기록 record_ledger)와 승인 게이트 일반화 (설계서 PR 2). Claude 호출 없음.

업종 없는 가게(shop1)를 임시 폴더에 만들고, '대본대로 도구를 부르는 가짜 모델'로 진짜 deepagents 멈춤·재개를 돌린다.
여기서 고정하는 건
- 직원 능력(capabilities)에 따라 쥐는 도구와 승인 대기(interrupt_on) 대상이 달라진다,
- 일정·장부도 문자와 똑같이 '코드 검사 → 사장님 승인 → 실행' 순서이고, 거절·취소는 판례가 된다,
- 지어낸 금액·근거 없는 날짜·없는 일정 번호·같은 기록 두 번은 사장님 승인 화면에 뜨기 전에 막힌다,
- 승인돼 실제로 실행되면 코드가 가게 공유 기록에 인계 한 줄을 남긴다(AI 가 쓰는 칸 없음).
"""

import copy
import hashlib
import json

import pytest

from conftest import call, scripted  # noqa: F401  (script 가 쓰는 대본 도구)
from test_run import script

from flow_sentinel import judge_agent, plan_agent
from flow_sentinel.judge_agent import Event, make_tools, new_session
from flow_sentinel.runner import render_request, run_events
from flow_sentinel.schemas import MessageFacts
from flow_sentinel.shop_store import ShopStore
from flow_sentinel.storage import PlanStore, load_owner

SHOP = "shop1"
PLAN = {
    "summary": "일정과 장부를 관리하고 손님 문의에 답한다.",
    "clauses": [
        {"id": "C1", "when": "일정 등록 요청", "then": "한 시간에 2건까지 일정표에 넣는다", "owner_approval": False, "source": "문장"},
        {"id": "C2", "when": "일정 변경·취소", "then": "사장님 승인 후 반영한다", "owner_approval": True, "source": "문장"},
        {"id": "C3", "when": "매입 영수증", "then": "10만 원 넘으면 사장님 승인 후 매입으로 기록한다",
         "owner_approval": True, "source": "문장"},
        {"id": "C4", "when": "손님 문의", "then": "접수 답장을 보낸다", "owner_approval": False, "source": "문장"},
    ],
    "open_questions": [],
}

EVENTS = {
    "S1": Event(id="S1", customer="민지 님", received_at="2026-12-14T10:00:00+09:00",
                text="12월 15일 오후 3시에 상담 예약 부탁해요."),
    "L1": Event(id="L1", customer="도매상", received_at="2026-12-14T18:00:00+09:00",
                text="영수증 보내요. 재료 85,000원, 포장 40,000원, 12월 14일 결제."),
    "L2": Event(id="L2", customer="민지 님", received_at="2026-12-15T18:00:00+09:00",
                text="어제 상담 비용 정산해 주세요."),
}
FACTS = {
    "S1": MessageFacts(kind="새 요청", summary="상담 예약", target_at="2026-12-15T15:00"),
    "L1": MessageFacts(kind="새 요청", summary="매입 영수증"),
    "L2": MessageFacts(kind="새 요청", summary="정산 요청"),
}


def classify(event, item_names):
    return FACTS[event.id]


def employee(tmp_path, oid, caps):
    """업종 없는 가게 shop1 의 AI 직원 하나를 임시 폴더에 만들고 계획서 1안을 승인 상태로 넣는다."""
    d = tmp_path / "data" / "owners" / oid
    d.mkdir(parents=True)
    meta = {"name": f"{oid} 직원", "shop_id": SHOP, "shop_name": "동네 가게", "role": f"{oid} 역할", "capabilities": caps,
            "user": {"대상": "사장님", "목표": "시험", "선호": "짧게"}}
    (d / "owner.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    (d / "procedure.md").write_text("일정은 한 시간에 2건까지. 변경·취소와 10만 원 넘는 매입은 사장님 승인.\n", encoding="utf-8")
    (d / "price.json").write_text(json.dumps({"items": [{"name": "기본 상담", "unit_price": 30000, "stock": 5}]},
                                             ensure_ascii=False), encoding="utf-8")
    owner = load_owner(tmp_path / "data", oid)
    state = tmp_path / "state"
    PlanStore(state, oid).save(PLAN, status="approved", procedure_hash=owner.current_hash())
    return owner, state


class Boss:
    """사장님 대역. 이벤트 번호별 답을 순서대로 꺼내고, 승인 화면에 뜬 것을 적어 둔다."""

    def __init__(self, answers=None, promote=False, review="approve"):
        self.answers = {k: list(v) for k, v in (answers or {}).items()}
        self.seen = []
        self.promote, self.review = promote, review

    def decide(self, req):
        self.seen.append(req)
        return self.answers[req.event.id].pop(0)

    def ask_promote(self, req, pid):
        return self.promote

    def review_promotion(self, view):
        return self.review


def run(owner, state, boss, *chunks, events=("S1",)):
    return run_events(owner, state, script(*chunks), classify, boss, events=[EVENTS[e] for e in events],
                      say=lambda _: None).outcomes


def history(state, oid):
    return json.loads((state / oid / "history.json").read_text(encoding="utf-8"))


def precedents(state, oid):
    return json.loads((state / oid / "precedents.json").read_text(encoding="utf-8"))


READ = [("read_plan", {}), ("read_history", {}), ("read_precedents", {}), ("classify_message", {}), ("link_message", {})]
SHOP_READ = [("read_shop_records", {"scope": "all"})]
ADD = {"op": "add", "title": "상담", "scheduled_at": "2026-12-15T15:00", "customer": "민지 님",
       "clause_ids": ["C1"], "detail": "첫 방문"}
SCHED_DECIDE = [("record_decision", {"action": "처리", "reason": "일정 등록 요청이에요", "clause_ids": ["C1"]})]
BUY = {"entry_type": "매입", "amount": 125000, "counterparty": "도매상", "occurred_at": "2026-12-14",
       "summary": "재료·포장 매입", "clause_ids": ["C3"]}
LEDGER_DECIDE = [("record_decision", {"action": "승인 요청", "reason": "10만 원 넘는 매입이라 여쭤봐요", "clause_ids": ["C3"]})]
ADD_UP = [("calc_add", {"amounts": [85000, 40000], "clause_ids": ["C3"]})]


# ---------------------------------------------------------------- 능력별 도구 · 승인 대기 대상


WRITE = {"send_message", "record_schedule", "record_ledger", "check_schedule_slot"}


@pytest.mark.parametrize("caps, have, gate", [
    (["send_message"], {"send_message"}, {"send_message"}),
    (["record_schedule", "send_message"], {"send_message", "record_schedule", "check_schedule_slot"},
     {"send_message", "record_schedule"}),
    (["record_ledger"], {"record_ledger"}, {"record_ledger"}),
])
def test_tools_and_gates_follow_capabilities(tmp_path, caps, have, gate):
    owner, state = employee(tmp_path, "e1", caps)
    s = new_session(owner, state, classify, EVENTS["S1"])
    names = {t.name for t in make_tools(s)}
    assert "read_shop_records" in names  # 모든 직원이 공유 기록을 읽는다
    assert names & WRITE == have  # 능력이 없는 쓰기 도구는 아예 없다
    m = judge_agent.interrupt_map(owner)
    assert set(m) == gate and all(v == {"allowed_decisions": ["approve", "reject"]} for v in m.values())


def test_repo_message_employees_keep_their_gate():
    from judge_fixtures import REPO
    for shop in ("flower", "academy"):
        o = load_owner(REPO / "data", shop)
        assert judge_agent.interrupt_map(o) == {"send_message": {"allowed_decisions": ["approve", "reject"]}}


# ---------------------------------------------------------------- 프롬프트 고정


JUDGE_PROMPT_SHA = "ecf64b8b91e1e461d05ba9158934853bb6e0168c4e6fb8f7faa344593616d911"  # dev 731d65a 의 글
PLAN_PROMPT_SHA = "6330129eac5f3239fcf4fa5ec3266dd26482098437cec718db977fa860e83c1b"  # 카드 35: 조항 이름(title) 붙이기 두 줄을 더한 글


def _sha(t):
    return hashlib.sha256(t.encode()).hexdigest()


def test_base_prompts_are_unchanged():
    assert _sha(judge_agent.SYSTEM_PROMPT) == JUDGE_PROMPT_SHA
    assert _sha(plan_agent.SYSTEM_PROMPT) == PLAN_PROMPT_SHA


def test_message_employee_prompts(tmp_path):
    owner, _ = employee(tmp_path, "e1", ["send_message"])
    judge = judge_agent.system_prompt_for(owner)
    assert judge.startswith(judge_agent.SYSTEM_PROMPT) and "read_shop_records" in judge
    assert "record_schedule" not in judge and "record_ledger" not in judge
    assert plan_agent.system_prompt_for(owner) == plan_agent.SYSTEM_PROMPT  # 계획서 프롬프트는 글자 하나 안 바뀐다


def test_schedule_and_ledger_prompts(tmp_path):
    so, _ = employee(tmp_path, "sched", ["record_schedule", "send_message"])
    lo, _ = employee(tmp_path, "led", ["record_ledger"])
    sj, lj = judge_agent.system_prompt_for(so), judge_agent.system_prompt_for(lo)
    assert sj.startswith(judge_agent.SYSTEM_PROMPT) and lj.startswith(judge_agent.SYSTEM_PROMPT)
    assert "check_schedule_slot" in sj and "record_ledger" not in sj
    assert "record_ledger" in lj and "send_message 가 없다" in lj
    sp, lp = plan_agent.system_prompt_for(so), plan_agent.system_prompt_for(lo)
    old = "ㄱ) 손님이 취소·변경하면 환불이나 위약 기준"
    assert old in plan_agent.SYSTEM_PROMPT and old not in sp and old not in lp
    assert "같은 시간대 최대 수용 건수" in sp and "매출 기록 시점" in lp
    # 바뀐 건 빈칸 세 줄뿐이다
    assert sp.split("ㄱ)")[0] == plan_agent.SYSTEM_PROMPT.split("ㄱ)")[0]
    assert sp.split("ㄷ)")[1].split("\n", 1)[1] == plan_agent.SYSTEM_PROMPT.split("ㄷ)")[1].split("\n", 1)[1]


# ---------------------------------------------------------------- 일정: 승인 / 거절 / 취소 / 규칙으로


def test_schedule_approve_saves_and_leaves_handoff(tmp_path):
    owner, state = employee(tmp_path, "sched", ["record_schedule"])
    boss = Boss({"S1": [("approve", "")]})
    out = run(owner, state, boss, READ + SHOP_READ + SCHED_DECIDE + [("record_schedule", ADD)])[0]
    assert out.blocked == []

    req = boss.seen[0]
    assert req.tool_name == "record_schedule" and req.payload == ADD
    screen = render_request(req)
    assert "스케줄 반영 내용" in screen and "보낼 초안" not in screen and "2026-12-15T15:00" in screen

    items = ShopStore(state, SHOP).list_schedules()
    assert [(x["id"], x["title"], x["customer"], x["scheduled_at"], x["source_employee"], x["source_event_id"])
            for x in items] == [("S1", "상담", "민지 님", "2026-12-15T15:00", "sched", "S1")]
    h = history(state, "sched")
    assert h["sent"] == [f"sched|{SHOP}|add|민지 님|2026-12-15T15:00|상담"]
    ok = h["decisions"][-1]
    assert ok["action"] == "사장님 승인" and ok["tool_name"] == "record_schedule" and ok["payload"] == ADD
    assert ok["summary"] == req.text and "일정 추가" in ok["summary"]

    [ho] = ShopStore(state, SHOP).recent_handoffs()
    assert {k: ho[k] for k in ("from_employee", "from_role", "tool", "event_id", "case_id", "customer", "summary")} == {
        "from_employee": "sched", "from_role": "sched 역할", "tool": "record_schedule", "event_id": "S1",
        "case_id": "S1", "customer": "민지 님", "summary": req.text}
    assert ho["facts"]["scheduled_at"] == "2026-12-15T15:00" and ho["facts"]["target_at"] == "2026-12-15T15:00"
    assert ho["amounts"] == {}


def test_schedule_reject_is_precedent_and_blocks_later_writes(tmp_path):
    owner, state = employee(tmp_path, "sched", ["record_schedule"])
    boss = Boss({"S1": [("reject", "그 시간은 꽉 찼어요")]})
    other = {**ADD, "title": "다른 상담"}
    out = run(owner, state, boss, READ + SHOP_READ + SCHED_DECIDE + [("record_schedule", ADD), ("record_schedule", other)])[0]
    assert ShopStore(state, SHOP).list_schedules(active_only=False) == []
    assert len(boss.seen) == 1 and len(out.blocked) == 1 and "이미 거절" in out.blocked[0]
    [p] = precedents(state, "sched")
    assert p["decision"] == "거절" and p["reason"] == "그 시간은 꽉 찼어요"
    assert "하려던 일: 일정 추가" in p["situation"] and "보내려던 초안" not in p["situation"]
    assert any(d["action"] == "사장님 거절" and d["precedent_ids"] == ["P1"] for d in history(state, "sched")["decisions"])
    assert history(state, "sched")["sent"] == [] and ShopStore(state, SHOP).recent_handoffs() == []


def test_schedule_cancel_closes_case(tmp_path):
    owner, state = employee(tmp_path, "sched", ["record_schedule"])
    boss = Boss({"S1": [("cancel", "손님이 안 오기로 했어요")]})
    run(owner, state, boss, READ + SHOP_READ + SCHED_DECIDE + [("record_schedule", ADD)])
    h = history(state, "sched")
    assert h["cases"]["S1"]["status"] == "취소" and any(d["action"] == "사장님 취소" for d in h["decisions"])
    assert ShopStore(state, SHOP).list_schedules() == [] and precedents(state, "sched")[0]["decision"] == "취소"


def test_schedule_reject_can_become_rule_like_messages(tmp_path):
    owner, state = employee(tmp_path, "sched", ["record_schedule"])
    rule = {"id": "C5", "when": "한 시간에 2건이 찼을 때", "then": "1시간 뒤로 안내한다", "owner_approval": True, "source": "판례"}
    new_plan = copy.deepcopy(PLAN)
    new_plan["clauses"].append(rule)
    promote = [("read_approved_plan", {}), ("read_precedent", {}), ("submit_plan", {"plan": new_plan})]
    boss = Boss({"S1": [("reject", "꽉 찼으면 다음부터 1시간 뒤로 잡아")]}, promote=True, review="approve")
    out = run(owner, state, boss, READ + SHOP_READ + SCHED_DECIDE + [("record_schedule", ADD)], promote)[0]
    assert [r.outcome for r in out.promotions] == ["승인"]
    latest = PlanStore(state, "sched").latest_approved()
    assert latest["version"] == 2 and latest["plan"]["clauses"][-1]["source"] == "판례"
    assert precedents(state, "sched")[0]["promotion"]["result"] == "승인"


# ---------------------------------------------------------------- 일정: 승인 화면 전에 막히는 것


def _seed_cancelled(store):
    store.add_schedule(title="상담", scheduled_at="2026-12-15T15:00", customer="민지 님")
    store.cancel_schedule("S1")


def _seed_same(store):
    store.add_schedule(title="상담", scheduled_at="2026-12-15T15:00", customer="민지 님")


@pytest.mark.parametrize("seed, args, expect", [
    (None, {**ADD, "op": "update", "clause_ids": ["C2"], "schedule_id": "S9"}, "S9"),
    (None, {**ADD, "op": "cancel", "clause_ids": ["C2"]}, "schedule_id"),
    (_seed_cancelled, {**ADD, "op": "cancel", "clause_ids": ["C2"], "schedule_id": "S1"}, "이미 취소"),
    (_seed_same, ADD, "이미 반영"),
    (None, {**ADD, "scheduled_at": "2026-12-20T11:00"}, "근거"),
    (None, {**ADD, "scheduled_at": "12월 15일"}, "모양"),
    (None, {**ADD, "clause_ids": ["C9"]}, "C9"),
])
def test_schedule_problems_are_blocked_before_owner_sees(tmp_path, seed, args, expect):
    owner, state = employee(tmp_path, "sched", ["record_schedule"])
    if seed:
        seed(ShopStore(state, SHOP))
    boss = Boss()
    out = run(owner, state, boss, READ + SHOP_READ + SCHED_DECIDE + [("record_schedule", args)])[0]
    assert boss.seen == [] and len(out.blocked) == 1 and expect in out.blocked[0], out.blocked
    assert out.blocked[0].startswith("코드 거부:")
    assert history(state, "sched")["sent"] == []


def test_same_schedule_twice_in_one_message_is_blocked(tmp_path):
    owner, state = employee(tmp_path, "sched", ["record_schedule"])
    boss = Boss({"S1": [("approve", "")]})
    out = run(owner, state, boss, READ + SHOP_READ + SCHED_DECIDE + [("record_schedule", ADD), ("record_schedule", ADD)])[0]
    assert len(boss.seen) == 1 and len(out.blocked) == 1 and "이미 반영" in out.blocked[0]
    assert len(ShopStore(state, SHOP).list_schedules()) == 1


def test_schedule_slot_is_counted_by_code(tmp_path):
    owner, state = employee(tmp_path, "sched", ["record_schedule"])
    store = ShopStore(state, SHOP)
    store.add_schedule(title="상담 A", scheduled_at="2026-12-15T15:00", customer="가 님")
    store.add_schedule(title="상담 B", scheduled_at="2026-12-15T15:00", customer="나 님")
    s = new_session(owner, state, classify, EVENTS["S1"])
    tools = {t.name: t for t in make_tools(s)}
    got = json.loads(tools["check_schedule_slot"].invoke({"scheduled_at": "2026-12-15T15:00"}))
    assert (got["same_time_count"], got["window_count"], got["day_count"]) == (2, 2, 2)
    assert 2 in s.ledger["count"]
    # 물어본 시각 자체는 근거가 되지 않는다(아무 시각이나 물어서 근거를 만드는 길을 막는다)
    tools["check_schedule_slot"].invoke({"scheduled_at": "2026-12-20T11:00"})
    assert "12-20" not in s.ledger["date"]
    assert tools["check_schedule_slot"].invoke({"scheduled_at": "내일"}).startswith("거부")


# ---------------------------------------------------------------- 장부


def test_ledger_approve_saves_sums_and_leaves_handoff(tmp_path):
    owner, state = employee(tmp_path, "led", ["record_ledger"])
    boss = Boss({"L1": [("approve", "")]})
    out = run(owner, state, boss, READ + SHOP_READ + ADD_UP + LEDGER_DECIDE + [("record_ledger", BUY)], events=("L1",))[0]
    assert out.blocked == []
    req = boss.seen[0]
    assert req.tool_name == "record_ledger" and req.payload == BUY
    assert "장부 기록 내용" in render_request(req) and "125,000원" in req.text
    store = ShopStore(state, SHOP)
    assert [(x["entry_type"], x["amount"], x["counterparty"]) for x in store.list_ledger()] == [("매입", 125000, "도매상")]
    assert store.ledger_summary()["순합계"] == -125000
    [ho] = store.recent_handoffs()
    assert ho["tool"] == "record_ledger" and ho["amounts"] == {"매입": 125000} and ho["summary"] == req.text
    assert history(state, "led")["decisions"][-1]["tool_name"] == "record_ledger"


@pytest.mark.parametrize("answer, status", [("reject", "열림"), ("cancel", "취소")])
def test_ledger_reject_or_cancel_like_schedule(tmp_path, answer, status):
    owner, state = employee(tmp_path, "led", ["record_ledger"])
    boss = Boss({"L1": [(answer, "영수증 다시 확인할게요")]})
    out = run(owner, state, boss, READ + SHOP_READ + ADD_UP + LEDGER_DECIDE
              + [("record_ledger", BUY), ("record_ledger", {**BUY, "amount": 85000})], events=("L1",))[0]
    assert ShopStore(state, SHOP).list_ledger() == [] and len(boss.seen) == 1 and len(out.blocked) == 1
    p = precedents(state, "led")[0]
    assert "하려던 일: 장부 매입" in p["situation"]
    assert history(state, "led")["cases"]["L1"]["status"] == status


@pytest.mark.parametrize("args, expect", [
    ({**BUY, "amount": 120000}, "120,000원"),  # 다섯 출처 어디에도 없는 금액(암산·지어냄)
    ({**BUY, "amount": 0}, "0보다 큰"),
    ({**BUY, "amount": -125000}, "0보다 큰"),
    ({**BUY, "occurred_at": "2026-12-20"}, "근거"),
    ({**BUY, "occurred_at": "2026-12-14T10:00"}, "모양"),
])
def test_ledger_problems_are_blocked_before_owner_sees(tmp_path, args, expect):
    owner, state = employee(tmp_path, "led", ["record_ledger"])
    boss = Boss()
    out = run(owner, state, boss, READ + SHOP_READ + ADD_UP + LEDGER_DECIDE + [("record_ledger", args)], events=("L1",))[0]
    assert boss.seen == [] and len(out.blocked) == 1 and expect in out.blocked[0], out.blocked
    assert ShopStore(state, SHOP).list_ledger() == []


def test_same_ledger_entry_twice_is_blocked(tmp_path):
    owner, state = employee(tmp_path, "led", ["record_ledger"])
    ShopStore(state, SHOP).add_ledger(entry_type="매입", amount=125000, counterparty="도매상", occurred_at="2026-12-14",
                                      summary="재료·포장 매입")
    boss = Boss()
    out = run(owner, state, boss, READ + SHOP_READ + ADD_UP + LEDGER_DECIDE + [("record_ledger", BUY)], events=("L1",))[0]
    assert boss.seen == [] and "이미 기록" in out.blocked[0]


def _seed_handoff(store):
    store.add_handoff({"from_employee": "front", "from_role": "응대", "tool": "send_message", "event_id": "M1",
                       "case_id": "M1", "customer": "민지 님", "summary": "상담 2회 안내",
                       "facts": {"target_at": "2026-12-15T15:00"}, "amounts": {"합계": 60000}})


@pytest.mark.parametrize("event, steps, args", [
    ("L1", [], {**BUY, "amount": 85000, "summary": "재료 매입"}),  # 이번 입력 글에 적힌 금액
    ("L1", ADD_UP, BUY),  # calc_add 로 더한 금액
    ("L2", [], {"entry_type": "매출", "amount": 60000, "counterparty": "민지 님", "occurred_at": "2026-12-15",
                "summary": "상담 매출", "clause_ids": ["C3"]}),  # 공유 기록(인계)에서 읽은 금액
])
def test_ledger_allowed_amount_sources_reach_owner(tmp_path, event, steps, args):
    owner, state = employee(tmp_path, "led", ["record_ledger"])
    _seed_handoff(ShopStore(state, SHOP))
    boss = Boss({event: [("approve", "")]})
    out = run(owner, state, boss, READ + SHOP_READ + steps + LEDGER_DECIDE + [("record_ledger", args)], events=(event,))[0]
    assert out.blocked == [] and len(boss.seen) == 1
    assert ShopStore(state, SHOP).list_ledger()[0]["amount"] == args["amount"]


# ---------------------------------------------------------------- 공통 순서·멈춤


@pytest.mark.parametrize("caps, event, steps, tool, args", [
    (["record_schedule"], "S1", SCHED_DECIDE, "record_schedule", ADD),
    (["record_ledger"], "L1", ADD_UP + LEDGER_DECIDE, "record_ledger", BUY),
])
def test_write_without_reading_shop_records_is_blocked(tmp_path, caps, event, steps, tool, args):
    owner, state = employee(tmp_path, "e1", caps)
    boss = Boss()
    out = run(owner, state, boss, READ + steps + [(tool, args)], events=(event,))[0]
    assert boss.seen == [] and "read_shop_records" in out.blocked[0]


def test_send_reject_after_schedule_approve_blocks_later_writes(tmp_path):
    owner, state = employee(tmp_path, "sched", ["record_schedule", "send_message"])
    boss = Boss({"S1": [("approve", ""), ("reject", "문자는 내가 직접 할게")]})
    decide = [("record_decision", {"action": "처리", "reason": "일정 등록 요청이에요", "clause_ids": ["C1", "C4"]})]
    send = {"text": "12월 15일 오후 3시 상담 잡아 드렸어요.", "clause_ids": ["C4"]}
    out = run(owner, state, boss, READ + SHOP_READ + decide
              + [("record_schedule", ADD), ("send_message", send), ("record_schedule", {**ADD, "title": "추가 상담"})])[0]
    assert [r.tool_name for r in boss.seen] == ["record_schedule", "send_message"]
    assert len(ShopStore(state, SHOP).list_schedules()) == 1 and out.sent == 0
    assert len(out.blocked) == 1 and "이미 거절" in out.blocked[0]


def test_message_employee_send_leaves_handoff_with_exact_text(tmp_path):
    owner, state = employee(tmp_path, "front", ["send_message"])
    text = "기본 상담 2회 합계 60,000원이에요. 12월 15일 오후 3시에 뵐게요."
    quote = {"items": [{"name": "기본 상담", "qty": 2}], "table": "price", "distance_km": None,
             "deposit_over": None, "deposit_percent": None, "clause_ids": ["C4"]}
    boss = Boss({"S1": [("approve", "")]})
    out = run(owner, state, boss, READ + [("calc_quote", quote),
                                          ("record_decision", {"action": "처리", "reason": "상담 안내", "clause_ids": ["C4"]}),
                                          ("send_message", {"text": text, "clause_ids": ["C4"]})])[0]
    assert out.sent == 1 and boss.seen[0].tool_name == "send_message" and boss.seen[0].text == text
    [ho] = ShopStore(state, SHOP).recent_handoffs()
    assert ho["summary"] == text and ho["tool"] == "send_message" and ho["from_employee"] == "front"
    assert ho["amounts"] == {"합계": 60000, "기본 상담 단가": 30000, "기본 상담 금액": 60000}
    assert ho["facts"]["target_at"] == "2026-12-15T15:00"
    ok = history(state, "front")["decisions"][-1]
    assert ok["send_key"] == "민지 님|S1|v1" and ok["tool_name"] == "send_message" and ok["summary"] == text


def test_unlabeled_calc_amounts_go_to_calc_values(tmp_path):
    owner, state = employee(tmp_path, "sched", ["record_schedule"])
    s = new_session(owner, state, classify, EVENTS["S1"])
    tools = {t.name: t for t in make_tools(s)}
    tools["read_plan"].invoke({})
    tools["calc_add"].invoke({"amounts": [100000, 100000], "clause_ids": ["C3"]})
    assert s.handoff_amounts() == {"계산값": [200000]}


# ---------------------------------------------------------------- 승인 없이 본문이 도는 길 없음


def _ready(tools):
    for name, args in READ + SHOP_READ:
        tools[name].invoke(args)


def test_schedule_body_refuses_without_owner_approval(tmp_path):
    owner, state = employee(tmp_path, "sched", ["record_schedule"])
    s = new_session(owner, state, classify, EVENTS["S1"])
    tools = {t.name: t for t in make_tools(s)}
    _ready(tools)
    tools["record_decision"].invoke(SCHED_DECIDE[0][1])
    out = tools["record_schedule"].invoke(ADD)
    assert out.startswith("거부") and "사장님 승인 기록이 없어요" in out
    assert ShopStore(state, SHOP).list_schedules() == [] and ShopStore(state, SHOP).recent_handoffs() == []
    s.owner_approved.add(s.action_key("record_schedule", ADD))
    assert "S1" in tools["record_schedule"].invoke(ADD) and len(ShopStore(state, SHOP).list_schedules()) == 1


def test_ledger_body_refuses_without_owner_approval(tmp_path):
    owner, state = employee(tmp_path, "led", ["record_ledger"])
    s = new_session(owner, state, classify, EVENTS["L1"])
    tools = {t.name: t for t in make_tools(s)}
    _ready(tools)
    tools["calc_add"].invoke(ADD_UP[0][1])
    tools["record_decision"].invoke(LEDGER_DECIDE[0][1])
    out = tools["record_ledger"].invoke(BUY)
    assert out.startswith("거부") and "사장님 승인 기록이 없어요" in out and ShopStore(state, SHOP).list_ledger() == []
    s.owner_approved.add(s.action_key("record_ledger", BUY))
    done = tools["record_ledger"].invoke(BUY)
    assert "순합계" in done and "-125,000" in done
