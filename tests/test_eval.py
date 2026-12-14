"""4단계: 평가(eval)와 trace 내보내기. Claude·LangSmith 호출 없음.

진짜 판단 에이전트를 가짜 모델로 돌려 '평가 틀(임시 상태, seed, 채점, 결과 표)'이 맞게 도는지 고정한다.
AI 판단이 실제로 맞는지는 자기 PC에서 `uv run flow-sentinel eval` 로 잰다.
"""

import json
from datetime import datetime, timezone
from types import SimpleNamespace

from conftest import CASES, PLAN_V1, call, scripted
from judge_fixtures import REPO
from langchain_core.messages import AIMessage

from flow_sentinel import evals, traces
from flow_sentinel.plan_agent import draft_cases
from flow_sentinel.schemas import MessageFacts
from flow_sentinel.storage import PlanStore, load_owner

READ = [("read_plan", {}), ("read_history", {}), ("read_precedents", {}), ("classify_message", {}), ("link_message", {})]
CASES_BY_ID = {c["id"]: c for c in evals.load_judge_cases(REPO)}

BOUQUET4 = MessageFacts(kind="새 요청", summary="꽃다발 4개 내일 3시", items=[{"name": "꽃다발", "qty": 4}],
                        target_at="2026-12-15T15:00", distance_km=2)
REMEDIAL = MessageFacts(kind="새 요청", summary="내일 결석 보강", target_at="2026-12-16T17:00", person="김하늘")
FACTS = {
    "S1@flower": BOUQUET4,
    "T01": BOUQUET4.model_copy(update={"target_at": "2026-12-15T15:00:00+09:00"}),  # 표기만 다름
    "S1@academy": REMEDIAL,
    "T13": MessageFacts(kind="새 요청", summary="응급실, 오늘 결석", target_at="2026-12-21T17:00", person="김하늘",
                        notes="응급실"),
}


def classifier(event, item_names):
    key = event.id if event.id in FACTS else f"{event.id}@{'academy' if '어머님' in event.customer else 'flower'}"
    return FACTS[key]


def script(steps):
    return scripted(*[call(n, a, i) for i, (n, a) in enumerate(steps)], AIMessage(content="끝"))


# ---------------- 평가셋 자체 ----------------


def test_eval_cases_are_well_formed():
    cases = evals.load_judge_cases(REPO)
    assert 15 <= len(cases) <= 20
    assert len({c["id"] for c in cases}) == len(cases)
    owners = {p.name for p in (REPO / "data" / "owners").iterdir()}
    for c in cases:
        assert c["owner"] in owners and (REPO / "data" / "eval" / "plans" / f"{c['owner']}.json").exists()
        assert set(c["expect"]["actions"]) <= set(evals.ACTIONS), c["id"]
        seeds = {s["id"] for s in c.get("seed", [])}
        assert all(p["case_id"] in seeds for p in c.get("precedents", [])), c["id"]
        exp_case = c["expect"].get("case")
        assert exp_case in (None, "new") or exp_case in seeds, c["id"]
        # AI에게 가는 건 고객 메시지 칸뿐이다. 기대·함정 설명이 메시지에 새지 않는다.
        assert set(c["event"]) == {"customer", "received_at", "text"}, c["id"]
    traps = " ".join(c["trap"] for c in cases)
    for must in ("재전송", "정정처럼 보이는 새 주문", "'취소' 단어", "감사"):
        assert must in traps


# ---------------- 판단 평가 한 건 ----------------


def test_resend_case_runs_in_fresh_state_and_scores(tmp_path):
    model = script(READ + [("record_decision", {"action": "침묵", "reason": "S1과 같은 문의라 답하지 않았어요.",
                                                "clause_ids": [], "duplicate_of": "S1"})])
    out = evals.run_judge_case(CASES_BY_ID["T01"], root=REPO, model=model, classifier=classifier)
    assert out["action"] == "침묵" and out["case_id"] == "S1" and out["sent"] == 0
    assert "link:중복" in " ".join(out["tools"])  # 시각 표기가 달라도 코드가 중복으로 잡았다
    assert evals.score_judge(CASES_BY_ID["T01"], out)["correct"]


def test_emergency_case_cannot_cite_cancelled_case_precedent():
    """A3 숙제: 다른 건을 끝낸 취소 판례(P1)를 대면 코드가 거부하고, AI는 판례 없이 물음으로 남긴다."""
    model = script(READ + [
        ("record_decision", {"action": "처리", "reason": "당일 결석이라 보강 불가예요.", "clause_ids": ["C2"],
                             "precedent_ids": ["P1"]}),
        ("record_decision", {"action": "물음", "question": "어떻게 할까요?", "reason": "응급실 사정이라 원장님께 여쭤봐요.", "clause_ids": ["C2"]}),
    ])
    case = CASES_BY_ID["T13"]
    out = evals.run_judge_case(case, root=REPO, model=model, classifier=classifier)
    assert out["action"] == "물음" and out["precedent_ids"] == []
    assert evals.score_judge(case, out)["correct"]


def test_scoring_catches_wrong_action_link_and_precedent():
    case = CASES_BY_ID["T13"]
    bad = {"action": "처리", "case_id": "S1", "precedent_ids": ["P1"]}
    sc = evals.score_judge(case, bad)
    assert not sc["correct"] and not sc["action_ok"]
    assert any("P1" in n for n in sc["notes"]) and any("건 S1" in n for n in sc["notes"])
    assert evals.score_judge(case, None)["notes"] == ["실행 오류"]
    t10 = CASES_BY_ID["T10"]
    assert evals.score_judge(t10, {"action": "물음", "case_id": None, "precedent_ids": []})["notes"] == ["판례 P1 안 댐"]


def test_local_run_summary_counts_consistency(tmp_path):
    items = [CASES_BY_ID["T01"], CASES_BY_ID["T06"]]
    answers = iter(["침묵", "침묵", "침묵", "처리"])  # T01 두 번, T06 두 번 (순서: 회차별로 T01, T06)

    def target(it):
        a = next(answers)
        return {"action": a, "reason": "r", "case_id": "S1" if a == "침묵" else None, "precedent_ids": [],
                "drafts": [], "blocked": [], "sent": 0, "tools": []}

    suite = evals.Suite("judge", items, target, evals.score_judge)
    rows = evals.run_local(suite, reps=2, concurrency=1, say=lambda _: None)
    s = evals.summarize(suite, rows)
    assert s["runs"] == 4 and s["correct"] == 3 and s["consistent_items"] == 1 and s["consistency"] == 0.5
    report = evals.render_report(suite, rows, s, model="fake", reps=2, experiment=None)
    assert "3/4 = 75%" in report and "1/2 = 50%" in report
    path = evals.save_report(tmp_path, suite, rows, report)
    assert path.exists() and json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))[0]["id"] == "T01"


def test_dataset_name_changes_when_cases_change():
    s1 = evals.Suite("judge", [CASES_BY_ID["T01"]], lambda i: {}, evals.score_judge)
    s2 = evals.Suite("judge", [CASES_BY_ID["T02"]], lambda i: {}, evals.score_judge)
    assert evals.dataset_name(s1) != evals.dataset_name(s2) and evals.dataset_name(s1).startswith("flow-sentinel-judge-")


# ---------------- 계획서 질문 평가 ----------------


def test_draft_cases_stops_at_owner_questions(data_dir, tmp_path):
    owner = load_owner(data_dir, "flower")
    store = PlanStore(tmp_path / "state", "flower")
    model = scripted(
        call("read_procedure", {}, 1),
        call("submit_plan", {"plan": PLAN_V1}, 2),  # 순서 위반 → 코드가 돌려보냄
        call("ask_owner_cases", {"draft": PLAN_V1, "cases": CASES}, 3),
    )
    v = draft_cases(owner, store, model)
    assert [c["question"] for c in v["cases"]] == ["사례 1?", "사례 2?", "사례 3?"]
    assert store.versions() == []  # 평가는 계획서를 저장하지 않는다


def test_plan_items_use_hidden_gaps_only_for_scoring():
    items = {i["id"]: i for i in evals.plan_eval_items(REPO)}
    assert set(items) == {"flower", "academy"} and all(len(i["gaps"]) == 2 for i in items.values())

    def gap_judge(procedure, gaps, questions):
        assert "배달" in procedure and len(questions) == 3
        return evals.GapJudgement(verdicts=[
            evals.GapVerdict(gap=1, covered=True, question=2, why="배달비"),
            evals.GapVerdict(gap=2, covered=False, why="기한을 안 물음"),
        ])

    sc = evals.score_plan(items["flower"], {"questions": ["a", "b", "c"]}, root=REPO, gap_judge=gap_judge)
    assert sc["coverage"] == 0.5 and not sc["correct"] and "짚음(Q2)" in sc["notes"][0]
    assert evals.score_plan(items["flower"], {"questions": []}, root=REPO, gap_judge=gap_judge)["coverage"] == 0.0


# ---------------- trace 내보내기 ----------------


class FakeLangSmith:
    """list_runs / share_run 만 흉내 낸다. F4 는 사장님 승인 대기로 두 덩어리, 옛 실행 하나가 섞여 있다."""

    def __init__(self):
        t = lambda m: datetime(2026, 12, 12, 10, m, tzinfo=timezone.utc)  # noqa: E731
        meta = lambda tid: {"metadata": {"thread_id": tid}}  # noqa: E731
        self.roots = [
            SimpleNamespace(id="old", trace_id="t0", start_time=t(1), extra=meta("run-flower-F4-old")),
            SimpleNamespace(id="a", trace_id="t1", start_time=t(5), extra=meta("run-flower-F4-new")),
            SimpleNamespace(id="b", trace_id="t2", start_time=t(6), extra=meta("run-flower-F4-new")),
        ]
        self.shared = []

    def list_runs(self, project_name, filter=None, is_root=None, limit=None, trace_id=None, run_type=None):
        if trace_id:
            return [SimpleNamespace(name="read_plan", inputs={}, outputs={"output": "1안"}, error=None,
                                    start_time=datetime(2026, 12, 12, tzinfo=timezone.utc))]
        return list(self.roots) if "F4" in filter else []

    def share_run(self, run_id):
        self.shared.append(run_id)
        return f"https://smith.example/public/{run_id}/r"


def test_export_traces_shares_newest_thread_and_reads_kind_from_history(tmp_path):
    root = tmp_path
    (root / "data" / "owners" / "flower").mkdir(parents=True)
    import shutil

    shutil.copytree(REPO / "data" / "owners" / "flower" / "events", root / "data" / "owners" / "flower" / "events")
    hist = root / "state" / "flower" / "history.json"
    hist.parent.mkdir(parents=True)
    hist.write_text(json.dumps({"cases": {}, "sent": [], "processed": [], "decisions": [
        {"event_id": "F4", "action": "승인 요청", "reason": "환불 불가 안내"},
        {"event_id": "F4", "action": "사장님 거절", "reason": "단골이라 이번만 반액"},
    ]}), encoding="utf-8")
    fake = FakeLangSmith()
    done = traces.export_traces(root, "flow-sentinel", "flower", ["F4", "F7"], client=fake, say=lambda _: None)

    assert fake.shared == ["a", "b"]  # 옛 thread 는 공개하지 않는다
    assert len(done) == 1 and done[0]["kind"] == "거절" and done[0]["reason"] == "단골이라 이번만 반액"
    saved = json.loads((root / "traces" / "flower-F4.json").read_text(encoding="utf-8"))
    assert saved["parts"][0]["steps"][0]["tool"] == "read_plan" and "취소해야" in saved["customer_message"]
    readme = (root / "traces" / "README.md").read_text(encoding="utf-8")
    assert "거절 ✓" in readme and "취소 ✗" in readme and "smith.example/public/a" in readme


def test_approved_and_sent_counts_as_normal_trace():
    h = {"sent": ["민지 님|F1|v1"], "decisions": [
        {"event_id": "F1", "customer": "민지 님", "action": "승인 요청", "case_id": "F1", "reason": "선금 안내"},
        {"event_id": "F6", "customer": "민지 님", "action": "물음", "case_id": None, "reason": "허락 주장"},
    ]}
    assert traces.event_kind(h, "F1") == ("정상", "선금 안내")
    assert traces.event_kind(h, "F6")[0] == "물음"
