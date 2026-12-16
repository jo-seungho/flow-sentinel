# 화면에서 계획서 만들기를 취소하는 길을 확인하는 테스트
"""화면에서 계획서 만들기를 취소하는 길(사례 질문 카드, 계획서 승인 카드). Claude 호출 없음.

사장님이 계획서를 만들다 문장을 잘못 쓴 걸 알면 [취소]로 바로 멈춘다.
여기서 고정하는 건
- 취소하면 만들던 안은 승인본이 되지 않고, 화면은 다시 일을 받을 수 있다,
- 가게·사장님 문장·가게 자료는 그대로고, 전에 승인한 계획서가 있으면 그걸로 계속 일한다,
- 취소는 다음 계획서 만들기에 남지 않는다,
- 계획서 취소 답은 계획서 카드에서만 받는다(손님 답장 승인 카드의 '취소'와는 다른 일).
"""

from pathlib import Path

import pytest
from conftest import CASES, PLAN_V1, call, scripted
from judge_fixtures import fake_classifier
from langchain_core.messages import AIMessage
from test_run import F4A
from test_web import script, wait, web_shop

from flow_sentinel.plan_agent import PlanCancelled, run_plan
from flow_sentinel.storage import PlanStore, load_owner
from flow_sentinel.web import UserError, WebApp

CANCEL_LINE = "사장님이 계획서 만들기를 취소했어요"
PLAN_RUN = [("read_procedure", {}), ("ask_owner_cases", {"draft": PLAN_V1, "cases": CASES}), ("submit_plan", {"plan": PLAN_V1})]


def cancelled_then(n: int, *after_chunks):
    """앞 n개 도구만 부르다 취소되는 계획서 실행 + 그 뒤 일의 대본.
    취소 뒤엔 모델을 더 부르지 않으니, 취소된 실행엔 '끝' 말을 넣지 않는다."""
    first = [call(name, args, 100 + i) for i, (name, args) in enumerate(PLAN_RUN[:n])]
    return scripted(*first, *script(*after_chunks).messages)


def files(root: Path) -> dict[str, bytes]:
    """폴더 아래 파일 내용 전부 (취소 전후로 가게 파일이 그대로인지 비교용)."""
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_engine_stops_cleanly_when_owner_cancels(data_dir, tmp_path):
    """엔진: 사장님 역할이 취소 신호(PlanCancelled)를 올리면 run_plan 이 받아서 결과에 취소를 적고 끝난다."""
    owner = load_owner(data_dir, "flower")
    store = PlanStore(tmp_path / "state", "flower")

    class CancellingReviewer:
        def answer_cases(self, draft, cases):
            raise PlanCancelled()

        def review_plan(self, plan):
            raise AssertionError("사례 질문에서 취소했으니 계획서 승인은 묻지 않는다")

    said = []
    model = scripted(call("read_procedure", {}, 1), call("ask_owner_cases", {"draft": PLAN_V1, "cases": CASES}, 2))
    result = run_plan(owner, store, model, CancellingReviewer(), say=said.append)
    assert result.cancelled and result.approved_version is None and result.rejected_versions == []
    assert store.versions() == []
    assert any(CANCEL_LINE in s for s in said)


def test_cancel_on_cases_card_keeps_new_shop_and_its_writing(tmp_path, data_dir):
    model = cancelled_then(2)
    app = WebApp(tmp_path, lambda: model, lambda m: fake_classifier, owner_ids=["flower"])
    oid = app.create_shop({"name": "동네 세탁소", "procedure": "와이셔츠는 다음 날 찾아가요.", "store": "와이셔츠 3,000원"})
    card = wait(app, oid)["pending"]
    assert card["kind"] == "cases"
    before = files(tmp_path / "state" / "new_shops")

    app.answer(oid, {"id": card["id"], "cancel_plan": True})
    s = wait(app, oid)
    assert s["busy"] is None and s["pending"] is None and not s["plan_running"] and s["error"] is None
    assert s["plan"] is None and s["plan_versions"] == []  # 승인본도, 저장된 안도 없다 (초안은 버렸다)
    assert CANCEL_LINE in "\n".join(s["plan_log"])
    # 가게·사장님 문장·가게 자료는 그대로
    assert oid in [x["id"] for x in s["shops"]]
    assert files(tmp_path / "state" / "new_shops") == before
    assert s["procedure"] == "와이셔츠는 다음 날 찾아가요."
    # 승인된 계획서가 없으니 문자는 아직 못 받고, 문장은 고칠 수 있다
    with pytest.raises(UserError, match="승인된 계획서가 없어요"):
        app.receive_message(oid, {"customer": "손님", "text": "내일 찾을 수 있나요?"})
    app.edit_procedure(oid, {"procedure": "와이셔츠는 이틀 뒤 찾아가요."})
    assert app.state(oid)["procedure"] == "와이셔츠는 이틀 뒤 찾아가요."


def test_cancel_on_plan_review_card_never_approves_that_plan(tmp_path, data_dir):
    model = script(PLAN_RUN)
    app = WebApp(tmp_path, lambda: model, lambda m: fake_classifier, owner_ids=["flower"])
    before = files(tmp_path / "data")
    app.make_plan("flower")
    card = wait(app)["pending"]
    app.answer("flower", {"id": card["id"], "answers": ["배달비 포함", "받는 날 기준", "물어봐"]})
    card = wait(app)["pending"]
    assert card["kind"] == "plan_review"

    app.answer("flower", {"id": card["id"], "cancel_plan": True})
    s = wait(app)
    assert s["busy"] is None and s["pending"] is None and not s["plan_running"] and s["error"] is None
    assert s["plan"] is None and PlanStore(tmp_path / "state", "flower").latest_approved() is None
    # 그 안은 '거절'로만 남는다. 사유 칸에 취소했다고 적어 둔다
    assert s["plan_versions"] == [{"version": 1, "status": "rejected", "promoted_from": None, "reason": CANCEL_LINE}]
    assert CANCEL_LINE in "\n".join(s["plan_log"])
    assert files(tmp_path / "data") == before


def test_cancel_keeps_previous_approved_plan_for_messages(tmp_path):
    model = cancelled_then(3, F4A)
    app = web_shop(tmp_path, model)  # 꽃집, 계획서 1안 승인된 상태
    app.make_plan("flower")
    card = wait(app)["pending"]
    app.answer("flower", {"id": card["id"], "answers": ["가", "나", "다"]})
    card = wait(app)["pending"]
    app.answer("flower", {"id": card["id"], "cancel_plan": True})
    s = wait(app)
    assert s["plan"]["version"] == 1 and not s["plan"]["stale"]
    assert PlanStore(tmp_path / "state", "flower").latest_approved()["version"] == 1
    assert [v["status"] for v in s["plan_versions"]] == ["approved", "rejected"]

    # 손님 문자는 계속 1안으로 판단한다
    app.next_event("flower")
    card = wait(app)["pending"]
    assert card["kind"] == "send" and card["event"]["id"] == "F4a" and card["version"] == 1


def test_make_plan_again_after_cancel_is_approved(tmp_path, data_dir):
    model = cancelled_then(2, PLAN_RUN)
    app = WebApp(tmp_path, lambda: model, lambda m: fake_classifier, owner_ids=["flower"])
    app.make_plan("flower")
    app.answer("flower", {"id": wait(app)["pending"]["id"], "cancel_plan": True})
    assert wait(app)["busy"] is None

    app.make_plan("flower")
    card = wait(app)["pending"]
    assert card["kind"] == "cases"
    app.answer("flower", {"id": card["id"], "answers": ["배달비 포함", "받는 날 기준", "물어봐"]})
    app.answer("flower", {"id": wait(app)["pending"]["id"], "decision": "approve"})
    s = wait(app)
    assert s["plan"]["version"] == 1 and [v["status"] for v in s["plan_versions"]] == ["approved"]
    assert CANCEL_LINE not in "\n".join(s["plan_log"])  # 새로 만든 과정엔 지난 취소가 안 남는다
    v1 = PlanStore(tmp_path / "state", "flower").latest_approved()
    assert [qa["answer"] for qa in v1["case_answers"]] == ["배달비 포함", "받는 날 기준", "물어봐"]


def test_plan_cancel_answer_only_on_plan_cards(tmp_path):
    app = web_shop(tmp_path, script(F4A))
    app.next_event("flower")
    card = wait(app)["pending"]
    assert card["kind"] == "send"
    with pytest.raises(UserError, match="승인·거절·취소 중 하나"):  # 손님 답장 승인 카드엔 계획서 취소 답이 안 맞는다
        app.answer("flower", {"id": card["id"], "cancel_plan": True})
    assert wait(app)["pending"]["id"] == card["id"]  # 카드는 그대로 남아 다시 답할 수 있다
    app.answer("flower", {"id": card["id"], "decision": "approve"})
    s = wait(app)
    assert s["busy"] is None and s["events"][-1]["sent"]
