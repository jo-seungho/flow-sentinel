"""카드 35: '이 직원이 일하는 순서' 상자. 계획서와 직원 능력만으로 코드가 그리는지, 화면과 매뉴얼이 같은 결과를 쓰는지 본다."""

from judge_fixtures import fake_classifier, setup_shop
from test_manual import owner_doc, root  # noqa: F401  (root 는 pytest fixture)

from flow_sentinel.storage import PlanStore, load_owner
from flow_sentinel.web import WebApp
from flow_sentinel.workflow import work_flow

PLAN = {"summary": "s", "open_questions": ["일요일 배달은?", "전날 취소 환불은?"], "clauses": [
    {"id": "C1", "when": "a", "then": "b", "owner_approval": True, "source": "문장"},
    {"id": "C2", "when": "c", "then": "d", "owner_approval": False, "source": "문장"},
    {"id": "C3", "when": "e", "then": "f", "owner_approval": True, "source": "사례 답"},
]}


def counts(flow):
    return {r["key"]: r["count"] for r in flow["routes"]}


def test_counts_come_from_the_plan():
    flow = work_flow(["send_message"], PLAN)
    assert counts(flow) == {"approval": 2, "plain": 1, "ask": 2, "silent": None}
    assert next(r for r in flow["routes"] if r["key"] == "ask")["items"] == PLAN["open_questions"]
    assert len(flow["steps"]) == 6 and flow["route_step"] == 4 and flow["note"] is None


def test_no_plan_shows_steps_without_counts():
    flow = work_flow(["send_message"], None)
    assert len(flow["steps"]) == 6
    assert counts(flow) == {"approval": None, "plain": None, "ask": None, "silent": None}
    assert "모든 문자를 사장님께 먼저 물어요" in flow["note"]
    assert "낡았어요" in work_flow(["send_message"], PLAN, stale=True)["note"]


def test_last_step_follows_what_the_employee_can_do():
    msg = work_flow(["send_message"], PLAN)["steps"]
    sched = work_flow(["record_schedule", "send_message"], PLAN)["steps"]
    ledger = work_flow(["record_ledger"], PLAN)["steps"]
    assert msg[-1].startswith("사장님이 승인하면 손님에게 문자를 보내요.") and "공유 기록" not in msg[0]
    assert sched[-1].startswith("사장님이 승인하면 손님에게 문자를 보내거나 가게 일정표에 올려요.") and "공유 기록" in sched[0]
    assert sched[4].startswith("손님에게 보낼 답장 초안 또는 가게 일정표에 올릴 일정을 올리면")
    assert ledger[-1].startswith("사장님이 승인하면 가게 장부에 적어요.") and "답장" not in " ".join(ledger)
    assert ledger[4].startswith("가게 장부에 적을 내용을 올리면")


def test_thanks_setting_changes_the_silent_path():
    off = work_flow(["send_message"], PLAN)["routes"][-1]["note"]
    on = work_flow(["send_message"], PLAN, settings={"thanks_reply": True})["routes"][-1]["note"]
    assert "감사·잡담일 때" in off and "짧은 답장 초안" in on
    # 문자를 못 보내는 직원은 설정이 켜져 있어도 감사 답장이 없다
    assert "감사·잡담일 때" in work_flow(["record_ledger"], PLAN, settings={"thanks_reply": True})["routes"][-1]["note"]


def test_screen_state_uses_the_flow(tmp_path):
    _, state, _ = setup_shop(tmp_path, "flower")
    s = WebApp(tmp_path, lambda: None, lambda m: fake_classifier, owner_ids=["flower"]).state("flower")
    plan = PlanStore(state, "flower").latest_approved()["plan"]
    assert s["workflow"] == work_flow(s["owner"]["capabilities"], plan, settings=s["settings"])


def test_manual_uses_the_same_flow(root):  # noqa: F811
    doc = owner_doc(root)
    owner = load_owner(root / "data", "flower", root / "state")
    plan = PlanStore(root / "state", "flower").latest_approved()["plan"]
    flow = work_flow(owner.capabilities, plan)
    assert "## 3. 일하는 순서" in doc
    for i, step in enumerate(flow["steps"], 1):
        assert f"{i}. {step}" in doc
    n_app = sum(1 for c in plan["clauses"] if c["owner_approval"])
    assert f"   - 사장님 승인 규칙 (이 계획서의 규칙 {n_app}개): " in doc
    assert f"   - 계획서대로 처리 (이 계획서의 규칙 {len(plan['clauses']) - n_app}개): " in doc
    assert f"   - 사장님께 먼저 묻기 (아직 정하지 않은 것 {len(plan['open_questions'])}개): " in doc
