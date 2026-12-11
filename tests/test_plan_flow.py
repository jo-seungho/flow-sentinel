"""plan 흐름 전체를 가짜 Claude 로 돌린다: 진짜 deepagents 그래프, 진짜 멈춤·재개, LLM 호출만 가짜."""

from langchain_core.messages import AIMessage

from flow_sentinel.plan_agent import run_plan
from flow_sentinel.review import ScriptedReviewer
from flow_sentinel.storage import PlanStore, load_owner

from conftest import CASES, PLAN_V1, PLAN_V2, call, scripted


def reviewer(reviews, answers=("배달비 포함", "받는 날 기준", "물어봐")):
    """가짜 사장님 자리에 고정 답을 내는 함수를 끼운다 (Claude 호출 없음)."""
    return ScriptedReviewer(
        {"owner_memo": ["메모"], "reviews": reviews},
        answer_fn=lambda memo, draft, cases: list(answers),
        fallback=None,
        say=lambda s: None,
    )


def test_reject_then_revised_plan_approved(data_dir, tmp_path):
    owner = load_owner(data_dir, "flower")
    store = PlanStore(tmp_path / "state", "flower")
    model = scripted(
        call("read_procedure", {}, 1),
        call("ask_owner_cases", {"draft": PLAN_V1, "cases": CASES}, 2),
        call("submit_plan", {"plan": PLAN_V1}, 3),
        call("submit_plan", {"plan": PLAN_V2}, 4),
        AIMessage(content="끝"),
    )
    result = run_plan(
        owner, store, model,
        reviewer([{"decision": "reject", "message": "선금은 내가 볼게"}, {"decision": "approve"}]),
        say=lambda s: None,
    )

    assert result.rejected_versions == [1]
    assert result.approved_version == 2
    v1, v2 = store.versions()
    assert v1["status"] == "rejected" and v1["reason"] == "선금은 내가 볼게"
    assert v2["status"] == "approved"
    assert v2["plan"]["clauses"][1]["owner_approval"] is True
    assert v2["procedure_hash"] == owner.current_hash()
    assert [qa["answer"] for qa in v2["case_answers"]] == ["배달비 포함", "받는 날 기준", "물어봐"]


def test_submit_before_cases_is_refused_by_code(data_dir, tmp_path):
    """사례 질문 없이 바로 제출하면 사장님께 보여주지도 않고 코드가 돌려보낸다(버전도 안 생김)."""
    owner = load_owner(data_dir, "flower")
    store = PlanStore(tmp_path / "state", "flower")
    model = scripted(
        call("read_procedure", {}, 1),
        call("submit_plan", {"plan": PLAN_V1}, 2),  # 순서 위반
        call("ask_owner_cases", {"draft": PLAN_V1, "cases": CASES}, 3),
        call("submit_plan", {"plan": PLAN_V1}, 4),
        AIMessage(content="끝"),
    )
    result = run_plan(owner, store, model, reviewer([{"decision": "approve"}]), say=lambda s: None)

    assert result.approved_version == 1  # 코드 거부는 번호를 안 먹는다
    assert result.rejected_versions == []
    assert len(store.versions()) == 1


def test_wrong_case_count_is_refused(data_dir, tmp_path):
    owner = load_owner(data_dir, "flower")
    store = PlanStore(tmp_path / "state", "flower")
    model = scripted(
        call("read_procedure", {}, 1),
        call("ask_owner_cases", {"draft": PLAN_V1, "cases": CASES[:2]}, 2),  # 2개뿐
        call("ask_owner_cases", {"draft": PLAN_V1, "cases": CASES}, 3),
        call("submit_plan", {"plan": PLAN_V1}, 4),
        AIMessage(content="끝"),
    )
    result = run_plan(owner, store, model, reviewer([{"decision": "approve"}]), say=lambda s: None)
    assert result.approved_version == 1
    assert len(store.versions()[0]["case_answers"]) == 3


def test_procedure_changed_during_review_is_not_saved(data_dir, tmp_path):
    """승인 직전에 사장님 문장이 바뀌면 옛 문장 기준 계획서는 저장하지 않는다."""
    owner = load_owner(data_dir, "flower")
    store = PlanStore(tmp_path / "state", "flower")

    class ChangingReviewer:
        def answer_cases(self, draft, cases):
            return ["a", "b", "c"]

        def review_plan(self, plan):
            owner.procedure_path.write_text("완전히 다른 문장", encoding="utf-8")
            return "approve", ""

    model = scripted(
        call("read_procedure", {}, 1),
        call("ask_owner_cases", {"draft": PLAN_V1, "cases": CASES}, 2),
        call("submit_plan", {"plan": PLAN_V1}, 3),
        AIMessage(content="끝"),
    )
    result = run_plan(owner, store, model, ChangingReviewer(), say=lambda s: None)
    assert result.approved_version is None
    assert store.versions() == []
