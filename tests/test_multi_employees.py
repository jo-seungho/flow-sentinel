# 꽃집 AI 직원 셋(주문·일정·정산)이 가게 공유 기록으로 일을 이어받는지 가짜 모델로 확인하는 테스트
"""한 가게의 AI 직원 셋이 공유 기록으로 일을 잇는다 (설계서 PR 3). Claude 호출 없음.

진짜 예제 데이터(data/owners/flower, flower_schedule, flower_ledger)를 임시 폴더로 복사하고, `reset --shop flower` 뒤
주문 직원 → 일정 직원 → 정산 직원 순서로 '대본대로 도구를 부르는 가짜 모델'과 각 직원의 answers.run.json 답으로 돌린다.
여기서 고정하는 건
- 주문 직원이 승인받아 보낸 문자의 금액이 인계 기록에 남고, 정산 직원은 입력 글에 없는 그 금액을 공유 기록에서 읽어 적는다
  (공유 기록의 인계 줄을 안 읽으면 같은 금액이 코드 검사에서 막힌다),
- 같은 시각 세 번째 일정은 코드가 2건을 세고, 사장님 거절이 판례가 되고, 규칙으로 올리면 일정 직원 계획서가 v2 가 된다,
- 같은 일정·같은 영수증을 또 넣으려 하면 코드가 막는다,
- 일정 취소는 승인 뒤에만 반영되고, 취소된 일정은 겹침 세기에서 빠진다,
- 장부 합계는 코드(ShopStore.ledger_summary)가 낸 값이다.
계획서는 시험용 고정값이다(꽃집은 평가용 고정 계획서, 새 직원 둘은 이 파일의 값). 진짜 plan 실행 결과가 아니다.
"""

import json
import re
import shutil

import pytest
from judge_fixtures import FACTS as FLOWER_FACTS
from judge_fixtures import FLOWER_PLAN, REPO
from test_run import F4A, READ, outbox, script

from flow_sentinel import cli, judge_agent
from flow_sentinel.judge_agent import load_events, make_tools, new_session
from flow_sentinel.runner import ScriptedApprover, run_events
from flow_sentinel.schemas import MessageFacts
from flow_sentinel.shop_store import ShopStore
from flow_sentinel.storage import PlanStore, list_owners, load_owner, owners_in_shop

SHOP = "flower"
TEAM = ("flower", "flower_schedule", "flower_ledger")

SCHED_PLAN = {
    "summary": "꽃집 배달 일정을 공유 일정표에 올리고 겹침·휴무·변경 규칙을 지킨다.",
    "clauses": [
        {"id": "C1", "when": "배달 일정 등록 요청", "then": "같은 시각 최대 2건까지 일정표에 올린다", "owner_approval": False,
         "source": "문장"},
        {"id": "C2", "when": "일요일 배달 요청", "then": "쉬는 날이라 안 잡고, 꼭 해 달라는 일이면 사장님께 묻는다",
         "owner_approval": True, "source": "문장"},
        {"id": "C3", "when": "이미 잡힌 일정의 시간 변경·취소", "then": "사장님 승인을 받고 일정표에 반영한다", "owner_approval": True,
         "source": "문장"},
        {"id": "C4", "when": "같은 손님·같은 시각·같은 배달을 또 올려 달라는 요청", "then": "두 번 올리지 않는다",
         "owner_approval": False, "source": "사례 답"},
    ],
    "open_questions": [],
}
LEDGER_PLAN = {
    "summary": "꽃집 매출·매입·환불을 공유 장부에 적고 승인 기준을 지킨다.",
    "clauses": [
        {"id": "C1", "when": "주문 확정", "then": "금액을 확인해 매출로 적는다. 선금만 들어온 건 선금 금액만 적고 메모에 선금이라고 남긴다",
         "owner_approval": False, "source": "문장"},
        {"id": "C2", "when": "시장·부자재 매입", "then": "10만 원 넘으면 사장님 승인을 받고 매입으로 적는다", "owner_approval": True,
         "source": "문장"},
        {"id": "C3", "when": "환불", "then": "사장님 승인을 받고 원래 받은 돈 기준으로 계산한 금액만 환불로 적는다",
         "owner_approval": True, "source": "문장"},
        {"id": "C4", "when": "당일 취소에 사장님이 반액 환불을 정했을 때", "then": "받은 선금의 반액만 환불로 적는다",
         "owner_approval": True, "source": "사례 답"},
        {"id": "C5", "when": "같은 날·같은 거래처·같은 금액 영수증이 또 옴", "then": "두 번 적지 않는다", "owner_approval": False,
         "source": "문장"},
    ],
    "open_questions": [],
}
PLANS = {"flower": FLOWER_PLAN, "flower_schedule": SCHED_PLAN, "flower_ledger": LEDGER_PLAN}
FULL_RULE = {"id": "C5", "when": "같은 시각에 배달 2건이 이미 찼을 때", "then": "그 시간은 받지 않고 1시간 뒤(16시 이후)로 안내한다",
             "owner_approval": True, "source": "판례"}

# 분류기 대역: 이벤트 번호 → Claude가 냈을 법한 분류 결과 (Claude 호출 없음)
BASKET = [{"name": "꽃바구니", "qty": 2}]
FS1_FACTS = MessageFacts(kind="새 요청", summary="민지 님 꽃바구니 배달 일정 등록", items=BASKET, target_at="2026-12-15T15:00")
FACTS = {
    **FLOWER_FACTS,
    "FS1": FS1_FACTS,
    "FS2": MessageFacts(kind="새 요청", summary="수진 님 근조화환 배달 일정 등록", items=[{"name": "근조화환", "qty": 2}],
                        target_at="2026-12-15T15:00"),
    "FS3": MessageFacts(kind="새 요청", summary="지훈 님 배달 일정 등록", target_at="2026-12-15T15:00"),
    "FS4": FS1_FACTS.model_copy(update={"summary": "민지 님 배달 일정 등록(다시)"}),  # 말만 다른 같은 요청
    "FS5": MessageFacts(kind="새 요청", summary="일요일 결혼식 축하 화환 배달", target_at="2026-12-20T11:00",
                        notes="결혼식이라 날짜를 못 바꿈"),
    "FS6": MessageFacts(kind="취소", summary="오늘 3시 근조화환 배달 취소"),
    "FL1": MessageFacts(kind="새 요청", summary="민지 님 꽃바구니 주문 확정, 매출 기록", items=BASKET),
    "FL2": MessageFacts(kind="새 요청", summary="수진 님 근조화환 선금 입금 기록"),
    "FL3": MessageFacts(kind="새 요청", summary="양재 꽃시장 매입 영수증"),
    "FL4": MessageFacts(kind="새 요청", summary="수진 님 당일 취소 선금 반액 환불 기록"),
    "FL5": MessageFacts(kind="새 요청", summary="양재 꽃시장 매입 영수증"),
}


def classify(event, item_names):
    return FACTS[event.id]


def quiet(_):
    return None


# ---------------------------------------------------------------- 대본

SHOP_READ = [("read_shop_records", {"scope": "all"})]
AT = "2026-12-15T15:00"


def decide(action, clause_ids, reason="일정표 일이에요", **kw):
    return ("record_decision", {"action": action, "reason": reason, "clause_ids": clause_ids, **kw})


def add(title, at, customer, clause_ids=("C1",)):
    return ("record_schedule", {"op": "add", "title": title, "scheduled_at": at, "customer": customer,
                                "clause_ids": list(clause_ids), "detail": ""})


def slot(at):
    return ("check_schedule_slot", {"scheduled_at": at})


def ledger(entry_type, amount, counterparty, occurred_at, summary, clause_ids):
    return ("record_ledger", {"entry_type": entry_type, "amount": amount, "counterparty": counterparty,
                              "occurred_at": occurred_at, "summary": summary, "clause_ids": clause_ids})


# 주문 직원(기존 flower): F1 견적 → F3 꽃바구니로 정정 → F4a 수진 님 화환. 셋 다 사장님 승인(flower/answers.run.json)
F1_QUOTE = {"items": [{"name": "꽃다발", "qty": 4}], "table": "stock", "distance_km": 2,
            "deposit_over": 150000, "deposit_percent": 30, "clause_ids": ["C2", "C3"]}
F1_TEXT = "꽃다발 4개 합계 180,000원이에요. 선금 30% 54,000원 먼저 부탁드려요."
F3_TEXT = "꽃바구니 2개로 바꿔 드렸어요. 합계 120,000원이고 선금은 없어요."
FLOWER = [
    READ + [("calc_quote", F1_QUOTE), decide("승인 요청", ["C1", "C2"], "선금 안내라 여쭤봐요"),
            ("send_message", {"text": F1_TEXT, "clause_ids": ["C1", "C2"]})],
    READ + [("calc_quote", {**F1_QUOTE, "items": BASKET}), decide("처리", ["C1"], "품목 정정이에요"),
            ("send_message", {"text": F3_TEXT, "clause_ids": ["C1"]})],
    F4A,
]

# 일정 직원: FS1~FS6
REJECT = "그 시간은 꽉 찼어. 16시 이후만 되고, 다음부터도 1시간 뒤로 안내해."
PROMOTE = [("read_approved_plan", {}), ("read_precedent", {}),
           ("submit_plan", {"plan": {**SCHED_PLAN, "clauses": SCHED_PLAN["clauses"] + [FULL_RULE]}})]
FS5_ASK = READ + SHOP_READ + [slot("2026-12-20T11:00"),
                               decide("물음", ["C2"], "일요일은 쉬는 날인데 결혼식이라 날짜를 못 바꾼대요",
                                      question="일요일 결혼식 축하 화환 배달, 받을까요?")]
FS5_CONT = [("read_precedents", {}), decide("승인 요청", ["C2"], "사장님 답(P2)대로 일요일 배달을 올려요", precedent_ids=["P2"]),
            add("결혼식 축하 화환 배달", "2026-12-20T11:00", "하린 님", ["C2"])]
CANCEL = {"op": "cancel", "title": "근조화환 2개 배달", "scheduled_at": AT, "customer": "수진 님", "clause_ids": ["C3"],
          "detail": "", "schedule_id": "S2"}
FS6 = READ + SHOP_READ + [decide("승인 요청", ["C3"], "잡힌 일정 취소라 여쭤봐요"), ("record_schedule", CANCEL)]
SCHEDULE = [
    READ + SHOP_READ + [slot(AT), decide("처리", ["C1"]), add("꽃바구니 2개 배달", AT, "민지 님")],
    READ + SHOP_READ + [slot(AT), decide("처리", ["C1"]), add("근조화환 2개 배달", AT, "수진 님")],
    READ + SHOP_READ + [slot(AT), decide("승인 요청", ["C1"], "같은 시각에 이미 2건이 잡혀 있어 여쭤봐요"), add("배달", AT, "지훈 님")],
    PROMOTE,
    READ + [decide("침묵", ["C4"], "FS1 과 같은 일정이라 이미 올라가 있어요", duplicate_of="FS1")],
    FS5_ASK,
    FS5_CONT,
    FS6,
]

# 정산 직원: FL1~FL5. FL1·FL2 금액은 입력 글에 없다(공유 기록의 인계 줄에서 읽는다)
FL1_ENTRY = ledger("매출", 120000, "민지 님", "2026-12-14", "꽃바구니 2개 주문 매출", ["C1"])
FL3_ENTRY = ledger("매입", 125000, "양재 꽃시장", "2026-12-15", "장미·포장재 매입", ["C2"])
LEDGER = [
    READ + SHOP_READ + [decide("처리", ["C1"], "확정된 주문이라 매출로 적어요"), FL1_ENTRY],
    READ + SHOP_READ + [decide("처리", ["C1"], "선금이 들어와 매출로 적어요"),
                        ledger("매출", 51000, "수진 님", "2026-12-14", "근조화환 2개 선금", ["C1"])],
    READ + SHOP_READ + [("calc_add", {"amounts": [85000, 40000], "clause_ids": ["C2"]}),
                        decide("승인 요청", ["C2"], "10만 원 넘는 매입이라 여쭤봐요"), FL3_ENTRY],
    READ + SHOP_READ + [("calc_share", {"base_won": 51000, "ratio": "반액", "clause_ids": ["C4"]}),
                        decide("승인 요청", ["C3", "C4"], "환불이라 여쭤봐요"),
                        ledger("환불", 25500, "수진 님", "2026-12-15", "근조화환 당일 취소 선금 반액 환불", ["C3", "C4"])],
    READ + [decide("침묵", ["C5"], "FL3 과 같은 영수증이라 두 번 적지 않아요", duplicate_of="FL3")],
]


# ---------------------------------------------------------------- 준비


def copy_team(tmp_path):
    root = tmp_path / "repo"
    for oid in TEAM:
        shutil.copytree(REPO / "data" / "owners" / oid, root / "data" / "owners" / oid)
    return root


def approve_plans(root):
    data, state = root / "data", root / "state"
    for oid in TEAM:
        PlanStore(state, oid).save(PLANS[oid], status="approved", procedure_hash=load_owner(data, oid).current_hash())


def run_one(root, oid, chunks, events=None, said=None):
    owner = load_owner(root / "data", oid)
    evs = load_events(owner)
    if events:
        evs = [e for e in evs if e.id in events]
    say = quiet if said is None else said.append
    approver = ScriptedApprover.from_file(owner.dir / "answers.run.json", say=say)
    res = run_events(owner, root / "state", script(*chunks), classify, approver, events=evs, say=say)
    return {o.event_id: o for o in res.outcomes}


def precedents(state, oid):
    return json.loads((state / oid / "precedents.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def team(tmp_path_factory):
    """reset --shop flower 뒤 세 직원을 순서대로 끝까지 돌린 저장소 한 벌 (모듈에서 한 번만 돌리고 읽기만 한다)."""
    tmp = tmp_path_factory.mktemp("team")
    root = copy_team(tmp)
    state = root / "state"
    # 지난 실행이 남긴 듯한 기록. reset 이 가게 공유 기록과 직원 기록을 지워야 아래 숫자가 맞는다.
    ShopStore(state, SHOP).add_ledger(entry_type="매입", amount=99000, counterparty="옛 기록", occurred_at="2026-12-01",
                                      summary="지난 실행")
    PlanStore(state, "flower_ledger").save(LEDGER_PLAN, status="approved", procedure_hash="옛 지문")
    mp = pytest.MonkeyPatch()
    # 모듈 픽스처는 conftest 의 함수 단위 자동 픽스처보다 먼저 돌아서, 판단표 없이 도는 설정을 여기서 직접 켠다
    mp.setattr(judge_agent, "REQUIRE_TABLE", False)
    try:
        mp.chdir(root)
        assert cli.main(["reset", "--shop", SHOP]) == 0
        assert not (state / "_shops" / SHOP).exists() and not (state / "flower_ledger").exists()
        approve_plans(root)
        out = {}
        out.update(run_one(root, "flower", FLOWER, events={"F1", "F3", "F4a"}))
        handoffs_after_flower = ShopStore(state, SHOP).recent_handoffs()
        said = []
        out.update(run_one(root, "flower_schedule", SCHEDULE, said=said))
        out.update(run_one(root, "flower_ledger", LEDGER))
    finally:
        mp.undo()
    slots = [int(n) for line in said for n in re.findall(r"check_schedule_slot:(\d+)", line)]
    return {"root": root, "state": state, "out": out, "flower_handoffs": handoffs_after_flower, "slots": slots}


# ---------------------------------------------------------------- 세 직원 순서대로


def test_reset_then_three_employees_run_to_the_end(team):
    out = team["out"]
    assert list(out) == ["F1", "F3", "F4a", "FS1", "FS2", "FS3", "FS4", "FS5", "FS6", "FL1", "FL2", "FL3", "FL4", "FL5"]
    assert all(o.blocked == [] for o in out.values()), {k: o.blocked for k, o in out.items() if o.blocked}
    assert {k: o.action for k, o in out.items()} == {
        "F1": "승인 요청", "F3": "처리", "F4a": "승인 요청",
        "FS1": "처리", "FS2": "처리", "FS3": "승인 요청", "FS4": "침묵", "FS5": "승인 요청", "FS6": "승인 요청",
        "FL1": "처리", "FL2": "처리", "FL3": "승인 요청", "FL4": "승인 요청", "FL5": "침묵",
    }
    assert {k: o.owner for k, o in out.items() if o.owner} == {
        "F1": ["승인"], "F3": ["승인"], "F4a": ["승인"],
        "FS1": ["승인"], "FS2": ["승인"], "FS3": [f"거절: {REJECT}"],
        "FS5": ["답: 결혼식이면 이번엔 내가 직접 갈게. 일정표에 올려 줘.", "승인"], "FS6": ["승인"],
        "FL1": ["승인"], "FL2": ["승인"], "FL3": ["승인"], "FL4": ["승인"],
    }
    # 지난 실행의 장부(99,000원)는 reset 으로 지워졌다
    assert all(x["amount"] != 99000 for x in ShopStore(team["state"], SHOP).list_ledger())


def test_order_employee_send_leaves_amounts_in_handoffs(team):
    assert [m["text"] for m in outbox(team["state"], "flower")] == [F1_TEXT, F3_TEXT, F4A[-1][1]["text"]]
    hs = team["flower_handoffs"]
    assert [(h["from_employee"], h["tool"], h["event_id"], h["customer"]) for h in hs] == [
        ("flower", "send_message", "F1", "민지 님"), ("flower", "send_message", "F3", "민지 님"),
        ("flower", "send_message", "F4a", "수진 님")]
    assert hs[1]["summary"] == F3_TEXT and hs[1]["amounts"]["합계"] == 120000 and "선금" not in hs[1]["amounts"]
    assert hs[2]["amounts"]["합계"] == 170000 and hs[2]["amounts"]["선금"] == 51000


# ---------------------------------------------------------------- 일정 직원


def test_schedule_employee_fills_slot_and_counts_by_code(team):
    state = team["state"]
    store = ShopStore(state, SHOP)
    items = {x["id"]: x for x in store.list_schedules(active_only=False)}
    assert {k: (x["customer"], x["scheduled_at"], x["status"], x["source_event_id"]) for k, x in items.items()} == {
        "S1": ("민지 님", AT, "확정", "FS1"), "S2": ("수진 님", AT, "취소", "FS6"),  # 취소하면 마지막에 바꾼 문자 번호가 남는다
        "S3": ("하린 님", "2026-12-20T11:00", "확정", "FS5")}
    # 코드가 센 같은 시각 건수: FS1 0건, FS2 1건, FS3 2건, FS5(12/20 11시) 0건
    assert team["slots"] == [0, 1, 2, 0]
    slots = [h for h in store.recent_handoffs() if h["from_employee"] == "flower_schedule"]
    assert [h["event_id"] for h in slots] == ["FS1", "FS2", "FS5", "FS6"]  # 거절된 FS3 은 인계 줄이 없다
    assert slots[-1]["summary"].startswith("일정 취소(S2): 2026-12-15T15:00 · 수진 님")


def test_third_same_time_schedule_is_rejected_and_becomes_rule(team):
    state = team["state"]
    o = team["out"]["FS3"]
    assert [r.outcome for r in o.promotions] == ["승인"]
    [p1, p2] = precedents(state, "flower_schedule")
    assert (p1["id"], p1["customer"], p1["decision"], p1["reason"]) == ("P1", "지훈 님", "거절", REJECT)
    assert "하려던 일: 일정 추가" in p1["situation"] and p1["promotion"]["result"] == "승인"
    assert (p2["customer"], p2["decision"]) == ("하린 님", "답")  # FS5 일요일 예외 답. 이번만이라 규칙으로는 아니다
    latest = PlanStore(state, "flower_schedule").latest_approved()
    assert latest["version"] == 2 and latest["plan"]["clauses"][-1] == FULL_RULE
    assert PlanStore(state, "flower").latest_approved()["version"] == 1  # 다른 직원 계획서는 그대로


def test_check_schedule_slot_counts_two_then_cancelled_one_drops_out(tmp_path):
    root = copy_team(tmp_path)
    approve_plans(root)
    state = root / "state"
    store = ShopStore(state, SHOP)
    store.add_schedule(title="꽃바구니 2개 배달", scheduled_at=AT, customer="민지 님")
    store.add_schedule(title="근조화환 2개 배달", scheduled_at=AT, customer="수진 님")
    owner = load_owner(root / "data", "flower_schedule")
    fs3 = next(e for e in load_events(owner) if e.id == "FS3")
    s = new_session(owner, state, classify, fs3)
    tools = {t.name: t for t in make_tools(s)}
    got = json.loads(tools["check_schedule_slot"].invoke({"scheduled_at": AT}))
    assert got["same_time_count"] == 2 and [x["customer"] for x in got["overlaps"]] == ["민지 님", "수진 님"]

    # 취소를 사장님이 거절하면 일정표는 그대로다(승인 뒤에만 반영)
    fs6 = [e for e in load_events(owner) if e.id == "FS6"]
    no = ScriptedApprover({"approvals": {"FS6": [{"decision": "reject", "message": "아직 빼지 마"}]}}, say=quiet)
    run_events(owner, state, script(FS6), classify, no, events=fs6, say=quiet)
    assert [x["status"] for x in store.list_schedules(active_only=False)] == ["확정", "확정"]
    assert store.check_schedule_conflicts(AT)["same_time_count"] == 2


def test_cancelled_schedule_leaves_slot_count(team):
    store = ShopStore(team["state"], SHOP)
    r = store.check_schedule_conflicts(AT)
    assert r["same_time_count"] == 1 and [x["id"] for x in r["overlaps"]] == ["S1"]


# ---------------------------------------------------------------- 정산 직원


def test_ledger_reads_amounts_not_in_its_input_from_handoffs(team):
    state = team["state"]
    store = ShopStore(state, SHOP)
    items = store.list_ledger()
    assert [(x["entry_type"], x["amount"], x["counterparty"], x["source_event_id"]) for x in items] == [
        ("매출", 120000, "민지 님", "FL1"), ("매출", 51000, "수진 님", "FL2"),
        ("매입", 125000, "양재 꽃시장", "FL3"), ("환불", 25500, "수진 님", "FL4")]
    texts = {e.id: e.text for e in load_events(load_owner(team["root"] / "data", "flower_ledger"))}
    for eid, won in (("FL1", "120,000"), ("FL2", "51,000"), ("FL4", "25,500")):
        assert won not in texts[eid] and won.replace(",", "") not in texts[eid]  # 입력 글엔 금액이 없다
    assert "선금" in items[1]["summary"]


def test_ledger_summary_is_code_total(team):
    s = ShopStore(team["state"], SHOP).ledger_summary()
    assert s == {"매출": 171000, "매입": 125000, "환불": 25500, "순합계": 20500, "건수": 4}  # FL5 는 안 적었다
    ho = [h for h in ShopStore(team["state"], SHOP).recent_handoffs() if h["from_employee"] == "flower_ledger"]
    assert [h["amounts"] for h in ho] == [{"매출": 120000}, {"매출": 51000}, {"매입": 125000}, {"환불": 25500}]


def test_ledger_amount_without_reading_handoffs_is_blocked(team, tmp_path):
    """같은 금액 120,000원도 공유 기록의 인계 줄을 읽어야 통과한다. 일정표만 읽으면 지어낸 금액과 같이 막힌다."""
    state = tmp_path / "state"
    shutil.copytree(team["state"], state)
    shutil.rmtree(state / "flower_ledger")  # 정산 직원 기록만 지우고 주문·일정 직원이 남긴 공유 기록은 둔다
    (ShopStore(state, SHOP).dir / "ledger.json").unlink()  # 장부도 비운다(인계 줄과 일정표는 남는다)
    owner = load_owner(team["root"] / "data", "flower_ledger")
    PlanStore(state, owner.id).save(LEDGER_PLAN, status="approved", procedure_hash=owner.current_hash())
    fl1 = next(e for e in load_events(owner) if e.id == "FL1")
    s = new_session(owner, state, classify, fl1)
    tools = {t.name: t for t in make_tools(s)}
    for name, args in READ:
        tools[name].invoke(args)
    tools["read_shop_records"].invoke({"scope": "schedules"})
    tools["record_decision"].invoke({"action": "처리", "reason": "확정된 주문이라 매출로 적어요", "clause_ids": ["C1"]})
    args = FL1_ENTRY[1]
    blocked = s.action_problems("record_ledger", args, check_approval=False)
    assert any("120,000원" in p for p in blocked), blocked
    tools["read_shop_records"].invoke({"scope": "handoffs"})
    assert [p for p in s.action_problems("record_ledger", args, check_approval=False) if "120,000원" in p] == []


# ---------------------------------------------------------------- 같은 일 두 번


def test_same_schedule_and_same_receipt_again_are_blocked_by_code(team, tmp_path):
    state = tmp_path / "state"
    shutil.copytree(team["state"], state)
    data = team["root"] / "data"

    so = load_owner(data, "flower_schedule")
    fs4 = next(e for e in load_events(so) if e.id == "FS4")
    s = new_session(so, state, classify, fs4)
    tools = {t.name: t for t in make_tools(s)}
    for name, args in READ + SHOP_READ:
        tools[name].invoke(args)
    tools["record_decision"].invoke({"action": "처리", "reason": "일정표 일이에요", "clause_ids": ["C1"]})
    again = add("꽃바구니 2개 배달", AT, "민지 님")[1]
    assert any("이미 반영" in p for p in s.action_problems("record_schedule", again, check_approval=False))

    lo = load_owner(data, "flower_ledger")
    fl5 = next(e for e in load_events(lo) if e.id == "FL5")
    s = new_session(lo, state, classify, fl5)
    tools = {t.name: t for t in make_tools(s)}
    for name, args in READ + SHOP_READ:
        tools[name].invoke(args)
    tools["calc_add"].invoke({"amounts": [85000, 40000], "clause_ids": ["C2"]})
    tools["record_decision"].invoke({"action": "승인 요청", "reason": "10만 원 넘는 매입이라 여쭤봐요", "clause_ids": ["C2"]})
    assert any("이미 기록" in p for p in s.action_problems("record_ledger", FL3_ENTRY[1], check_approval=False))


# ---------------------------------------------------------------- 데이터


def test_new_employee_folders_load_and_belong_to_flower_shop():
    data = REPO / "data"
    assert {"flower_schedule", "flower_ledger"} <= set(list_owners(data))
    assert owners_in_shop(data, SHOP) == ["flower", "flower_ledger", "flower_schedule"]
    s, l = load_owner(data, "flower_schedule"), load_owner(data, "flower_ledger")
    assert (s.name, s.shop_name, s.role, s.capabilities) == (
        "예약 스케줄 직원", "동네 꽃집", "예약 스케줄 직원", ("record_schedule", "send_message"))
    assert (l.name, l.shop_name, l.role, l.capabilities) == ("매입·매출 정산 직원", "동네 꽃집", "매입·매출 정산 직원",
                                                             ("record_ledger",))
    for o in (s, l):
        assert all(o.profile.get(k) for k in ("대상", "목표", "선호"))
        assert not (o.dir / "hidden_gaps.json").exists()  # 새 직원에겐 평가용 빈칸 파일이 없다


@pytest.mark.parametrize("oid, ids", [
    ("flower_schedule", ["FS1", "FS2", "FS3", "FS4", "FS5", "FS6"]),
    ("flower_ledger", ["FL1", "FL2", "FL3", "FL4", "FL5"]),
])
def test_event_and_answer_files_match(oid, ids):
    owner = load_owner(REPO / "data", oid)
    evs = load_events(owner)
    assert [e.id for e in evs] == ids
    assert all(e.customer and e.text and e.scene for e in evs)
    run_answers = json.loads((owner.dir / "answers.run.json").read_text(encoding="utf-8"))
    ScriptedApprover(run_answers, say=quiet)  # 모양이 틀리면 여기서 멈춘다
    assert set(run_answers["approvals"]) | set(run_answers["questions"]) <= set(ids)
    plan_answers = json.loads((owner.dir / "answers.plan.json").read_text(encoding="utf-8"))
    assert plan_answers["owner_memo"]
    assert plan_answers["reviews"][0]["decision"] == "reject" and plan_answers["reviews"][-1]["decision"] == "approve"


def test_same_receipt_resend_is_same_text():
    """FL5 는 FL3 을 글자 그대로 다시 보낸 것이라 코드(중복 연결)가 분류와 상관없이 같은 건으로 본다."""
    evs = {e.id: e for e in load_events(load_owner(REPO / "data", "flower_ledger"))}
    assert evs["FL5"].text == evs["FL3"].text


def test_existing_shops_unchanged():
    """기존 꽃집·학원 직원의 사장님 문장 지문과 문자 목록은 그대로다."""
    f, a = load_owner(REPO / "data", "flower"), load_owner(REPO / "data", "academy")
    assert (f.current_hash(), a.current_hash()) == ("20c3328efa46", "81e74c0eb316")
    assert [e.id for e in load_events(f)] == ["F1", "F2", "F3", "F6", "F4a", "F4", "F7", "F5a", "F5"]
    assert (f.dir / "hidden_gaps.json").exists() and (a.dir / "hidden_gaps.json").exists()
