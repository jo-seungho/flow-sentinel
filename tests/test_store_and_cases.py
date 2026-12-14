# 가게 자료(store.md)를 계획서 AI가 같이 읽는지, 사례 질문 개수(3~6개) 제한이 맞는지 확인하는 테스트
from flow_sentinel.plan_agent import PlanSession, make_tools
from flow_sentinel.storage import PlanStore, load_owner

from conftest import PLAN_V1


def _tools(data_dir, tmp_path):
    owner = load_owner(data_dir, "flower")
    s = PlanSession(owner=owner, store=PlanStore(tmp_path / "state", "flower"))
    return owner, s, {t.name: t for t in make_tools(s)}


def test_가게_자료를_문장과_같이_읽고_바뀌면_지문도_바뀜(data_dir, tmp_path):
    owner, s, tools = _tools(data_dir, tmp_path)
    before = owner.current_hash()
    assert "가게 자료" not in tools["read_procedure"].invoke({})  # 자료가 없으면 예전과 같다
    (owner.dir / "store.md").write_text("초코 케이크 1호 35,000원 / 2호 45,000원\n기본 레터링 무료\n", encoding="utf-8")
    text = tools["read_procedure"].invoke({})
    assert "[가게 자료 (사장님이 준 원문)]" in text and "2호 45,000원" in text
    assert owner.current_hash() != before  # 가격표가 바뀌면 옛 계획서는 낡은 것(stale)


def test_사례_질문은_3개에서_6개(data_dir, tmp_path):
    _, s, tools = _tools(data_dir, tmp_path)
    tools["read_procedure"].invoke({})
    cases = lambda n: [{"question": f"사례 {i}?", "why": "없음"} for i in range(n)]  # noqa: E731
    assert tools["ask_owner_cases"].invoke({"draft": PLAN_V1, "cases": cases(2)}).startswith("거부")
    assert tools["ask_owner_cases"].invoke({"draft": PLAN_V1, "cases": cases(7)}).startswith("거부")
    assert s.case_answers == []


def test_사례_질문_6개는_받아서_계획서에_반영(data_dir, tmp_path):
    from langchain_core.messages import AIMessage

    from conftest import call, scripted
    from flow_sentinel.plan_agent import run_plan
    from flow_sentinel.review import ScriptedReviewer

    owner = load_owner(data_dir, "flower")
    store = PlanStore(tmp_path / "state", "flower")
    six = [{"question": f"사례 {i}?", "why": "없음"} for i in range(6)]
    model = scripted(call("read_procedure", {}, 1), call("ask_owner_cases", {"draft": PLAN_V1, "cases": six}, 2),
                     call("submit_plan", {"plan": PLAN_V1}, 3), AIMessage(content="끝"))
    rv = ScriptedReviewer({"owner_memo": ["메모"], "reviews": [{"decision": "approve"}]},
                          answer_fn=lambda memo, draft, cases: [f"답 {i}" for i in range(len(cases))],
                          fallback=None, say=lambda _: None)
    res = run_plan(owner, store, model, rv, say=lambda _: None)
    assert res.approved_version == 1 and len(store.latest_approved()["case_answers"]) == 6
