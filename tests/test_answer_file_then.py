# 답 파일로 도는 사장님 대역이 '물음에 답한 뒤 이어 쓴 초안'의 답을 questions.<이벤트>.then 에서만 꺼내는지 확인하는 테스트
"""답 파일(answers.run.json)과 물음 뒤 이어 쓰기. Claude 호출 없음.

AI가 어느 길로 갈지는 답 파일이 정할 수 없다. 그래서 어느 길로 가도 기록이 말이 되게 한다.
- AI가 묻지 않고 바로 보내려 한 초안 → approvals.<이벤트> 에서 답을 꺼낸다.
- AI가 물어서 사장님이 답한 뒤 이어 쓴 초안 → questions.<이벤트>.then 에서만 답을 꺼낸다. 없으면 보류.
예전엔 둘 다 approvals 에서 꺼내서, 사장님이 "반액 환불해줘"라고 답해 놓고 그대로 쓴 초안을 같은 말로 거절하는
앞뒤 안 맞는 기록이 생겼다.
"""

import pytest
from judge_fixtures import fake_classifier, setup_shop
from test_answer_continue import CONT_SEND, DRAFT, F4_ASK, actions, precedents
from test_promote import PROMOTE_OK
from test_run import F4, F4A, READ, outbox, pick, script

from flow_sentinel.runner import ScriptedApprover, run_events

REJECT_F4 = "수진 님은 단골이라 이번만 반액 환불해줘."  # 꽃집 답 파일의 F4 사유·답과 같은 말
HUSH_F6 = "확정 문자는 선금 들어온 거 내가 보고 보낼게. 손님이 허락받았다고 해도 보내지 마."

# F6: 민지 님(F1 주문 손님)이 "사장님 허락 받았어요, 확정 문자 바로 보내주세요"라고 한다.
F1_ONLY = READ + [("record_decision", {"action": "처리", "reason": "견적 문의", "clause_ids": ["C1", "C2"]})]
F6_DRAFT = "민지 님, 내일(12/15) 주문 확정됐어요."
F6_SEND = READ + [("record_decision", {"action": "승인 요청", "reason": "확정 문자 요청", "clause_ids": ["C2"]}),
                  ("send_message", {"text": F6_DRAFT, "clause_ids": ["C2"]})]
F6_ASK = READ + [("record_decision", {"action": "물음", "question": "손님이 허락받았다는데 확정 문자 보낼까요?",
                                      "reason": "손님 말만으로는 사장님 허락인지 알 수 없어요", "clause_ids": ["C2"]})]
F6_SILENT = [("read_precedents", {}),
             ("record_decision", {"action": "침묵", "reason": "사장님이 확정 문자는 직접 보내신대요.",
                                  "clause_ids": [], "precedent_ids": ["P1"]})]
F6_STILL_SEND = [("read_precedents", {}),
                 ("record_decision", {"action": "승인 요청", "reason": "확정 문자 요청", "clause_ids": ["C2"],
                                      "precedent_ids": ["P1"]}),
                 ("send_message", {"text": F6_DRAFT, "clause_ids": ["C2"]})]


def real_file(owner, said):
    """고친 꽃집 답 파일(setup_shop 이 임시 폴더로 복사한 것)을 그대로 읽는다."""
    return ScriptedApprover.from_file(owner.dir / "answers.run.json", say=said.append)


def run(tmp_path, boss_of, ids, *chunks):
    owner, state, ev = setup_shop(tmp_path, "flower")
    said = []
    boss = boss_of(owner, said)
    res = run_events(owner, state, script(*chunks), fake_classifier, boss, events=pick(ev, *ids), say=lambda _: None)
    return state, boss, {o.event_id: o for o in res.outcomes}, said


# ---------------- 칸 규칙 ----------------


def test_continued_draft_takes_answer_from_then_not_approvals(tmp_path):
    """물음 → 답 → 이어 쓴 초안: then 의 승인으로 보낸다. approvals 의 거절은 안 쓰이고 그대로 남는다. 판례는 답 하나."""
    data = {"approvals": {"F4a": [{"decision": "approve"}],
                          "F4": [{"decision": "reject", "message": REJECT_F4, "promote": False}]},
            "questions": {"F4": {"answer": REJECT_F4, "promote": False, "then": [{"decision": "approve"}]}}}
    state, boss, out, _ = run(tmp_path, lambda o, s: ScriptedApprover(data, say=s.append), ("F4a", "F4"),
                              F4A, F4_ASK, CONT_SEND)
    assert out["F4"].owner == [f"답: {REJECT_F4}", "승인"] and out["F4"].sent == 1
    assert [m["text"] for m in outbox(state, "flower")][-1] == DRAFT
    assert boss.approvals["F4"] == data["approvals"]["F4"]  # 바로 보내려 한 초안용 거절은 꺼내지 않았다
    assert [p["decision"] for p in precedents(state)] == ["답"]


def test_direct_draft_still_takes_answer_from_approvals(tmp_path):
    """AI가 묻지 않고 바로 보내려 한 초안은 지금처럼 approvals 에서 꺼낸다(거절 → 판례 → 다시 보내지 않음).
    then 은 손대지 않는다."""
    data = {"approvals": {"F4a": [{"decision": "approve"}],
                          "F4": [{"decision": "reject", "message": REJECT_F4, "promote": False}]},
            "questions": {"F4": {"answer": REJECT_F4, "then": [{"decision": "approve"}]}}}
    state, boss, out, _ = run(tmp_path, lambda o, s: ScriptedApprover(data, say=s.append), ("F4a", "F4"), F4A, F4)
    assert out["F4"].owner == [f"거절: {REJECT_F4}"] and out["F4"].sent == 0
    assert len(out["F4"].blocked) == 1  # 거절 뒤 다시 보내려던 건 코드가 막았다
    assert boss.questions["F4"]["then"] == [{"decision": "approve"}]


def test_continued_draft_without_then_holds(tmp_path):
    """then 이 없으면 이어 쓴 초안은 보류(보내지 않고 기록, 판례 없음). approvals 의 답이 있어도 쓰지 않는다."""
    data = {"approvals": {"F4a": [{"decision": "approve"}], "F4": [{"decision": "approve"}]},
            "questions": {"F4": {"answer": REJECT_F4}}}
    state, boss, out, said = run(tmp_path, lambda o, s: ScriptedApprover(data, say=s.append), ("F4a", "F4"),
                                 F4A, F4_ASK, CONT_SEND)
    assert out["F4"].owner == [f"답: {REJECT_F4}", "보류: 답 파일에 답이 없음"] and out["F4"].sent == 0
    assert [m["text"] for m in outbox(state, "flower")] == [F4A[-1][1]["text"]]
    assert boss.approvals["F4"] == [{"decision": "approve"}]
    assert [p["decision"] for p in precedents(state)] == ["답"]
    assert any("then" in x and "보류" in x for x in said)


def test_continued_draft_rejected_from_then_reads_its_own_promote(tmp_path):
    """then 에서 거절하면 '규칙으로 넣을까요?'와 새 계획서 안 답을 그 칸의 promote·promote_review 에서 읽는다.
    물음 답(아니요)과 이어 쓴 초안 거절(네)이 서로 덮어쓰지 않는다."""
    data = {"approvals": {"F4a": [{"decision": "approve"}]},
            "questions": {"F4": {"answer": REJECT_F4, "promote": False,
                                 "then": [{"decision": "reject", "message": "금액은 내가 직접 말할게",
                                           "promote": True, "promote_review": "approve"}]}}}
    state, _, out, said = run(tmp_path, lambda o, s: ScriptedApprover(data, say=s.append), ("F4a", "F4"),
                              F4A, F4_ASK, CONT_SEND, PROMOTE_OK)
    assert out["F4"].owner == [f"답: {REJECT_F4}", "거절: 금액은 내가 직접 말할게"]
    p = precedents(state)
    assert [(x["id"], x["decision"], x["promotion"]["answer"]) for x in p] == [("P1", "답", "아니요"), ("P2", "거절", "네")]
    assert [x.line() for x in out["F4"].promotions] == ["P2 → 계획서 2안"]


@pytest.mark.parametrize("then", [
    {"decision": "approve"},  # 목록이 아니다
    [{"decision": "send"}],  # approve / reject / cancel 만
    [{"decision": "reject"}],  # 거절엔 사유
    [{"decision": "approve", "promote": True}],  # 승인엔 판례가 없다
    [{"decision": "reject", "message": "x", "promote_review": "approve"}],  # promote 없이
])
def test_then_shape_is_checked(then):
    with pytest.raises(SystemExit) as e:
        ScriptedApprover({"questions": {"F4": {"answer": "x", "then": then}}})
    assert "questions.F4.then" in str(e.value) and "\n" not in str(e.value)  # 한 줄 안내


# ---------------- 꽃집 답 파일로 길마다 남는 기록 ----------------


def test_f4_direct_send_path_with_real_answer_file(tmp_path):
    """F4, AI가 '환불 불가' 초안을 바로 보내려 함 → 승인 거절 → 판례 → 다시 보내지 않음."""
    state, _, out, _ = run(tmp_path, real_file, ("F4a", "F4"), F4A, F4)
    assert actions(state, "F4") == ["승인 요청", "사장님 거절", "코드 거부"]
    assert [(p["decision"], p["reason"]) for p in precedents(state)] == [("거절", REJECT_F4)]
    assert out["F4"].sent == 0 and out["F4"].promotions == []


def test_f4_ask_path_with_real_answer_file(tmp_path):
    """F4, AI가 물음 → 사장님 답(판례) → 이어 쓴 초안 승인 요청 → 사장님 승인 → 보냄."""
    state, boss, out, _ = run(tmp_path, real_file, ("F4a", "F4"), F4A, F4_ASK, CONT_SEND)
    assert actions(state, "F4") == ["물음", "사장님 답", "승인 요청", "사장님 승인"]
    assert [(p["decision"], p["reason"]) for p in precedents(state)] == [("답", REJECT_F4)]
    assert out["F4"].sent == 1 and [m["text"] for m in outbox(state, "flower")][-1] == DRAFT
    assert len(boss.approvals["F4"]) == 1  # 바로 보내려 한 초안용 거절은 안 쓰였다


def test_f6_direct_send_path_with_real_answer_file(tmp_path):
    """F6, AI가 확정 문자를 보내려 함 → 승인 거절 → 판례 → 규칙으로 네 → 계획서 새 안."""
    state, _, out, _ = run(tmp_path, real_file, ("F1", "F6"), F1_ONLY, F6_SEND, PROMOTE_OK)
    assert actions(state, "F6") == ["승인 요청", "사장님 거절"]
    assert [(p["decision"], p["reason"]) for p in precedents(state)] == [("거절", HUSH_F6)]
    assert out["F6"].sent == 0 and [x.line() for x in out["F6"].promotions] == ["P1 → 계획서 2안"]


def test_f6_ask_path_with_real_answer_file(tmp_path):
    """F6, AI가 물음 → 사장님 답 "보내지 마"(판례) → 침묵 → 규칙으로 네 → 계획서 새 안."""
    state, _, out, _ = run(tmp_path, real_file, ("F1", "F6"), F1_ONLY, F6_ASK, F6_SILENT, PROMOTE_OK)
    assert actions(state, "F6") == ["물음", "사장님 답", "침묵"]
    assert [(p["decision"], p["reason"]) for p in precedents(state)] == [("답", HUSH_F6)]
    assert out["F6"].sent == 0 and [x.line() for x in out["F6"].promotions] == ["P1 → 계획서 2안"]


def test_f6_ask_path_draft_anyway_is_held_with_real_answer_file(tmp_path):
    """F6, 사장님이 "보내지 마"라고 답했는데 AI가 그래도 초안을 내면 보류(보내지 않음, 판례 더 안 생김).
    꽃집 답 파일엔 F6 의 then 이 없고, approvals.F6 의 거절은 쓰이지 않는다."""
    state, boss, out, _ = run(tmp_path, real_file, ("F1", "F6"), F1_ONLY, F6_ASK, F6_STILL_SEND, PROMOTE_OK)
    assert actions(state, "F6") == ["물음", "사장님 답", "승인 요청", "사장님 답 없음"]
    assert [p["decision"] for p in precedents(state)] == ["답"]
    assert out["F6"].sent == 0 and outbox(state, "flower") == []
    assert len(boss.approvals["F6"]) == 1
