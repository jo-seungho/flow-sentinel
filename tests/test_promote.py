"""판례를 계획서 규칙으로 올리기 (승인 화면 거절·취소 → "규칙으로 넣을까요?" → 새 계획서 안 → 사장님 고름).

Claude 호출 없음. 판단 에이전트와 계획서 에이전트를 같은 '대본대로 도구를 부르는 가짜 모델'로 차례로 돌린다.
여기서 고정하는 건
- 판례가 저절로 규칙이 되지 않는다(사장님이 '네'를 두 번 골라야 계획서가 바뀐다),
- 조항을 지우거나 출처 표시 없이 고친 안은 사장님께 보여주지도 않는다,
- 고른 새 계획서로 다음 메시지를 판단한다.
"""

import copy
import json

from conftest import call, scripted
from judge_fixtures import FLOWER_PLAN, fake_classifier, setup_shop
from langchain_core.messages import AIMessage
from test_run import F4, F4A, F5, F5A, Owner, history, pick

from flow_sentinel.promote import diff_problems, plan_diff
from flow_sentinel.runner import InteractiveApprover, ScriptedApprover, run_events
from flow_sentinel.storage import PlanStore, plan_status

RULE = {"id": "C6", "when": "단골 손님이 당일 취소하면", "then": "선금의 반을 환불해 준다",
        "owner_approval": True, "source": "판례"}


def promoted_plan(*extra):
    p = copy.deepcopy(FLOWER_PLAN)
    p["clauses"] += list(extra)
    return p


GOOD = promoted_plan(RULE)
DELETES_C4 = {**GOOD, "clauses": [c for c in GOOD["clauses"] if c["id"] != "C4"]}
UNTAGGED = promoted_plan({**RULE, "source": "문장"})


def steps(*pairs):
    return list(pairs)


def run_script(*chunks):
    """판단·계획서 에이전트가 차례로 쓰는 대본. 묶음마다 끝에 '끝' 메시지를 붙인다."""
    msgs, i = [], 0
    for chunk in chunks:
        for name, args in chunk:
            msgs.append(call(name, args, i))
            i += 1
        msgs.append(AIMessage(content="끝"))
    return scripted(*msgs)


PROMOTE_OK = [("read_approved_plan", {}), ("read_precedent", {}), ("submit_plan", {"plan": GOOD})]


class Boss(Owner):
    """테스트 사장님: 거절 뒤 '규칙으로 넣을까요?'와 '이 안으로 쓸까요?'에 정해 둔 답을 한다."""

    def __init__(self, answers, promote=False, review="approve"):
        super().__init__(answers)
        self.promote, self.review = promote, review
        self.views = []

    def ask_promote(self, req, pid):
        return self.promote

    def review_promotion(self, view):
        self.views.append(view)
        return self.review


def precedents(state):
    return json.loads((state / "flower" / "precedents.json").read_text(encoding="utf-8"))


def test_yes_yes_makes_new_plan_and_next_message_uses_it(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    boss = Boss({"F4a": [("approve", "")], "F4": [("reject", "단골은 당일 취소해도 반액 환불해줘")]}, promote=True)
    bad_first = [("read_approved_plan", {}), ("read_precedent", {}),
                 ("submit_plan", {"plan": DELETES_C4}), ("submit_plan", {"plan": GOOD})]
    f5_new_rule = F5[:-1] + [("record_decision", {"action": "처리", "reason": "단골 당일 취소라 C6대로 반액 안내",
                                                   "clause_ids": ["C6"]})]
    res = run_events(owner, state, run_script(F4A, F4, bad_first, F5A, f5_new_rule), fake_classifier, boss,
                     events=pick(ev, "F4a", "F4", "F5a", "F5"), say=lambda _: None)
    out = {o.event_id: o for o in res.outcomes}

    # 조항을 지운 첫 안은 사장님께 안 보여줬고, 고친 안 하나만 보여줬다. 화면엔 바뀐 조항(C6)만.
    assert len(boss.views) == 1
    v = boss.views[0]
    assert [c["id"] for c in v.added] == ["C6"] and v.changed == [] and v.precedent["id"] == "P1"
    # 새 계획서 2안: 승인, 문장 지문은 그대로라 낡음 아님, 어느 판례에서 왔는지 남음
    store = PlanStore(state, "flower")
    new = store.latest_approved()
    assert new["version"] == 2 and new["promoted_from"] == "P1"
    assert new["plan"]["clauses"][-1] == RULE
    assert plan_status(owner, store) == {**plan_status(owner, store), "approved_version": 2, "stale": False}
    # 판례에 두 번의 답이 남는다
    assert precedents(state)[0]["promotion"]["answer"] == "네"
    assert precedents(state)[0]["promotion"]["result"] == "승인" and precedents(state)[0]["promotion"]["plan_version"] == 2
    assert [p.line() for p in out["F4"].promotions] == ["P1 → 계획서 2안"]
    # 판례 자체(사람 판정)는 그대로, 판단 기록도 그대로
    assert precedents(state)[0]["reason"] == "단골은 당일 취소해도 반액 환불해줘"
    assert any(d["action"] == "사장님 거절" for d in history(state, "flower")["decisions"])
    # 다음 메시지(F5)는 새 계획서로 판단한다: C6 를 인용해도 '없는 조항'으로 막히지 않는다
    assert out["F5"].action == "처리" and history(state, "flower")["decisions"][-1]["clause_ids"] == ["C6"]


def test_without_promotion_new_rule_clause_does_not_exist(tmp_path):
    """대조군: 규칙으로 안 올렸으면 C6 는 없는 조항이라 코드가 판단 기록을 거부한다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    boss = Boss({"F4a": [("approve", "")], "F4": [("reject", "단골은 반액")]}, promote=False)
    f5_new_rule = F5[:-1] + [("record_decision", {"action": "처리", "reason": "C6", "clause_ids": ["C6"]})]
    res = run_events(owner, state, run_script(F4A, F4, F5A, f5_new_rule), fake_classifier, boss,
                     events=pick(ev, "F4a", "F4", "F5a", "F5"), say=lambda _: None)
    assert res.outcomes[-1].action == "물음" and "[코드]" in res.outcomes[-1].reason


def test_no_keeps_plan_and_precedent_only(tmp_path):
    """F4 '이번만 반액' 같은 그 손님 그때 사정의 예외: 아니요 → 계획서 그대로, 판례로만."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    boss = Boss({"F4a": [("approve", "")], "F4": [("reject", "단골이라 이번만 반액")]}, promote=False)
    res = run_events(owner, state, run_script(F4A, F4, F5A, F5), fake_classifier, boss,
                     events=pick(ev, "F4a", "F4", "F5a", "F5"), say=lambda _: None)
    assert PlanStore(state, "flower").latest_approved()["version"] == 1
    assert len(PlanStore(state, "flower").versions()) == 1
    assert precedents(state)[0]["promotion"]["answer"] == "아니요" and "result" not in precedents(state)[0]["promotion"]
    assert boss.views == [] and all(o.promotions == [] for o in res.outcomes)


def test_owner_rejects_new_plan_keeps_current_one(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    boss = Boss({"F4a": [("approve", "")], "F4": [("reject", "단골은 반액")]}, promote=True, review="reject")
    retry = PROMOTE_OK + [("submit_plan", {"plan": GOOD})]  # 거절당하고 또 내려 함
    run_events(owner, state, run_script(F4A, F4, retry), fake_classifier, boss,
               events=pick(ev, "F4a", "F4"), say=lambda _: None)
    store = PlanStore(state, "flower")
    assert store.latest_approved()["version"] == 1  # 승인본은 그대로
    assert [(v["version"], v["status"]) for v in store.versions()] == [(1, "approved"), (2, "rejected")]
    assert len(boss.views) == 1  # 다시 낸 안은 묻지도 않았다
    assert precedents(state)[0]["promotion"]["result"] == "거절"


def test_stale_plan_is_not_promoted(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    boss = Boss({"F4a": [("approve", "")], "F4": [("reject", "단골은 반액")]}, promote=True)
    run_events(owner, state, run_script(F4A), fake_classifier, boss, events=pick(ev, "F4a"), say=lambda _: None)
    (owner.dir / "procedure.md").write_text(owner.procedure_path.read_text(encoding="utf-8") + "\n새 문장", encoding="utf-8")
    # 문장이 바뀌면 F4 발송부터 막히니, 판례·승격만 직접 확인한다
    from flow_sentinel.history import PrecedentStore
    from flow_sentinel.promote import promote_precedent

    pid = PrecedentStore(state, "flower").add(customer="수진 님", case_id="F4a", situation="당일 취소", decision="거절", reason="반액")
    r = promote_precedent(owner, state, run_script(PROMOTE_OK), boss, pid, event_id="F4", say=lambda _: None)
    assert r.outcome == "낡은 계획서" and boss.views == []
    assert len(PlanStore(state, "flower").versions()) == 1


def test_diff_rules():
    assert diff_problems(FLOWER_PLAN, GOOD) == []
    assert any("지우지 않는다" in p for p in diff_problems(FLOWER_PLAN, DELETES_C4))
    assert any("C6" in p and "판례" in p for p in diff_problems(FLOWER_PLAN, UNTAGGED))
    assert any("바뀐 조항이 없다" in p for p in diff_problems(FLOWER_PLAN, FLOWER_PLAN))
    # 기존 조항을 고치는 것도 되지만, 출처를 '판례'로 바꿔야 한다
    edited = copy.deepcopy(FLOWER_PLAN)
    edited["clauses"][3] = {**edited["clauses"][3], "then": "환불 불가. 단골이면 반액", "source": "판례"}
    assert diff_problems(FLOWER_PLAN, edited) == []
    assert [o["id"] for o, _ in plan_diff(FLOWER_PLAN, edited)["changed"]] == ["C4"]
    sneaky = copy.deepcopy(FLOWER_PLAN)
    sneaky["clauses"][1]["then"] = "선금 없이 진행"  # 출처 표시 없이 몰래 고침
    assert any("C2" in p for p in diff_problems(FLOWER_PLAN, promoted_plan(RULE) | {"clauses": sneaky["clauses"] + [RULE]}))


# ---------------- 답 파일·터미널 ----------------


def test_answer_file_promote_and_review(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    data = {"approvals": {"F4a": [{"decision": "approve"}],
                          "F4": [{"decision": "reject", "message": "단골은 반액", "promote": True, "promote_review": "approve"}]}}
    shown = []
    boss = ScriptedApprover(data, say=shown.append)
    res = run_events(owner, state, run_script(F4A, F4, PROMOTE_OK), fake_classifier, boss,
                     events=pick(ev, "F4a", "F4"), say=lambda _: None)
    assert any("규칙으로 반영해서 새 계획서를 만들까요? → 네" in x for x in shown)
    assert any("+ 새 규칙  규칙 6: " in x for x in shown)  # 터미널에도 번호 대신 조항 이름 (카드 35)
    assert res.outcomes[-1].promotions[0].version == 2


def test_answer_file_without_review_holds(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    data = {"approvals": {"F4a": [{"decision": "approve"}],
                          "F4": [{"decision": "reject", "message": "단골은 반액", "promote": True}]}}
    res = run_events(owner, state, run_script(F4A, F4, PROMOTE_OK), fake_classifier,
                     ScriptedApprover(data, say=lambda _: None), events=pick(ev, "F4a", "F4"), say=lambda _: None)
    assert res.outcomes[-1].promotions[0].outcome == "보류"
    assert PlanStore(state, "flower").latest_approved()["version"] == 1


def test_answer_file_shape_is_checked():
    import pytest

    bad = [
        {"F1": [{"decision": "approve", "promote": True}]},  # 승인엔 판례가 없다
        {"F1": [{"decision": "reject", "message": "x", "promote": "yes"}]},  # true/false 만
        {"F1": [{"decision": "reject", "message": "x", "promote_review": "approve"}]},  # promote 없이
    ]
    for approvals in bad:
        with pytest.raises(SystemExit):
            ScriptedApprover({"approvals": approvals})


def test_terminal_owner_only_picks(tmp_path):
    """사장님은 y/n 만 누른다: 거절 → 사유 → 규칙으로? y → (새 안) 이걸로? y."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    typed, shown = iter(["n", "단골은 반액", "y", "y"]), []
    human = InteractiveApprover(ask=lambda _: next(typed), say=shown.append)
    boss = ScriptedApprover({"approvals": {"F4a": [{"decision": "approve"}]}}, ask_ids={"F4"}, interactive=human,
                            say=lambda _: None)
    res = run_events(owner, state, run_script(F4A, F4, PROMOTE_OK), fake_classifier, boss,
                     events=pick(ev, "F4a", "F4"), say=lambda _: None)
    assert any("이번 판례(P1)를 규칙으로 반영해서 새 계획서를 만들까요?" in x for x in shown)
    assert any("사장님 결정을 규칙으로 · 1번 결정" in x for x in shown)
    assert res.outcomes[-1].promotions[0].line() == "P1 → 계획서 2안"
