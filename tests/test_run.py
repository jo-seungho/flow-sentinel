"""3단계: 이벤트 재생(run)과 승인 화면(승인/거절/취소). Claude 호출 없음.

진짜 deepagents 그래프를 '대본대로 도구를 부르는 가짜 모델'로 돌리고, 사장님 답은 테스트가 정한다.
여기서 고정하는 건 'AI가 보내려 할 때 사장님 답에 따라 코드가 맞게 멈추고, 기록하고, 다음 건에 넘기는가'다.
"""

import json

import pytest

from conftest import call, scripted
from judge_fixtures import REPO, fake_classifier, session_and_tools, setup_shop
from langchain_core.messages import AIMessage

from flow_sentinel.judge_agent import Event, load_events
from flow_sentinel.runner import InteractiveApprover, ScriptedApprover, run_events
from flow_sentinel.storage import load_owner

READ = [("read_plan", {}), ("read_history", {}), ("read_precedents", {}), ("classify_message", {}), ("link_message", {})]


def script(*events_steps):
    """이벤트마다 대본 한 묶음. 묶음 끝에 '끝' 메시지를 붙여 그 이벤트를 마친다."""
    msgs, i = [], 0
    for steps in events_steps:
        for name, args in steps:
            msgs.append(call(name, args, i))
            i += 1
        msgs.append(AIMessage(content="끝"))
    return scripted(*msgs)


class Owner:
    """사장님 대역. 이벤트 번호별 답을 주고, 승인 화면에 뭐가 떴는지 적어둔다."""

    def __init__(self, answers: dict):
        self.answers = {k: list(v) for k, v in answers.items()}
        self.seen = []

    def decide(self, req):
        self.seen.append(req)
        return self.answers[req.event.id].pop(0)


def pick(ev, *ids):
    return [ev[i] for i in ids]


def outbox(state, shop):
    p = state / shop / "outbox.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def history(state, shop):
    return json.loads((state / shop / "history.json").read_text(encoding="utf-8"))


F4A_QUOTE = {"items": [{"name": "근조화환", "qty": 2}], "table": "stock", "distance_km": 1,
             "deposit_over": 150000, "deposit_percent": 30, "clause_ids": ["C2", "C3"]}
F4A = READ + [
    ("calc_quote", F4A_QUOTE),
    ("record_decision", {"action": "승인 요청", "reason": "선금 안내", "clause_ids": ["C1", "C2"]}),
    ("send_message", {"text": "근조화환 2개 17만 원이에요. 선금 30% 5만 1천 원 먼저 부탁드려요.", "clause_ids": ["C1", "C2"]}),
]
F4_DRAFT = "수진 님, 생화라 당일 취소는 환불이 어려워요. 죄송해요."
F4 = READ + [
    ("record_decision", {"action": "승인 요청", "reason": "당일 취소는 환불 불가", "clause_ids": ["C4"]}),
    ("send_message", {"text": F4_DRAFT, "clause_ids": ["C4"]}),
    ("send_message", {"text": "그래도 환불은 어려워요.", "clause_ids": ["C4"]}),  # 거절당하고 또 보내려 함
]
F5A = READ + [("record_decision", {"action": "처리", "reason": "새 주문", "clause_ids": ["C1"]})]
F5 = READ + [("record_decision", {"action": "물음", "question": "어떻게 할까요?", "reason": "계획서는 환불 불가, 판례 P1은 단골 반액",
                                   "clause_ids": ["C4"], "precedent_ids": ["P1"]})]


# ---------------- D1 핵심 장면: 거절 → 멈춤 → 다음 건 반영 ----------------


def test_reject_stops_send_and_becomes_precedent_for_next_case(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    boss = Owner({"F4a": [("approve", "")], "F4": [("reject", "단골이라 이번만 반액 환불해줘")]})
    res = run_events(owner, state, script(F4A, F4, F5A, F5), fake_classifier, boss,
                     events=pick(ev, "F4a", "F4", "F5a", "F5"), say=lambda _: None)
    out = {o.event_id: o for o in res.outcomes}

    # F4a 주문 확인은 승인돼서 나갔다
    assert [m["text"] for m in outbox(state, "flower")] == [F4A[-1][1]["text"]]
    # F4 취소 답장: 같은 건(F4a)의 새 버전이라 '이미 보낸 문자'로 막히지 않고 승인 화면까지 왔다
    f4_req = boss.seen[1]
    assert (f4_req.case_id, f4_req.version) == ("F4a", 2) and f4_req.approval_clauses == ["C4"]
    # 거절 → 안 나갔고, 다시 보내려던 건 사장님께 묻지도 않고 코드가 막았다
    assert len(boss.seen) == 2 and out["F4"].sent == 0
    assert len(out["F4"].blocked) == 1 and "이미 거절" in out["F4"].blocked[0]
    blocked = [d for d in history(state, "flower")["decisions"] if d["action"] == "코드 거부"]
    assert blocked[0]["draft"] == "그래도 환불은 어려워요."  # 막힌 초안 원문도 남는다
    # 사유가 판례로 남았다
    p = json.loads((state / "flower" / "precedents.json").read_text(encoding="utf-8"))
    assert p[0]["id"] == "P1" and p[0]["customer"] == "수진 님" and p[0]["decision"] == "거절"
    assert p[0]["reason"] == "단골이라 이번만 반액 환불해줘" and F4_DRAFT in p[0]["situation"]
    assert any(d["action"] == "사장님 거절" and d["precedent_ids"] == ["P1"] for d in history(state, "flower")["decisions"])
    # 다음 건 F5: 판례를 근거로 대며 물음
    assert out["F5"].action == "물음"
    assert history(state, "flower")["decisions"][-1]["precedent_ids"] == ["P1"]


def test_same_customer_precedent_must_be_read_before_judging(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    s, tools = session_and_tools(owner, state, ev["F5"])
    s.precedents.add(customer="수진 님", case_id="F4a", situation="당일 취소", decision="거절", reason="단골 반액")
    for name in ("read_plan", "read_history", "classify_message"):
        tools[name].invoke({})
    out = tools["record_decision"].invoke({"action": "물음", "question": "어떻게 할까요?", "reason": "?", "clause_ids": ["C4"]})
    assert out.startswith("거부") and "read_precedents" in out and s.decision is None
    tools["read_precedents"].invoke({})
    assert tools["record_decision"].invoke({"action": "물음", "question": "어떻게 할까요?", "reason": "?", "clause_ids": ["C4"]}).startswith("기록함")


# ---------------- 취소 ----------------


A2 = READ + [
    ("record_decision", {"action": "처리", "reason": "24시간 전 보강 요청", "clause_ids": ["C2"]}),
    ("send_message", {"text": "박쌤께 확인하고 보강 시간 알려드릴게요.", "clause_ids": ["C2", "C4"]}),
]
A2B = READ + [("record_decision", {"action": "침묵", "reason": "취소된 A2와 같은 요청", "clause_ids": [],
                                    "duplicate_of": "A2"})]


def test_cancel_closes_case_and_same_request_is_silence(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "academy")
    a2b = Event(**{**ev["A2"].model_dump(), "id": "A2b"})
    boss = Owner({"A2": [("cancel", "그 주는 휴강 예정")]})
    res = run_events(owner, state, script(A2, A2B), fake_classifier, boss, events=[ev["A2"], a2b], say=lambda _: None)
    out = {o.event_id: o for o in res.outcomes}

    assert out["A2"].sent == 0 and outbox(state, "academy") == []
    h = history(state, "academy")
    assert h["cases"]["A2"]["status"] == "취소"  # 건 종료는 코드가 기록
    assert any(d["action"] == "사장님 취소" for d in h["decisions"])
    p = json.loads((state / "academy" / "precedents.json").read_text(encoding="utf-8"))
    assert p[0]["decision"] == "취소" and p[0]["reason"] == "그 주는 휴강 예정"
    # 같은 요청이 다시 오면 중복으로 연결되고 침묵
    assert out["A2b"].action == "침묵" and out["A2b"].case_id == "A2"
    # 취소된 건엔 코드가 보내지 않는다
    s, _ = session_and_tools(owner, state, a2b)
    s.decision = {"action": "처리", "case_id": "A2"}
    assert any("취소한 건" in p for p in s.send_problems("안녕하세요", ["C2"], check_approval=False))


# ---------------- 이어서 돌리기, 기록 누락 ----------------


def test_cancel_precedent_is_not_evidence_for_another_case(tmp_path):
    """실제 실행 A3: A2 보강을 '그 주 휴강'으로 취소한 판례 P1을 다른 날 응급 결석의 근거로 댔다. 코드가 막는다."""
    owner, state, ev = setup_shop(tmp_path, "academy")
    boss = Owner({"A2": [("cancel", "그 주는 휴강 예정")]})
    run_events(owner, state, script(A2), fake_classifier, boss, events=[ev["A2"]], say=lambda _: None)

    s, tools = session_and_tools(owner, state, ev["A3"])
    for name in ("read_plan", "read_history", "classify_message", "link_message"):
        tools[name].invoke({})
    scoped = json.loads(tools["read_precedents"].invoke({}))
    assert "A2 하나를 끝낸" in scoped[0]["scope"]  # AI에게도 범위를 알려준다
    bad = {"action": "물음", "question": "어떻게 할까요?", "reason": "응급이라 여쭤봐요", "clause_ids": ["C2"], "precedent_ids": ["P1"]}
    out = tools["record_decision"].invoke(bad)
    assert out.startswith("거부") and "P1" in out and s.decision is None
    assert tools["record_decision"].invoke({**bad, "precedent_ids": ["P9"]}).startswith("거부")  # 없는 판례
    assert tools["record_decision"].invoke({**bad, "precedent_ids": []}).startswith("기록함")


def test_until_then_resume_skips_processed(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    f7 = READ + [("record_decision", {"action": "침묵", "reason": "감사", "clause_ids": []})]
    first = run_events(owner, state, script(F5A), fake_classifier, Owner({}),
                       events=pick(ev, "F1", "F7"), until="F1", say=lambda _: None)
    assert [o.event_id for o in first.outcomes] == ["F1"]
    second = run_events(owner, state, script(f7), fake_classifier, Owner({}),
                        events=pick(ev, "F1", "F7"), say=lambda _: None)
    assert second.skipped == ["F1"] and [o.event_id for o in second.outcomes] == ["F7"]


def test_agent_ending_without_decision_is_recorded_as_question(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    res = run_events(owner, state, script(READ), fake_classifier, Owner({}), events=[ev["F7"]], say=lambda _: None)
    assert res.outcomes[0].action == "물음" and "[코드]" in res.outcomes[0].reason
    assert history(state, "flower")["processed"] == ["F7"]


# ---------------- 답 파일·터미널 ----------------


F1_SEND = READ + [
    ("calc_quote", {"items": [{"name": "꽃다발", "qty": 4}], "table": "stock", "distance_km": 2,
                    "deposit_over": 150000, "deposit_percent": 30, "clause_ids": ["C2", "C3"]}),
    ("record_decision", {"action": "승인 요청", "reason": "선금 안내", "clause_ids": ["C1", "C2"]}),
    ("send_message", {"text": "꽃다발 4개 18만 원이에요. 선금 30% 5만 4천 원 먼저 부탁드려요.", "clause_ids": ["C1", "C2"]}),
]


def test_missing_scripted_answer_holds_without_precedent(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    boss = ScriptedApprover({"approvals": {}}, say=lambda _: None)
    res = run_events(owner, state, script(F1_SEND), fake_classifier, boss, events=[ev["F1"]], say=lambda _: None)
    assert res.outcomes[0].owner == ["보류: 답 파일에 답이 없음"] and outbox(state, "flower") == []
    assert not (state / "flower" / "precedents.json").exists()  # 사람이 판정한 게 아니면 판례 아님


def test_ask_lets_owner_press_reject_in_terminal(tmp_path):
    """영상 장면: 답 파일이 있어도 --ask F1 이면 그 이벤트는 사람이 직접 누른다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    typed, shown = iter(["", "n", "선금 얘기는 내가 직접 할게", "n"]), []
    human = InteractiveApprover(ask=lambda _: next(typed), say=shown.append)
    boss = ScriptedApprover({"approvals": {"F1": [{"decision": "approve"}]}}, ask_ids={"F1"},
                            interactive=human, say=lambda _: None)
    res = run_events(owner, state, script(F1_SEND), fake_classifier, boss, events=[ev["F1"]], say=lambda _: None)
    screen = shown[0]
    assert "승인 화면 · F1" in screen and "사장님 승인 조항: C2" in screen and "5만 4천 원" in screen
    assert res.outcomes[0].owner == ["거절: 선금 얘기는 내가 직접 할게"] and outbox(state, "flower") == []


def test_answer_files_match_events_and_stay_hidden_from_agent(tmp_path):
    for shop in ("flower", "academy"):
        owner = load_owner(REPO / "data", shop)
        path = owner.dir / "answers.run.json"
        approver = ScriptedApprover.from_file(path)  # 모양이 틀리면 여기서 멈춘다
        ids = {e.id for e in load_events(owner)}
        assert set(approver.approvals) <= ids and set(approver.questions) <= ids
    owner, state, ev = setup_shop(tmp_path, "flower")
    _, tools = session_and_tools(owner, state, ev["F1"])
    assert "없음" in tools["lookup"].invoke({"name": "answers.run"})
    assert "answers" not in tools["lookup"].invoke({"name": "nope"})


def test_rerun_after_crash_is_not_duplicate_of_its_own_case(tmp_path):
    """승인 카드가 뜬 채 끊긴 뒤 같은 이벤트를 다시 돌리면, 1차 시도가 연 건은 중복 근거가 아니다."""
    owner, state, ev = setup_shop(tmp_path, "flower")

    class Crash:
        def decide(self, req):
            raise RuntimeError("서버 꺼짐")

    with pytest.raises(RuntimeError):
        run_events(owner, state, script(F1_SEND), fake_classifier, Crash(), events=[ev["F1"]], say=lambda _: None)
    assert history(state, "flower")["cases"]["F1"]["status"] == "열림" and outbox(state, "flower") == []

    # (가) 같은 이벤트 다시: 자기 건(F1)을 중복으로 보지 않고 다시 판단해서 보낸다
    said = []
    res = run_events(owner, state, script(F1_SEND), fake_classifier, Owner({"F1": [("approve", "")]}),
                     events=[ev["F1"]], say=said.append)
    assert "link:새 건" in " ".join(said) and "link:중복" not in " ".join(said)
    assert res.outcomes[0].case_id == "F1" and res.outcomes[0].sent == 1 and len(outbox(state, "flower")) == 1

    # (나) 다른 이벤트가 같은 글자로 오면 전처럼 중복
    again = Event(**{**ev["F1"].model_dump(), "id": "F2"})
    said = []
    silent = READ + [("record_decision", {"action": "침묵", "reason": "F1과 같은 문의", "clause_ids": [], "duplicate_of": "F1"})]
    res = run_events(owner, state, script(silent), fake_classifier, Owner({}), events=[again], say=said.append)
    assert "link:중복" in " ".join(said) and res.outcomes[0].action == "침묵"


def test_owner_approval_is_recorded(tmp_path):
    """사장님이 '승인 · 보내요'를 누른 것도 판단 기록에 한 줄 남는다(이벤트, 건, 버전, 보낸 초안의 멱등키).
    판단 기록을 읽는 쪽(trace 내보내기·평가)은 새 줄 때문에 이 이벤트를 다르게 읽지 않는다."""
    from flow_sentinel.traces import event_kind

    owner, state, ev = setup_shop(tmp_path, "flower")
    run_events(owner, state, script(F1_SEND), fake_classifier, Owner({"F1": [("approve", "")]}),
               events=[ev["F1"]], say=lambda _: None)
    h = history(state, "flower")
    assert [d["action"] for d in h["decisions"]] == ["승인 요청", "사장님 승인"]
    ok = h["decisions"][-1]
    assert (ok["event_id"], ok["case_id"], ok["version"], ok["send_key"]) == ("F1", "F1", 1, "민지 님|F1|v1")
    assert h["sent"] == [ok["send_key"]]
    assert event_kind(h, "F1") == ("정상", "선금 안내")


def test_send_before_decision_can_retry_after_recording(tmp_path):
    """실제 실행 F3: 판단 기록 전에 보내려다 막힌 뒤, 기록하고 다시 보내면 승인 화면까지 간다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    early = F1_SEND[:-2] + [F1_SEND[-1], F1_SEND[-2], F1_SEND[-1]]  # 발송 → 기록 → 다시 발송
    boss = Owner({"F1": [("approve", "")]})
    res = run_events(owner, state, script(early), fake_classifier, boss, events=[ev["F1"]], say=lambda _: None)
    o = res.outcomes[0]
    assert len(o.blocked) == 1 and "아직 판단을 기록하지 않았어요" in o.blocked[0]
    assert len(boss.seen) == 1 and o.sent == 1


F3_SEND = READ + [
    ("calc_quote", {"items": [{"name": "꽃바구니", "qty": 2}], "table": "stock", "distance_km": 2,
                    "deposit_over": 150000, "deposit_percent": 30, "clause_ids": ["C2", "C3"]}),
    ("record_decision", {"action": "승인 요청", "reason": "꽃바구니 2개로 정정", "clause_ids": ["C1", "C2"]}),
    ("send_message", {"text": "꽃바구니 2개로 바꿨어요. 합계 180,000원 → 120,000원, 선금 54,000원 → 없음이에요.",
                      "clause_ids": ["C1", "C2"]}),
]


def test_rerun_of_correction_after_crash_is_not_duplicate(tmp_path):
    """정정 문자의 승인 카드가 뜬 채 끊긴 뒤 같은 정정 문자를 다시 돌려도, 1차 때와 같은 판단(승인 요청)이 나온다.
    정정은 원래 건(F1)에 붙어서, 다시 돌리면 그 건에 남은 자기 글자를 '중복'으로 잘못 봤다."""
    owner, state, ev = setup_shop(tmp_path, "flower")

    class CrashOnF3(Owner):
        def decide(self, req):
            if req.event.id == "F3":
                raise RuntimeError("서버 꺼짐")
            return super().decide(req)

    run_events(owner, state, script(F1_SEND), fake_classifier, Owner({"F1": [("approve", "")]}),
               events=[ev["F1"]], say=lambda _: None)
    with pytest.raises(RuntimeError):
        run_events(owner, state, script(F3_SEND), fake_classifier, CrashOnF3({}), events=[ev["F3"]], say=lambda _: None)
    first = history(state, "flower")["cases"]["F1"]
    assert first["version"] == 2 and first["events"] == ["F1", "F3"]

    said = []
    boss = Owner({"F3": [("approve", "")]})
    res = run_events(owner, state, script(F3_SEND), fake_classifier, boss, events=[ev["F3"]], say=said.append)
    log = " ".join(said)
    assert "link:정정" in log and "link:중복" not in log
    o = res.outcomes[0]
    assert o.action == "승인 요청" and o.case_id == "F1" and o.blocked == [] and o.sent == 1
    # 1차 시도가 이미 올린 버전(v2)을 다시 쓴다. 정정 전 사실(꽃다발 4개)도 그대로라 '180,000원 → 120,000원'이 통과한다
    case = history(state, "flower")["cases"]["F1"]
    assert (boss.seen[0].case_id, boss.seen[0].version) == ("F1", 2) and case["version"] == 2
    assert case["events"] == ["F1", "F3"] and case["facts"]["items"] == [{"name": "꽃바구니", "qty": 2}]

    # 다른 이벤트가 같은 정정 글자로 오면 전처럼 중복
    again = Event(**{**ev["F3"].model_dump(), "id": "F3b"})
    said = []
    silent = READ + [("record_decision", {"action": "침묵", "reason": "F3과 같은 문자", "clause_ids": [], "duplicate_of": "F1"})]
    from judge_fixtures import FACTS
    FACTS["F3b"] = FACTS["F3"]
    try:
        res = run_events(owner, state, script(silent), fake_classifier, Owner({}), events=[again], say=said.append)
    finally:
        del FACTS["F3b"]
    assert "link:중복" in " ".join(said) and res.outcomes[0].action == "침묵"


def test_rerun_after_crash_leaves_one_decision_per_event(tmp_path):
    """끊긴 뒤 같은 이벤트를 다시 돌리면 판단 기록(decisions)엔 마지막 시도의 판단 한 줄만 남는다.
    1차 시도의 기록은 지우지 않고 '다시 돌림' 칸(retried)으로 옮긴다."""
    owner, state, ev = setup_shop(tmp_path, "flower")

    class Crash:
        def decide(self, req):
            raise RuntimeError("서버 꺼짐")

    blocked_then_crash = F1_SEND[:-1] + [
        ("send_message", {"text": "꽃다발 4개 99만 원이에요.", "clause_ids": ["C1"]}),  # 코드가 막는 초안
        F1_SEND[-1],
    ]
    with pytest.raises(RuntimeError):
        run_events(owner, state, script(blocked_then_crash), fake_classifier, Crash(), events=[ev["F1"]], say=lambda _: None)
    assert [d["action"] for d in history(state, "flower")["decisions"]] == ["승인 요청", "코드 거부"]

    run_events(owner, state, script(F1_SEND), fake_classifier, Owner({"F1": [("approve", "")]}),
               events=[ev["F1"]], say=lambda _: None)
    h = history(state, "flower")
    assert [d["action"] for d in h["decisions"] if d["event_id"] == "F1"] == ["승인 요청", "사장님 승인"]
    old = h["retried"]
    assert [d["action"] for d in old] == ["승인 요청", "코드 거부"] and all(d["retried_at"] for d in old)
