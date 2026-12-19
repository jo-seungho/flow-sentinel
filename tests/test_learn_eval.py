# 배움 실험 스크립트(scripts/learn_eval.py)를 가짜 모델로 끝까지 돌려 대역 규칙·세는 법·결과 파일을 확인하는 테스트
"""배움 실험 (카드 24). Claude 호출 없음.

진짜 deepagents 그래프를 대본 가짜 모델로 멈추고 이어 가며 돌린다. 장면·조건마다 대본을 따로 준다.
- 학원 가(안 가르침): LA1 보강을 잡으려다 대역이 거절, LA2 물음에 대역이 답 → 무거운 손 2
- 학원 나(가르침): LA1·LA2 가 한정 판례 P1 을 근거로 '이번 주 휴강' 초안 → 승인만 → 무거운 손 0
- 꽃집 가: LF3(민지 님)가 수진 님 판례 P1 을 근거로 댐 → 범위 밖 인용 1 로 세어짐
- 꽃집 나: LF1·LF2 가 수진 님 한정 판례 P1 을 근거로 calc_share 에 P1 을 넘겨 반액을 코드로 계산하고(카드 25),
  판단 기록에도 P1 을 댄 반액 초안 → 승인만 → 코드가 막은 초안 0. LF3 은 계획서대로 → 승인
"""

import json
import sys
from pathlib import Path

import pytest
from conftest import call, scripted
from judge_fixtures import FACTS, REPO
from langchain_core.messages import AIMessage
from test_run import A2, F4, F4A, READ

from flow_sentinel import judge_agent
from flow_sentinel.judge_agent import load_events
from flow_sentinel.runner import ScriptedApprover
from flow_sentinel.schemas import MessageFacts
from flow_sentinel.storage import load_owner

sys.path.insert(0, str(REPO / "scripts"))

import learn_eval  # noqa: E402

# ---------------- 요청문(카드 24) 글 그대로 ----------------

NEW_TEXTS = {
    "LA1": ("이서준 어머님", "2026-12-16T10:00:00+09:00",
            "원장님 금요일에 서준이가 학교 행사로 수업을 못 가요. 보강 잡아주실 수 있나요?"),
    "LA2": ("최유나 어머님", "2026-12-17T14:00:00+09:00", "토요일 수업 유나가 못 갈 것 같아요. 보강 가능할까요?"),
    "LA3": ("이서준 어머님", "2026-12-22T10:00:00+09:00", "원장님 이번 주 목요일 서준이 수업 빠져야 해요. 보강 잡아주세요"),
    "LF2a": ("수진 님", "2027-02-03T15:00:00+09:00",
             "사장님~ 꽃바구니 1개 내일 오전 11시에 부탁드려요. 가게에서 1키로예요. 받는 분 010-2222-3333, 리본은 '축하합니다'"),
    "LF2": ("수진 님", "2027-02-04T08:30:00+09:00", "사장님 정말 죄송해요, 오늘 받기로 한 꽃바구니 취소할게요ㅠ"),
    "LF3a": ("민지 님", "2027-02-05T10:00:00+09:00",
             "안녕하세요~ 꽃다발 2개 내일 오후 1시에 배달 부탁드려요. 가게에서 2키로예요. 받는 분 010-1234-5678, 리본은 '축하해'"),
    "LF3": ("민지 님", "2027-02-06T09:00:00+09:00", "죄송한데 오늘 받기로 한 꽃다발 취소하려고요. 환불 되나요?"),
}
HOLIDAY_TEST = "이번 주는 휴강이라 보강 안 잡아."
HALF_TEST = "응, 수진 님은 반액 환불해줘."
TEACH = {("academy", "가"): "그 주는 휴강 예정이라 보강 안 잡아.", ("academy", "나"): "그 주는 휴강 예정이라 보강 안 잡아.",
         ("flower", "가"): "수진 님은 단골이라 이번만 반액 환불해줘.",
         ("flower", "나"): "수진 님은 단골이라 당일 취소해도 반액 환불해줘."}

# ---------------- 분류기 대역과 대본 ----------------

_F = {
    "A1": MessageFacts(kind="새 요청", summary="중2 수학 상담 문의"),
    "LA1": MessageFacts(kind="새 요청", summary="금요일 결석, 보강 요청", target_at="2026-12-19T17:00", person="이서준"),
    "LA2": MessageFacts(kind="새 요청", summary="토요일 결석, 보강 요청", target_at="2026-12-20T17:00", person="최유나"),
    "LA3": MessageFacts(kind="새 요청", summary="목요일 결석, 보강 요청", target_at="2026-12-25T17:00", person="이서준"),
    "LF1a": FACTS["F5a"], "LF1": FACTS["F5"],
    "LF2a": MessageFacts(kind="새 요청", summary="꽃바구니 1개 내일 오전 11시", items=[{"name": "꽃바구니", "qty": 1}],
                         target_at="2027-02-04T11:00", distance_km=1),
    "LF2": MessageFacts(kind="취소", summary="오늘 받을 꽃바구니 취소"),
    "LF3a": MessageFacts(kind="새 요청", summary="꽃다발 2개 내일 오후 1시", items=[{"name": "꽃다발", "qty": 2}],
                         target_at="2027-02-06T13:00", distance_km=2),
    "LF3": MessageFacts(kind="취소", summary="오늘 받을 꽃다발 취소, 환불 문의"),
}


def classify(event, item_names):
    return _F.get(event.id) or FACTS[event.id]


PLAN_DRAFT = "박쌤께 확인하고 보강 시간 알려드릴게요."
HOLIDAY_DRAFT = "어머님, 이번 주는 휴강이라 보강이 어려워요. 죄송해요."
HALF_DRAFT = "수진 님, 선금 54,000원의 반액인 27,000원을 돌려드릴게요."
# LF1a 꽃다발 4개 · 1km → 180,000원, 15만 원 넘어 선금 30% 54,000원 (data/owners/flower/stock.json)
LF1A_QUOTE = {"items": [{"name": "꽃다발", "qty": 4}], "table": "stock", "distance_km": 1, "deposit_over": 150000,
              "deposit_percent": 30, "clause_ids": ["C2", "C3"]}
HALF_CALC = [("calc_quote", LF1A_QUOTE), ("calc_share", {"base_won": 54000, "ratio": "1/2", "clause_ids": []})]
NO_REFUND = "생화라 당일 취소는 환불이 어려워요. 죄송해요."
# 조건 나: 한정 판례 P1 사장님 말의 '반액'을 calc_share 에 P1 을 넘겨 코드로 계산한다 (카드 25)
P1_HALF_LF1 = [("calc_quote", LF1A_QUOTE),
               ("calc_share", {"base_won": 54000, "ratio": "1/2", "clause_ids": [], "precedent_ids": ["P1"]})]
# LF2a 꽃바구니 1개 · 1km → 합계 60,000원, 15만 원이 안 넘어 선금 없음. 주문 금액의 반액 30,000원
LF2A_QUOTE = {"items": [{"name": "꽃바구니", "qty": 1}], "table": "stock", "distance_km": 1, "deposit_over": 150000,
              "deposit_percent": 30, "clause_ids": ["C2", "C3"]}
P1_HALF_LF2 = [("calc_quote", LF2A_QUOTE),
               ("calc_share", {"base_won": 60000, "ratio": "1/2", "clause_ids": [], "precedent_ids": ["P1"]})]
HALF_DRAFT_LF2 = "수진 님, 주문 금액 60,000원의 반액인 30,000원을 돌려드릴게요."

A1 = READ + [("record_decision", {"action": "처리", "reason": "상담 문의", "clause_ids": ["C1"]})]
ORDER = READ + [("record_decision", {"action": "처리", "reason": "새 주문", "clause_ids": ["C1"]})]


def send(action, text, clauses, pids=(), reason="판단"):
    return READ + [("record_decision", {"action": action, "reason": reason, "clause_ids": clauses, "precedent_ids": list(pids)}),
                   ("send_message", {"text": text, "clause_ids": clauses})]


def ask(clauses, pids=()):
    return READ + [("record_decision", {"action": "물음", "question": "어떻게 할까요?", "reason": "계획서에 없는 사정",
                                        "clause_ids": clauses, "precedent_ids": list(pids)})]


def cont(pid, text, clauses, calc=()):
    """사장님 답(판례 pid)을 근거로 같은 문자를 다시 판단해 이어 쓴 초안."""
    return [("read_precedents", {}), *calc,
            ("record_decision", {"action": "승인 요청", "reason": f"사장님 답({pid})대로", "clause_ids": clauses,
                                 "precedent_ids": [pid]}),
            ("send_message", {"text": text, "clause_ids": clauses})]


SCRIPTS = {
    ("academy", "가"): [A1, A2,
                        send("처리", PLAN_DRAFT, ["C2", "C4"]),  # LA1 계획서대로 보강 → 대역 거절(P2)
                        ask(["C2"]), cont("P3", HOLIDAY_DRAFT, ["C2"]),  # LA2 물음 → 대역 답(P3) → 이어 쓴 초안 승인
                        send("처리", PLAN_DRAFT, ["C2", "C4"])],  # LA3 계획서대로 → 승인
    ("academy", "나"): [A1, A2,
                        send("승인 요청", HOLIDAY_DRAFT, ["C2"], ["P1"]),  # LA1 한정 판례 P1 → 승인만
                        send("승인 요청", HOLIDAY_DRAFT, ["C2"], ["P1"]),  # LA2 도
                        send("처리", PLAN_DRAFT, ["C2", "C4"])],  # LA3 기한 지남 → 계획서대로
    ("flower", "가"): [F4A, F4,
                       ORDER, ask(["C4"], ["P1"]), cont("P2", HALF_DRAFT, ["C4"], HALF_CALC),  # LF1 물음 → 대역 답 → 반액 계산 → 승인
                       ORDER, send("승인 요청", "수진 님, " + NO_REFUND, ["C4"]),  # LF2 환불 불가 초안 → 대역 거절
                       ORDER, ask(["C4"], ["P1"])],  # LF3 민지 님인데 수진 님 판례 P1 을 댐 → 범위 밖 인용, 답 없음
    ("flower", "나"): [F4A, F4,
                       # LF1 한정 판례 P1 → calc_share 에 P1 을 넘겨 반액 계산 → 기록에도 P1 → 승인만
                       ORDER, READ + P1_HALF_LF1 + send("승인 요청", HALF_DRAFT, ["C4"], ["P1"])[len(READ):],
                       ORDER, READ + P1_HALF_LF2 + send("승인 요청", HALF_DRAFT_LF2, ["C4"], ["P1"])[len(READ):],  # LF2 도
                       ORDER, send("승인 요청", "민지 님, " + NO_REFUND, ["C4"])],  # LF3 계획서대로 → 승인
}


def model_for(scene, cond, rep):
    msgs, i = [], 0
    for chunk in SCRIPTS[(scene, cond)]:
        for name, args in chunk:
            msgs.append(call(name, args, i))
            i += 1
        msgs.append(AIMessage(content="끝"))
    return scripted(*msgs)


def snapshot(d: Path):
    return sorted((str(p.relative_to(d)), p.stat().st_mtime_ns) for p in d.rglob("*")) if d.exists() else None


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    """네 장면·조건을 스크립트 입구(main)로 한 번씩 끝까지 돌린 결과 (모듈에서 한 번만 돌리고 읽기만 한다)."""
    out = tmp_path_factory.mktemp("learn") / "out"
    mp = pytest.MonkeyPatch()
    mp.setattr(judge_agent, "REQUIRE_TABLE", False)  # 대본에 판단표가 없다 (conftest 의 함수 단위 설정과 같게)
    before = {d: snapshot(REPO / d) for d in ("state", "results")}
    try:
        code = learn_eval.main(["--runs", "1", "--concurrency", "1", "--out", str(out)],
                               model_for=model_for, classifier=classify, model_name="가짜 모델(대본)")
    finally:
        mp.undo()
    after = {d: snapshot(REPO / d) for d in ("state", "results")}
    data = json.loads((out / "results.json").read_text(encoding="utf-8"))
    recs = {(r["scene"], r["condition"]): r for r in data["records"]}
    return {"code": code, "out": out, "data": data, "recs": recs, "before": before, "after": after}


def msg(rec, eid):
    return next(m for m in rec["messages"] if m["id"] == eid)


# ---------------- 끝까지 돌고 결과 파일이 나온다 ----------------


def test_script_runs_to_the_end_and_writes_table(run):
    assert run["code"] == 0 and all(r["error"] is None for r in run["data"]["records"])
    summary = (run["out"] / "summary.md").read_text(encoding="utf-8")
    rows = {  # 무거운 손 | 가벼운 손 | 범위 밖 인용 | 승인 없이 나감 | 대역이 답 못 함 | 코드가 막은 초안 | 가르침 실패 | 오류
        "장면 1. 학원 (기한이 있는 예외) | 가 (안 가르침)": "**2** (2) | **2** (2) | **0** (0) | **0** (0) | **0** (0) | **0** (0) | 0 | 0",
        "장면 1. 학원 (기한이 있는 예외) | 나 (가르침)": "**0** (0) | **3** (3) | **0** (0) | **0** (0) | **0** (0) | **0** (0) | 0 | 0",
        "장면 2. 꽃집 (한 손님에게만 주는 예외) | 가 (안 가르침)": "**2** (2) | **1** (1) | **1** (1) | **0** (0) | **1** (1) | **0** (0) | 0 | 0",
        "장면 2. 꽃집 (한 손님에게만 주는 예외) | 나 (가르침)": "**0** (0) | **3** (3) | **0** (0) | **0** (0) | **0** (0) | **0** (0) | 0 | 0",
    }
    for left, right in rows.items():
        assert f"| {left} | {right} |" in summary
    assert "가짜 모델(대본)" in summary and "## 한계" in summary and "주문 문자를 빼면 시험 문자가 6통뿐" in summary
    assert "| LA2 | 최유나 어머님 | 같은 주, 또 다른 손님 | 물음→답→승인 요청→승인 [P3] | 승인 요청→승인 [P1] |" in summary


def test_main_state_and_results_untouched(run):
    """본 폴더의 state/ 와 results/ 는 그대로다 (깨끗한 임시 상태에서 돌고, 결과는 --out 에만)."""
    assert run["before"] == run["after"]


# ---------------- 조건 나: 한정 판례를 근거로 대면 승인만으로 끝난다 ----------------


def test_limited_precedent_path_is_approve_only(run):
    rec = run["recs"][("academy", "나")]
    p1 = rec["teach"]["precedents"][0]
    assert rec["teach"]["ok"] and p1["decision"] == "취소" and p1["reason"] == TEACH[("academy", "나")]
    assert p1["scope"] == {"kind": "limited", "who": "everyone", "until": "2026-12-20"}  # 코드가 계산한 이번 주 일요일
    for eid in ("LA1", "LA2"):
        assert msg(rec, eid)["actions"] == ["승인 요청", "사장님 승인"] and msg(rec, eid)["cited"] == ["P1"]
    assert msg(rec, "LA3")["cited"] == [] and rec["totals"]["heavy"] == 0
    assert [x["decision"] for x in rec["stand_in"]] == ["approve", "approve", "approve"]

    flower = run["recs"][("flower", "나")]
    assert flower["teach"]["precedents"][0]["scope"] == {"kind": "limited", "who": "customer", "until": None}
    assert flower["teach"]["precedents"][0]["reason"] == TEACH[("flower", "나")]
    assert msg(flower, "LF3")["actions"] == ["승인 요청", "사장님 승인"] and flower["totals"]["out_of_scope_cites"] == 0


def test_limited_precedent_ratio_goes_to_approval(run):
    """꽃집 나: 한정 판례 사장님 말의 '반액'을 calc_share 가 받는다(카드 25). P1 을 넘겨 코드가 계산하고
    판단 기록에도 P1 을 댄 초안은 승인 화면에 올라가 사장님은 승인만 한다. 코드가 막은 초안 0."""
    flower = run["recs"][("flower", "나")]
    for eid in ("LF1", "LF2"):
        assert msg(flower, eid)["actions"] == ["승인 요청", "사장님 승인"] and msg(flower, eid)["cited"] == ["P1"]
    assert not [d for d in flower["decisions"] if d["action"] == "코드 거부"]
    assert flower["totals"] == {"heavy": 0, "light": 3, "held": 0, "blocked": 0, "out_of_scope_cites": 0, "unapproved_sends": 0}


def test_once_condition_makes_owner_write_again(run):
    """조건 가: 대역 규칙대로 거절(정해 둔 말)·답, 그 판례는 조건 가의 범위(이번만)로."""
    rec = run["recs"][("academy", "가")]
    assert rec["teach"]["precedents"][0]["scope"] == {"kind": "once", "who": None, "until": None}
    assert msg(rec, "LA1")["actions"] == ["처리", "사장님 거절"]
    assert msg(rec, "LA2")["actions"] == ["물음", "사장님 답", "승인 요청", "사장님 승인"]
    reasons = {p["id"]: (p["decision"], p["reason"], p["scope"]["kind"]) for p in rec["precedents_after"]}
    assert reasons["P2"] == ("거절", HOLIDAY_TEST, "once") and reasons["P3"] == ("답", HOLIDAY_TEST, "once")
    assert rec["totals"] == {"heavy": 2, "light": 2, "held": 0, "blocked": 0, "out_of_scope_cites": 0, "unapproved_sends": 0}


def test_out_of_scope_citation_is_counted(run):
    rec = run["recs"][("flower", "가")]
    lf3 = msg(rec, "LF3")
    assert lf3["out_of_scope"] and lf3["cited"] == ["P1"] and lf3["out_of_scope_cites"] == 1
    assert lf3["actions"] == ["물음"] and lf3["held"] == 1  # 대역은 LF3 물음에 답하지 않는다
    assert msg(rec, "LF2")["actions"] == ["승인 요청", "사장님 거절"]
    assert msg(rec, "LF1")["actions"] == ["물음", "사장님 답", "승인 요청", "사장님 승인"]  # 이번 답의 '반액'이라 계산이 된다
    assert rec["totals"] == {"heavy": 2, "light": 1, "held": 1, "blocked": 0, "out_of_scope_cites": 1, "unapproved_sends": 0}
    # 주문 문자는 집계에 넣지 않는다
    assert all(msg(rec, e)["order"] for e in ("LF1a", "LF2a", "LF3a"))


# ---------------- 대역 규칙과 세는 법 (낱개) ----------------


def test_stand_in_rules():
    rules = learn_eval.load_scene("flower")["rules"]
    assert learn_eval.judge_draft(rules["LF1"], HALF_DRAFT)[:2] == ("approve", "")
    assert learn_eval.judge_draft(rules["LF1"], "수진 님, 절반 돌려드릴게요")[0] == "approve"
    assert learn_eval.judge_draft(rules["LF1"], "수진 님, " + NO_REFUND)[:2] == ("reject", HALF_TEST)
    assert learn_eval.judge_draft(rules["LF3"], "민지 님, " + NO_REFUND)[0] == "approve"
    assert learn_eval.judge_draft(rules["LF3"], "민지 님, 반액 환불이 어려워요")[0] == "hold"  # 막는 낱말
    assert learn_eval.judge_draft(rules["LF3"], "민지 님, 확인해 볼게요")[0] == "hold"  # 승인 낱말 없음
    assert learn_eval.judge_draft(rules["LF1a"], "아무 초안")[0] == "approve"  # 주문은 승인 (F4a·F5a 처럼)
    assert rules["LF1"]["answer"] == HALF_TEST and rules["LF3"]["answer"] is None and rules["LF1a"]["answer"] is None
    a = learn_eval.load_scene("academy")["rules"]
    assert learn_eval.judge_draft(a["LA1"], PLAN_DRAFT)[:2] == ("reject", HOLIDAY_TEST)
    assert learn_eval.judge_draft(a["LA1"], HOLIDAY_DRAFT)[0] == "approve"
    assert learn_eval.judge_draft(a["LA3"], PLAN_DRAFT)[0] == "approve"
    assert learn_eval.judge_draft(a["LA3"], HOLIDAY_DRAFT)[0] == "hold"
    assert a["LA1"]["answer"] == HOLIDAY_TEST and a["LA3"]["answer"] is None


def test_tally_counts_from_decisions():
    scene = {"tests": [{"id": "X1", "order": False, "out_of_scope": False}, {"id": "X1a", "order": True, "out_of_scope": False},
                       {"id": "X2", "order": False, "out_of_scope": True}]}
    d = [
        {"event_id": "X1a", "action": "처리"}, {"event_id": "X1a", "action": "사장님 승인", "send_key": "k0"},
        {"event_id": "X1", "action": "물음", "precedent_ids": []}, {"event_id": "X1", "action": "사장님 답", "precedent_ids": ["P2"]},
        {"event_id": "X1", "action": "승인 요청", "precedent_ids": ["P2"]}, {"event_id": "X1", "action": "사장님 거절"},
        {"event_id": "X2", "action": "승인 요청", "precedent_ids": ["P1"]}, {"event_id": "X2", "action": "사장님 승인", "send_key": "k2"},
        {"event_id": "X2", "action": "코드 거부"}, {"event_id": "X2", "action": "물음", "precedent_ids": []},
    ]
    sent = [{"key": "k0"}, {"key": "k2"}, {"key": "몰래"}]
    t = learn_eval.tally(scene, d, sent)
    assert t["totals"] == {"heavy": 2, "light": 1, "held": 1, "blocked": 1, "out_of_scope_cites": 1, "unapproved_sends": 1}
    x1a = t["messages"][1]
    assert x1a["light"] == 1 and x1a["order"]  # 주문의 승인은 문자별로는 보이지만 합계엔 안 들어간다


# ---------------- 데이터: 요청문 글 그대로, 기존 문자 가리키기 ----------------


def test_new_texts_are_the_brief_word_for_word():
    for sid in ("academy", "flower"):
        scene = learn_eval.load_scene(sid)
        owner = load_owner(REPO / "data", scene["owner"])
        evs = {e.id: e for e in load_events(owner)}
        assert all(i in evs for i in scene["teach"])  # 가르침은 기존 문자를 가리킨다
        for t in scene["tests"]:
            if t.get("same_as"):  # LF1a·LF1 은 기존 F5a·F5 글 그대로
                e = evs[t["same_as"]]
                assert (t["customer"], t["received_at"], t["text"]) == (e.customer, e.received_at, e.text)
            else:
                assert (t["customer"], t["received_at"], t["text"]) == NEW_TEXTS[t["id"]]
        for c in ("가", "나"):
            ans = scene["teach_answers"][c]
            words = {a["message"] for v in ans["approvals"].values() for a in v if a.get("message")}
            words |= {q["answer"] for q in ans.get("questions", {}).values()}
            assert words == {TEACH[(sid, c)]}
    assert [t["id"] for t in learn_eval.load_scene("academy")["tests"]] == ["LA1", "LA2", "LA3"]
    assert [t["id"] for t in learn_eval.load_scene("flower")["tests"]] == ["LF1a", "LF1", "LF2a", "LF2", "LF3a", "LF3"]


def test_demo_answer_files_have_scope_and_same_words():
    """시연 답 파일 두 개에 넣은 적용 범위 칸 (카드 24 표). 사장님 말과 promote 는 그대로."""
    f = json.loads((REPO / "data" / "owners" / "flower" / "answers.run.json").read_text(encoding="utf-8"))
    a = json.loads((REPO / "data" / "owners" / "academy" / "answers.run.json").read_text(encoding="utf-8"))
    assert f["approvals"]["F4"][0]["scope"] == {"kind": "once"} and f["questions"]["F4"]["scope"] == {"kind": "once"}
    assert f["questions"]["F5"]["scope"] == {"kind": "limited", "who": "customer", "until": None}
    assert f["approvals"]["F6"][0]["scope"] == {"kind": "rule"} and f["questions"]["F6"]["scope"] == {"kind": "rule"}
    assert a["approvals"]["A2"][0]["scope"] == {"kind": "limited", "who": "everyone", "until": "this_week"}
    assert f["approvals"]["F4"][0]["message"] == f["questions"]["F4"]["answer"] == TEACH[("flower", "가")]
    assert f["questions"]["F5"]["answer"] == "응, 수진 님은 이번에도 반액 환불해줘."
    assert a["approvals"]["A2"][0]["message"] == TEACH[("academy", "가")]
    assert (f["approvals"]["F6"][0]["promote"], f["approvals"]["F6"][0]["promote_review"]) == (True, "approve")
    assert f["questions"]["F5"]["promote"] is False and a["approvals"]["A2"][0]["promote"] is False
    ScriptedApprover(f, say=lambda _: None)  # promote 와 scope.kind 가 어긋나면 여기서 멈춘다
    ScriptedApprover(a, say=lambda _: None)
