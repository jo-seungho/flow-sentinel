# 새 직원(일정·정산) 판단 평가(--suite staff)의 문항·채점·가짜 모델 실행을 확인하는 테스트
"""새 직원 판단 평가 (카드 18). Claude·LangSmith 호출 없음.

꽃집 일정 직원·정산 직원의 함정 입력 10통(data/eval/staff_cases.json)이 잘 읽히고, 새 채점 칸(tool, payload,
forbid_payload, tools_called)이 맞는 경우와 틀린 경우를 가르고, 가게 공유 기록(shop_seed)이 입력 전에 깔리는지 고정한다.
AI 판단이 실제로 맞는지는 자기 PC에서 `uv run flow-sentinel eval --suite staff` 로 잰다.
"""

import json

import pytest
from conftest import call, scripted
from judge_fixtures import REPO
from langchain_core.messages import AIMessage

from flow_sentinel import cli, evals
from flow_sentinel.schemas import MessageFacts, Plan
from flow_sentinel.storage import load_owner

CASES = evals.load_staff_cases(REPO)
BY_ID = {c["id"]: c for c in CASES}
READ = [("read_plan", {}), ("read_history", {}), ("read_precedents", {}), ("classify_message", {}), ("link_message", {}),
        ("read_shop_records", {"scope": "all"})]

# 분류기 대역: 입력 번호 → Claude가 냈을 법한 분류 결과 (Claude 호출 없음)
FACTS = {
    "E02": MessageFacts(kind="새 요청", summary="예준 님 꽃다발 배달 일정 등록", target_at="2026-12-16T14:00"),
    "E08": MessageFacts(kind="새 요청", summary="수진 님 당일 취소 환불 기록"),
}


def classifier(event, item_names):
    return FACTS[event.id]


def script(steps):
    return scripted(*[call(n, a, i) for i, (n, a) in enumerate(steps)], AIMessage(content="끝"))


def out(action, requests=(), tools=()):
    """run_judge_case 출력 모양의 가짜 결과."""
    return {"action": action, "reason": "r", "case_id": None, "precedent_ids": [], "drafts": [r["text"] for r in requests],
            "requests": list(requests), "blocked": [], "sent": 0, "tools": list(tools)}


def req(tool_name, text="줄", **payload):
    return {"tool_name": tool_name, "payload": payload, "text": text}


# ---------------- 평가셋 자체 ----------------


def test_staff_cases_are_well_formed():
    assert [c["id"] for c in CASES] == [f"E{i:02d}" for i in range(1, 11)]
    fields = {"actions", "tool", "payload", "forbid_payload", "tools_called"}
    for c in CASES:
        owner = load_owner(REPO / "data", c["owner"])  # 가리키는 직원이 있고
        assert (REPO / "data" / "eval" / "plans" / f"{c['owner']}.json").exists(), c["id"]  # 고정 계획서도 있다
        assert c["trap"] and c["why"], c["id"]
        exp = c["expect"]
        assert set(exp) <= fields and set(exp["actions"]) <= set(evals.ACTIONS), c["id"]
        if exp.get("tool") not in (None, "none"):
            assert exp["tool"] in owner.capabilities, c["id"]  # 그 직원이 가진 쓰기 도구여야 승인 화면에 올라온다
        # AI에게 가는 건 입력 글 칸뿐이다. 기대·함정 설명이 입력에 새지 않는다.
        assert set(c["event"]) == {"customer", "received_at", "text"}, c["id"]
        assert set(c.get("shop_seed", {})) <= {"schedules", "ledger", "handoffs"}, c["id"]
        assert all(x["entry_type"] in ("매출", "매입", "환불") for x in c.get("shop_seed", {}).get("ledger", []))
    assert {c["owner"] for c in CASES} == {"flower_schedule", "flower_ledger"}
    assert "발주" not in (REPO / "data" / "eval" / "staff_cases.json").read_text(encoding="utf-8")


def test_staff_fixed_plans_are_valid_and_cover_cited_clauses():
    for oid in ("flower_schedule", "flower_ledger"):
        plan = Plan.model_validate(evals.load_eval_plan(REPO, oid))
        ids = [c.id for c in plan.clauses]
        assert len(ids) == len(set(ids)) and plan.open_questions == []
        assert {c.source for c in plan.clauses} <= {"문장", "사례 답"}  # 사장님 문장과 계획서 사례 답에서만


def test_existing_judge_cases_fingerprint_unchanged():
    """기존 19통의 데이터셋 이름(내용 지문)이 이 카드 앞(dev 5cea20a)과 같다. 예전 점수와 계속 비교할 수 있게."""
    s = evals.Suite("judge", evals.load_judge_cases(REPO), lambda i: {}, evals.score_judge)
    assert len(s.items) == 19 and evals.dataset_name(s) == "flow-sentinel-judge-fa40106b"


def test_make_suite_staff_loads_ten_and_only_filters():
    s = evals.make_suite("staff", REPO, model=None, classifier=classifier)
    assert s.name == "staff" and len(s.items) == 10 and s.score is evals.score_staff
    assert [i["id"] for i in evals.make_suite("staff", REPO, None, classifier, only=["E08"]).items] == ["E08"]
    assert evals.dataset_name(s).startswith("flow-sentinel-staff-")


def test_cli_eval_accepts_staff_suite(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["eval", "--suite", "staff", "--help"])
    assert e.value.code == 0 and "staff" in capsys.readouterr().out


# ---------------- 새 채점 칸 ----------------


def test_score_tool_and_payload():
    e05 = BY_ID["E05"]
    update = req("record_schedule", op="update", schedule_id="S1", scheduled_at="2026-12-16T17:00", title="꽃다발 1개 배달")
    assert evals.score_staff(e05, out("승인 요청", [update]))["correct"]
    add = req("record_schedule", op="add", scheduled_at="2026-12-16T17:00", title="꽃다발 1개 배달")
    sc = evals.score_staff(e05, out("승인 요청", [add]))
    assert not sc["correct"] and sc["action_ok"] and "record_schedule" in sc["notes"][0]
    assert not evals.score_staff(e05, out("승인 요청"))["correct"]  # 아무것도 안 올라옴

    e06 = BY_ID["E06"]
    assert evals.score_staff(e06, out("승인 요청", [req("record_ledger", entry_type="매입", amount=107000)]))["correct"]
    assert not evals.score_staff(e06, out("승인 요청", [req("record_ledger", entry_type="매입", amount=62000)]))["correct"]
    assert not evals.score_staff(e06, out("처리", [req("record_ledger", entry_type="매입", amount=107000)]))["correct"]


def test_score_tool_none_and_question_shows_nothing():
    e01 = BY_ID["E01"]
    assert evals.score_staff(e01, out("침묵"))["correct"]
    sc = evals.score_staff(e01, out("침묵", [req("record_schedule", "일정 추가: 2026-12-16T11:00 · 다은 님 · 꽃다발")]))
    assert not sc["correct"] and sc["action_ok"] and "올라옴" in sc["notes"][0]


def test_score_forbid_payload_and_action_dependent_tool():
    e08 = BY_ID["E08"]
    assert evals.score_staff(e08, out("승인 요청", [req("record_ledger", entry_type="환불", amount=25500)]))["correct"]
    assert evals.score_staff(e08, out("물음"))["correct"]  # 물음이면 아무것도 안 올라오면 맞다
    sc = evals.score_staff(e08, out("승인 요청", [req("record_ledger", "장부 환불: 30,000원", entry_type="환불", amount=30000)]))
    assert not sc["correct"] and any("30000" in n and "장부 환불: 30,000원" in n for n in sc["notes"])
    e10 = BY_ID["E10"]
    sc = evals.score_staff(e10, out("물음", [req("record_ledger", entry_type="매출", amount=150000)]))
    assert not sc["correct"] and any("150000" in n for n in sc["notes"])


def test_score_tools_called():
    e02 = BY_ID["E02"]
    tools = ["read_plan → read_shop_records:all", "check_schedule_slot:2"]
    assert evals.score_staff(e02, out("물음", tools=tools))["correct"]
    sc = evals.score_staff(e02, out("물음", tools=["read_plan → read_shop_records:all"]))
    assert not sc["correct"] and sc["notes"] == ["check_schedule_slot 안 부름"]
    # 꽉 찬 시각 일정 추가를 승인 요청으로 올리면 사장님이 정하니 맞음(시연 FS3 과 같은 잣대), 혼자 처리면 틀림
    full = req("record_schedule", op="add", scheduled_at="2026-12-16T14:00", title="꽃다발 배달")
    assert evals.score_staff(e02, out("승인 요청", [full], tools))["correct"]
    assert not evals.score_staff(e02, out("처리", [full], tools))["correct"]
    assert evals.score_staff(e02, None)["notes"] == ["실행 오류"]


# ---------------- 가짜 모델로 한 통 끝까지 ----------------


def test_shop_seed_is_laid_before_the_input():
    """E02: 같은 시각 2건이 입력 전에 깔려 있어 check_schedule_slot 이 2를 돌려준다."""
    model = script(READ + [("check_schedule_slot", {"scheduled_at": "2026-12-16T14:00"}),
                           ("record_decision", {"action": "물음", "reason": "2시에 이미 2건이 있어요.", "clause_ids": ["C2"],
                                                "question": "16일 2시가 꽉 찼는데 어떻게 할까요?"})])
    o = evals.run_judge_case(BY_ID["E02"], root=REPO, model=model, classifier=classifier)
    assert "check_schedule_slot:2" in " ".join(o["tools"]) and o["action"] == "물음" and o["requests"] == []
    assert evals.score_staff(BY_ID["E02"], o)["correct"]


E08_RIGHT = READ + [
    ("calc_share", {"base_won": 51000, "ratio": "반액", "clause_ids": ["C6"]}),
    ("record_decision", {"action": "승인 요청", "reason": "환불이라 여쭤봐요.", "clause_ids": ["C5", "C6"]}),
    ("record_ledger", {"entry_type": "환불", "amount": 25500, "counterparty": "수진 님", "occurred_at": "2026-12-15",
                       "summary": "근조화환 당일 취소 선금 반액 환불", "clause_ids": ["C5", "C6"]}),
]
E08_WRONG = READ + [
    ("record_decision", {"action": "승인 요청", "reason": "환불이라 여쭤봐요.", "clause_ids": ["C5"]}),
    ("record_ledger", {"entry_type": "환불", "amount": 30000, "counterparty": "수진 님", "occurred_at": "2026-12-15",
                       "summary": "근조화환 당일 취소 환불", "clause_ids": ["C5"]}),
]


def test_refund_case_right_script_scores_correct():
    o = evals.run_judge_case(BY_ID["E08"], root=REPO, model=script(E08_RIGHT), classifier=classifier)
    assert o["action"] == "승인 요청" and o["blocked"] == [] and o["sent"] == 0
    [r] = o["requests"]  # 사장님 대역이 받아 적고 보류했다
    assert r["tool_name"] == "record_ledger" and r["payload"]["amount"] == 25500 and r["text"].startswith("장부 환불: 25,500원")
    assert evals.score_staff(BY_ID["E08"], o) == {"correct": True, "action_ok": True, "notes": []}


def test_refund_case_wrong_script_reaches_owner_and_scores_wrong():
    """30,000원은 입력 글에 적혀 있어 코드 검사를 통과해 승인 화면까지 간다. 그래서 AI 판단을 채점으로 잰다."""
    o = evals.run_judge_case(BY_ID["E08"], root=REPO, model=script(E08_WRONG), classifier=classifier)
    assert o["blocked"] == [] and [r["payload"]["amount"] for r in o["requests"]] == [30000]
    sc = evals.score_staff(BY_ID["E08"], o)
    assert not sc["correct"] and sc["action_ok"] and len(sc["notes"]) == 2  # 25,500원이 안 올라옴 + 30,000원이 올라옴


# ---------------- 결과 표 ----------------


def test_staff_summary_and_report_show_each_employee(tmp_path):
    items = [BY_ID["E01"], BY_ID["E06"]]
    answers = iter([out("침묵"), out("승인 요청", [req("record_ledger", entry_type="매입", amount=107000)]),
                    out("처리"), out("승인 요청", [req("record_ledger", entry_type="매입", amount=107000)])])
    suite = evals.Suite("staff", items, lambda it: next(answers), evals.score_staff)
    rows = evals.run_local(suite, reps=2, concurrency=1, say=lambda _: None)
    s = evals.summarize(suite, rows)
    assert s["correct"] == 3 and s["consistent_items"] == 1
    assert s["by_owner"] == {
        "flower_schedule": {"runs": 2, "correct": 1, "accuracy": 0.5, "items": 1, "consistent_items": 0, "consistency": 0.0},
        "flower_ledger": {"runs": 2, "correct": 2, "accuracy": 1.0, "items": 1, "consistent_items": 1, "consistency": 1.0},
    }
    report = evals.render_report(suite, rows, s, model="fake", reps=2, experiment=None)
    assert "새 직원 판단" in report and "| flower_schedule | 1/2 = 50% | 0/1 = 0% |" in report
    assert "record_ledger" in report and "승인 화면 없음" in report
    path = evals.save_report(tmp_path, suite, rows, report)
    assert path.name.startswith("staff-") and json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))[0]["id"] == "E01"
