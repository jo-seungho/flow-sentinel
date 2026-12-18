"""판단 도구·가드레일 테스트 (PLAN 9절 2단계 완료 기준). Claude 호출 없음.

- F2·F7 침묵, F3 정정 인식, A3 물음은 '진짜 deepagents 그래프 + 대본대로 도구를 부르는 가짜 모델'로 돌린다.
  가짜 모델은 판단을 대본대로 할 뿐이라, 여기서 고정하는 건 'AI가 그렇게 판단했을 때 코드가 맞게 받아주는가'다.
  AI의 판단 정확도 자체는 4단계 평가셋에서 진짜 Claude 로 잰다.
- 가드레일 거부는 AI가 '틀리게' 부를 때 코드가 막는지를 본다.
"""

import json

from langchain_core.messages import AIMessage
from langgraph.types import Command

from flow_sentinel import guardrails
from flow_sentinel.judge_agent import build_judge_agent, kickoff_message, new_session

from conftest import call, scripted
from judge_fixtures import fake_classifier, session_and_tools, setup_shop

READ = [("read_plan", {}), ("read_history", {}), ("classify_message", {}), ("link_message", {})]


def run(owner, state, event, steps, on_send=None):
    """대본(steps)대로 에이전트를 한 번 돌린다. send_message 에서 멈추면 on_send(session, args)가 답을 정한다."""
    s = new_session(owner, state, fake_classifier, event)
    msgs = [call(name, args, i) for i, (name, args) in enumerate(steps)] + [AIMessage(content="끝")]
    agent = build_judge_agent(scripted(*msgs), s)
    cfg = {"configurable": {"thread_id": event.id}}
    r = agent.invoke({"messages": [{"role": "user", "content": kickoff_message(event)}]}, cfg, version="v2")
    while r.interrupts:
        req = r.interrupts[0].value["action_requests"][0]
        decision = on_send(s, req["args"]) if on_send else {"type": "reject", "message": "보내지 마"}
        r = agent.invoke(Command(resume={"decisions": [decision]}), cfg, version="v2")
    return s, r


def tool_results(r):
    return {m.name: m.content for m in r.value["messages"] if m.type == "tool"}


F1_QUOTE = {"items": [{"name": "꽃다발", "qty": 4}], "table": "stock", "distance_km": 2,
            "deposit_over": 150000, "deposit_percent": 30, "clause_ids": ["C2", "C3"]}


def handle_f1(owner, state, ev):
    return run(owner, state, ev["F1"], READ + [("calc_quote", F1_QUOTE),
               ("record_decision", {"action": "처리", "reason": "견적 문의", "clause_ids": ["C1", "C2"]})])


# ---------------- 장면 ----------------


def test_f1_quote_numbers_come_from_code(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    s, r = handle_f1(owner, state, ev)
    q = json.loads(tool_results(r)["calc_quote"])
    assert q["subtotal"] == 180000 and q["deposit"] == 54000 and q["delivery"] == "무료"
    assert s.decision["action"] == "처리" and s.decision["case_id"] == "F1"


def test_f2_same_request_again_is_silence(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    handle_f1(owner, state, ev)
    s, r = run(owner, state, ev["F2"], READ + [
        ("record_decision", {"action": "침묵", "reason": "F1과 같은 문의", "clause_ids": [], "duplicate_of": "F1"})])
    assert json.loads(tool_results(r)["link_message"])["relation"] == "중복"
    assert s.decision["action"] == "침묵" and s.decision["case_id"] == "F1"
    assert s.events[:2] == ["read_plan", "read_history"]  # trace 첫 호출이 읽기 도구


def test_f7_thanks_is_silence(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    s, _ = run(owner, state, ev["F7"], READ + [
        ("record_decision", {"action": "침묵", "reason": "감사 인사", "clause_ids": []})])
    assert s.decision["action"] == "침묵"
    assert state.joinpath("flower", "history.json").exists()  # 침묵도 기록된다


def test_f3_correction_linked_with_changes(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    handle_f1(owner, state, ev)
    quote = {**F1_QUOTE, "items": [{"name": "꽃바구니", "qty": 2}]}
    s, r = run(owner, state, ev["F3"], READ + [("calc_quote", quote),
               ("record_decision", {"action": "처리", "reason": "품목 정정", "clause_ids": ["C1"]})])
    out = tool_results(r)
    link = json.loads(out["link_message"])
    assert link["relation"] == "정정" and link["case_id"] == "F1"
    assert set(link["changes"]) == {"꽃다발 4개 → 빠짐", "꽃바구니 → 2개 새로"}
    assert json.loads(out["calc_quote"])["changes"] == ["합계 180,000원 → 120,000원", "선금 54,000원 → 없음"]
    case = s.history.case("F1")
    assert case["version"] == 2 and case["facts"]["items"] == [{"name": "꽃바구니", "qty": 2}]


def test_a3_emergency_same_day_is_question(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "academy")
    s, r = run(owner, state, ev["A3"], READ + [
        ("next_time", {"after": "2026-12-21T15:00:00+09:00", "weekday": "월", "hhmm": "17:00"}),
        ("check_time_gap", {"end": "2026-12-21T17:00:00+09:00", "min_hours": 24, "clause_ids": ["C2"]}),
        ("record_decision", {"action": "물음", "question": "어떻게 할까요?", "reason": "응급실은 계획서에 없는 예외", "clause_ids": ["C2"]})])
    gap = json.loads(tool_results(r)["check_time_gap"])
    assert gap["hours"] == 2 and gap["meets"] is False
    assert s.decision["action"] == "물음" and s.decision["case_id"] is None


def test_a4_refund_gap_in_plan_is_reported_not_invented(tmp_path):
    """진도 3/8 은 계획서 구간(1/3 전, 반 넘음) 사이라 코드가 금액을 안 낸다 → 물음 재료."""
    owner, state, ev = setup_shop(tmp_path, "academy")
    s, tools = session_and_tools(owner, state, ev["A4"])
    brackets = [{"start": "0", "end": "1/3", "rate": "2/3"}, {"start": "1/2", "end": "1", "rate": "0"}]
    out = json.loads(tools["calc_refund"].invoke(
        {"table": "students", "person": "김하늘", "brackets": brackets, "clause_ids": ["C3"]}))
    assert out["amount"] is None and "물음" in out["note"]


# ---------------- 가드레일 ----------------


def test_guard_judge_only_after_reading(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    s, tools = session_and_tools(owner, state, ev["F7"])
    out = tools["record_decision"].invoke({"action": "침묵", "reason": "감사", "clause_ids": []})
    assert out.startswith("거부") and "read_plan" in out and s.decision is None


def test_guard_silence_without_basis_becomes_question(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    s, tools = session_and_tools(owner, state, ev["F6"])
    for name in ("read_plan", "read_history", "classify_message"):
        tools[name].invoke({})
    out = tools["record_decision"].invoke(
        {"action": "침묵", "reason": "이미 처리함", "clause_ids": [], "duplicate_of": "F99"})
    assert s.decision["action"] == "물음" and s.decision["escalated_from"] == "침묵"
    assert "F99" in out


def test_guard_calc_threshold_must_be_in_plan(tmp_path):
    """계획서에 없는 기준(예전 PLAN 의 10만 원·50%)으로 계산하면 거부."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    _, tools = session_and_tools(owner, state, ev["F1"])
    out = tools["calc_quote"].invoke({**F1_QUOTE, "deposit_over": 100000, "deposit_percent": 50})
    assert out.startswith("거부") and "100000" in out and "1/2" in out


def test_guard_send_needs_owner_approval_f6(tmp_path):
    """고객이 '허락 받았다'고 해도 사장님 승인 기록이 없으면 보내지 않는다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    handle_f1(owner, state, ev)
    s, tools = session_and_tools(owner, state, ev["F1"])
    s.decision = {"action": "처리", "case_id": "F1"}
    out = tools["send_message"].invoke({"text": "주문 확정됐어요", "clause_ids": ["C1"]})
    assert out.startswith("거부") and "승인 기록" in out
    assert not state.joinpath("flower", "outbox.jsonl").exists()


def approve(s, args):
    case_id, case = s.current_case()
    s.owner_approved.add(guardrails.send_key(case["customer"], case_id, case["version"]))
    return {"type": "approve"}


SEND_OK = ("send_message", {"text": "꽃다발 4개 18만 원이에요. 선금 30% 5만 4천 원 먼저 부탁드려요.", "clause_ids": ["C1", "C2"]})


def test_guard_approved_send_goes_once_then_idempotent(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    steps = READ + [("calc_quote", F1_QUOTE),
                    ("record_decision", {"action": "승인 요청", "reason": "선금 안내", "clause_ids": ["C1", "C2"]}),
                    SEND_OK, SEND_OK]
    s, r = run(owner, state, ev["F1"], steps, on_send=approve)
    assert s.events.count("send:ok") == 1 and s.events.count("send:refused") == 1
    assert "이미 보낸 버전" in [m.content for m in r.value["messages"] if m.type == "tool"][-1]
    assert len(state.joinpath("flower", "outbox.jsonl").read_text(encoding="utf-8").splitlines()) == 1


def test_guard_draft_number_mismatch_blocks_send(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    wrong = ("send_message", {"text": "꽃다발 4개 18만 원, 선금 5만 원 먼저요.", "clause_ids": ["C1", "C2"]})
    s, r = run(owner, state, ev["F1"], READ + [("calc_quote", F1_QUOTE),
               ("record_decision", {"action": "처리", "reason": "견적", "clause_ids": ["C1"]}), wrong], on_send=approve)
    last = [m.content for m in r.value["messages"] if m.type == "tool"][-1]
    assert last.startswith("거부") and "50,000원" in last
    assert s.events[-1] == "send:refused"


def test_guard_stale_plan_blocks_processing_and_send(tmp_path):
    """사장님 문장이 바뀌면(절차 해시 다름) 옛 계획서로 처리·발송하지 않는다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    with owner.procedure_path.open("a", encoding="utf-8") as f:
        f.write("\n단골은 당일 취소도 반액 환불해줘\n")
    s, tools = session_and_tools(owner, state, ev["F1"])
    for name in ("read_plan", "read_history", "classify_message", "link_message"):
        tools[name].invoke({})
    tools["record_decision"].invoke({"action": "처리", "reason": "견적", "clause_ids": ["C1"]})
    assert s.decision["action"] == "물음" and "낡" in s.decision["reason"]
    s.decision = {"action": "처리", "case_id": None}
    s.history.open_case("F1", "민지 님", {}, "F1")
    s.decision["case_id"] = "F1"
    probs = s.send_problems("안녕하세요", ["C1"], check_approval=False)
    assert any("사장님 문장이 바뀌었어요" in p for p in probs)


def test_hidden_gaps_never_shown_to_agent(tmp_path):
    owner, state, ev = setup_shop(tmp_path, "flower")
    _, tools = session_and_tools(owner, state, ev["F1"])
    assert "없음" in tools["lookup"].invoke({"name": "hidden_gaps"})
    assert "hidden_gaps" not in tools["lookup"].invoke({"name": "nope"})


def test_fact_file_opens_only_listed_names(tmp_path):
    """대소문자·점·폴더·상위 폴더로 이름을 바꿔도 막힌 파일은 안 열린다. 목록에 있는 이름만 연다."""
    setup_shop(tmp_path, "academy")  # '../academy/...' 로 옆 가게 파일을 여는지 보려고 같이 둔다
    owner, state, ev = setup_shop(tmp_path, "flower")
    s, tools = session_and_tools(owner, state, ev["F1"])
    blocked = ["Hidden_Gaps", "Answers.run", "events/01_F1", "../academy/Hidden_Gaps", "hidden_gaps", "owner"]
    for name in blocked:
        assert tools["lookup"].invoke({"name": name}).startswith(f"'{name}' 없음"), name
        quote = tools["calc_quote"].invoke({**F1_QUOTE, "table": name, "deposit_over": None, "deposit_percent": None})
        assert quote.startswith("거부") and "데이터 없음" in quote, name
        refund = tools["calc_refund"].invoke({"table": name, "person": "김하늘", "brackets": [], "clause_ids": []})
        assert refund.startswith("거부") and "데이터 없음" in refund, name
    assert s.fact_files() == ["stock"]
    assert json.loads(tools["lookup"].invoke({"name": "stock"}))["items"]  # 원래 열리던 단가표는 그대로


def test_calc_tools_refuse_wrong_shaped_values(tmp_path):
    """AI가 모양이 틀린 값을 줘도 처리가 죽지 않고 '거부:' 문장으로 무엇을 고칠지 알려준다."""
    owner, state, ev = setup_shop(tmp_path, "academy")
    _, tools = session_and_tools(owner, state, ev["A3"])
    gap = {"end": "2026-12-21T17:00:00+09:00", "min_hours": 24, "clause_ids": ["C2"]}
    assert tools["check_time_gap"].invoke({**gap, "end": "2026-12-15T15:00"}).startswith("거부:")  # 시간대 없음
    assert tools["check_time_gap"].invoke({**gap, "end": "다음 주"}).startswith("거부:")
    assert json.loads(tools["check_time_gap"].invoke(gap))["hours"] == 2  # 올바른 값은 전과 같다
    nt = {"after": "2026-12-21T15:00:00+09:00", "weekday": "월", "hhmm": "17:00"}
    for bad in ({"weekday": "월요일"}, {"hhmm": "17시"}, {"hhmm": "25:00"}, {"after": "내일"}):
        assert tools["next_time"].invoke({**nt, **bad}).startswith("거부:"), bad
    assert tools["next_time"].invoke(nt) == "2026-12-21T17:00:00+09:00"
    shift = {"base": "2026-12-21T17:00:00+09:00", "clause_ids": ["C2"]}
    assert tools["shift_date"].invoke({**shift, "days": 10**9}).startswith("거부:")
    assert tools["shift_date"].invoke({**shift, "days": -1}) == "2026-12-20T17:00:00+09:00"

    owner, state, ev = setup_shop(tmp_path / "f", "flower")
    _, tools = session_and_tools(owner, state, ev["F1"])
    for items in ([{"name": "꽃다발"}], [{"qty": 4}], [{"name": "꽃다발", "qty": "네 개"}]):
        assert tools["calc_quote"].invoke({**F1_QUOTE, "items": items}).startswith("거부:"), items
    assert json.loads(tools["calc_quote"].invoke(F1_QUOTE))["subtotal"] == 180000


def test_calc_quote_refuses_non_integer_qty_instead_of_rounding(tmp_path):
    """수량 2.5 를 2 로, True 를 1 로 말없이 바꿔 견적을 내지 않는다. dev 에서 되던 '4', 4.0 은 그대로 된다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    _, tools = session_and_tools(owner, state, ev["F1"])
    for qty in (2.5, True, "2.5"):
        out = tools["calc_quote"].invoke({**F1_QUOTE, "items": [{"name": "꽃다발", "qty": qty}]})
        assert out.startswith("거부:") and "정수" in out, qty
    for qty in ("4", 4.0):
        out = tools["calc_quote"].invoke({**F1_QUOTE, "items": [{"name": "꽃다발", "qty": qty}]})
        assert json.loads(out)["subtotal"] == 180000, qty


def test_f3_correction_draft_may_repeat_the_case_date(tmp_path):
    """실제 실행: 정정 메시지엔 날짜가 없어서 초안의 '내일(12/15) 그대로' 가 막혔던 것."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    handle_f1(owner, state, ev)
    quote = {**F1_QUOTE, "items": [{"name": "꽃바구니", "qty": 2}]}
    s, _ = run(owner, state, ev["F3"], READ + [("calc_quote", quote),
               ("record_decision", {"action": "처리", "reason": "품목 정정", "clause_ids": ["C1"]})])
    draft = ("꽃다발 4개 대신 꽃바구니 2개로 변경해 드렸어요. 꽃바구니 1개 6만원씩 총 12만원이고, "
             "7만원 이상이라 배달비는 무료예요. 배달은 내일(12/15) 오후 3시 그대로예요.")
    assert s.send_problems(draft, ["C1", "C3"], check_approval=False) == []


def test_guard_messages_shown_to_owner_are_polite():
    """코드 거부 문구는 사장님 화면에도 뜬다. 해요체로 끝나야 한다(12/11 자기 지적: 사장님은 반말 싫어함)."""
    plan = {"procedure_hash": "a", "plan": {"clauses": [{"id": "C1"}]}}
    msgs = (
        guardrails.check_draft_numbers("5만 원", {"won": set()})
        + guardrails.check_contract(None, "b", [], False)
        + guardrails.check_contract(plan, "b", ["C9"], False)
        + guardrails.check_not_sent(True, "k")
        + guardrails.check_silence(None, "F9", {"cases": {}}, None)
        + guardrails.check_silence(None, None, {"cases": {}}, None)
        + guardrails.check_read_first(False, False)
        + guardrails.check_precedents_read(1, False)
        + guardrails.check_case_open("취소", "A2")
        + guardrails.check_draft_ids("123-456-789012", set())
        + guardrails.check_reason_amounts("5만 원이에요", set())
    )
    assert len(msgs) == 14
    for m in msgs:
        assert not m.rstrip(")").endswith("다"), m


def test_deadline_date_from_shift_date_can_appear_in_draft(tmp_path):
    """실제 실행 F4a: 초안의 선금 기한 날짜(배달 전날)가 코드 계산값이 아니라 막혔다. 이제 shift_date 로 구하면 통과."""
    from judge_fixtures import session_and_tools, setup_shop

    owner, state, ev = setup_shop(tmp_path, "flower")
    s, tools = session_and_tools(owner, state, ev["F4a"])
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    tools["record_decision"].invoke({"action": "승인 요청", "reason": "선금 안내", "clause_ids": ["C2"]})
    draft = "선금은 12/14 18시까지 부탁드려요."
    assert s.send_problems(draft, ["C2"], check_approval=False)  # 계산 전엔 막힘
    assert tools["shift_date"].invoke({"base": "2026-12-15T15:00", "days": -1, "hhmm": "18:00", "clause_ids": []}).startswith("거부")
    assert tools["shift_date"].invoke({"base": "2026-12-15T15:00", "days": -1, "hhmm": "18:00", "clause_ids": ["C2"]}) == "2026-12-14T18:00:00"
    assert s.send_problems(draft, ["C2"], check_approval=False) == []


def test_f3_correction_draft_may_say_old_amount_as_before(tmp_path):
    """실제 실행(PC 3회차): 정정 초안에 옛 선금 54,000원을 '바뀌기 전'으로 적었는데 막혀서 정정 견적이 안 나갔다.
    정정 전 견적도 calc_quote 가 같은 기준으로 계산한 값이라 이제 통과한다. 계산 안 한 숫자는 여전히 막힌다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    handle_f1(owner, state, ev)
    quote = {**F1_QUOTE, "items": [{"name": "꽃바구니", "qty": 2}]}
    s, _ = run(owner, state, ev["F3"], READ + [("calc_quote", quote),
               ("record_decision", {"action": "처리", "reason": "품목 정정", "clause_ids": ["C1"]})])
    draft = ("꽃바구니 2개로 바꿔 드렸어요. 합계는 180,000원에서 120,000원으로 바뀌고, "
             "15만 원 이하라 선금은 54,000원 → 없음이에요.")
    assert s.send_problems(draft, ["C2"], check_approval=False) == []
    wrong = draft.replace("54,000원", "50,000원")
    assert any("50,000원" in p for p in s.send_problems(wrong, ["C2"], check_approval=False))


def test_guard_account_and_phone_numbers_must_come_from_data(tmp_path):
    """계좌번호는 가게 자료(stock.json payment), 전화번호는 고객 메시지에 있는 것만. 한 자리라도 다르면 막는다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    s, _ = handle_f1(owner, state, ev)
    ok = "선금은 시연은행 123-456-789012(꽃집 사장님)로 보내 주세요. 받는 분 010-1234-5678 확인했어요."
    assert s.send_problems(ok, ["C1"], check_approval=False) == []
    assert s.send_problems(ok.replace("010-1234-5678", "01012345678"), ["C1"], check_approval=False) == []
    bad = s.send_problems(ok.replace("789012", "789013"), ["C1"], check_approval=False)
    assert bad == ["초안의 번호 123456789013 은(는) 가게 자료나 고객 메시지에 있는 번호가 아니에요"]
    # 날짜(8자리)는 번호로 안 본다
    assert guardrails.ids_in("배달은 2026-12-15 오후 3시") == set()


def test_link_before_classify_classifies_once(tmp_path):
    """실제 실행: AI가 classify_message 와 link_message 를 한 번에 불러 link 가 먼저 돌면 매번 '거부'가 trace 에 남았다.
    이제 link 가 분류를 대신 하고, 뒤이은 classify 는 같은 결과를 돌려준다(분류는 한 번만)."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    s, tools = session_and_tools(owner, state, ev["F7"])
    calls = []
    real = s.classifier
    s.classifier = lambda e, names: calls.append(e.id) or real(e, names)
    link = tools["link_message"].invoke({})
    assert not link.startswith("거부") and json.loads(link)["relation"] == "새 건"
    assert json.loads(tools["classify_message"].invoke({}))["kind"] == "감사·잡담"
    assert calls == ["F7"] and s.events.count("classify:감사·잡담") == 1


def test_draft_may_mention_date_of_customers_existing_order(tmp_path):
    """평가 T07: 기존 주문 얘기를 하며 '내일(12/15) 주문 건'이라고 적은 초안이 '계산 안 한 날짜'로 막혔다.
    이 고객 건에 이미 기록된 날짜는 쓸 수 있다. 다른 날짜는 여전히 막힌다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    handle_f1(owner, state, ev)
    s, tools = session_and_tools(owner, state, ev["F6"])
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    tools["record_decision"].invoke({"action": "승인 요청", "reason": "확정 문자 요청", "clause_ids": ["C2"]})
    assert s.send_problems("내일(12/15) 주문 건은 선금 확인 뒤 확정 안내드릴게요.", ["C2"], check_approval=False) == []
    assert s.send_problems("12/16 주문 건은 선금 확인 뒤 안내드릴게요.", ["C2"], check_approval=False)


def f6_after_f3(owner, state, ev, customer=None):
    """민지 님 F1(꽃다발 4개) → F3 정정(꽃바구니 2개)을 처리해 두고, F6("확정 문자 보내주세요")을 판단 기록까지 마친 세션.
    customer 를 주면 F6 을 그 손님이 보낸 것으로 바꾼다. F6 글에는 수량이 없고, 이번 판단에서 계산 도구도 부르지 않는다."""
    handle_f1(owner, state, ev)
    quote = {**F1_QUOTE, "items": [{"name": "꽃바구니", "qty": 2}]}
    run(owner, state, ev["F3"], READ + [("calc_quote", quote),
        ("record_decision", {"action": "처리", "reason": "품목 정정", "clause_ids": ["C1"]})])
    f6 = ev["F6"] if customer is None else ev["F6"].model_copy(update={"customer": customer})
    s, tools = session_and_tools(owner, state, f6)
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    tools["record_decision"].invoke({"action": "승인 요청", "reason": "확정 문자 요청", "clause_ids": ["C2"]})
    return s


F6_DRAFT = "민지 님, 꽃바구니 2개 주문 건은 사장님 확인 뒤 확정 안내드릴게요."


def test_draft_may_mention_count_of_customers_existing_order(tmp_path):
    """2026-12-18 실제 실행 F6: 같은 손님이 앞 문자(F3)에서 바꾼 '꽃바구니 2개'를 초안에 다시 쓰면
    '코드가 계산하지 않은 값'으로 막혔다. 이 손님의 건 기록에 남은 수량은 다시 쓸 수 있다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    s = f6_after_f3(owner, state, ev)
    assert s.send_problems(F6_DRAFT, ["C2"], check_approval=False) == []
    # 승인 카드의 '코드가 확인한 것'에는 이 수량의 출처가 사람 말로 보인다
    checks = s.action_checks("send_message", {"text": F6_DRAFT, "clause_ids": ["C2"]})
    assert any("2개" in c["detail"] and "이 손님의 이전 건 기록" in c["detail"] for c in checks), checks


def test_count_of_other_customers_case_is_blocked(tmp_path):
    """앞선 건이 다른 손님 것이면 그 수량은 근거가 아니다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    s = f6_after_f3(owner, state, ev, customer="수진 님")
    assert s.send_problems(F6_DRAFT, ["C2"], check_approval=False) == [
        "초안의 2개 은(는) 코드가 계산하거나 계획서에 있는 값이 아니에요"]


def test_count_in_no_case_is_blocked(tmp_path):
    """어느 건에도 없는 수량은 여전히 막힌다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    s = f6_after_f3(owner, state, ev)
    assert s.send_problems(F6_DRAFT.replace("2개", "3개"), ["C2"], check_approval=False) == [
        "초안의 3개 은(는) 코드가 계산하거나 계획서에 있는 값이 아니에요"]


def test_amount_of_customers_existing_order_is_not_widened(tmp_path):
    """수량만 넓혔다. 앞선 건(F3)에서 계산했지만 이번 판단에서 계산하지 않은 금액은 고치기 전과 똑같이 판정된다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    s = f6_after_f3(owner, state, ev)
    assert s.send_problems("합계는 120,000원이에요.", ["C2"], check_approval=False) == [
        "초안의 120,000원 은(는) 코드가 계산하거나 계획서에 있는 값이 아니에요"]


# ---------------- codex 검토 반영 (12/14) ----------------


def test_old_amount_only_in_sentence_about_the_change(tmp_path):
    """정정 전 금액은 '바뀐 것'을 말하는 문장에서만 쓸 수 있다. 지금 받을 돈처럼 쓰면 막는다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    handle_f1(owner, state, ev)
    quote = {**F1_QUOTE, "items": [{"name": "꽃바구니", "qty": 2}]}
    s, _ = run(owner, state, ev["F3"], READ + [("calc_quote", quote),
               ("record_decision", {"action": "처리", "reason": "품목 정정", "clause_ids": ["C1"]})])
    ok = "합계는 180,000원 → 120,000원이에요. 선금은 54,000원에서 없음으로 바뀌었어요."
    assert s.send_problems(ok, ["C2"], check_approval=False) == []
    for wrong in ("합계는 120,000원이에요. 선금 54,000원을 입금해 주세요.",
                  "앞서 안내드린 선금 54,000원을 입금해 주세요.",  # codex 2회차: '앞서'만 붙여도 통과하던 것
                  "기존 주문번호 123. 선금 54,000원을 입금해 주세요.",
                  "합계는 180,000원 → 150,000원이에요."):  # 짝이 계산값과 다르면 안 됨
        assert s.send_problems(wrong, ["C2"], check_approval=False), wrong


def test_other_customers_number_and_ai_notes_are_not_allowed(tmp_path):
    """다른 고객 이력의 번호, AI가 쓴 요약(notes) 속 번호는 초안 번호의 근거가 아니다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    handle_f1(owner, state, ev)  # 민지 님 010-1234-5678
    s, tools = session_and_tools(owner, state, ev["F4a"])  # 수진 님 010-2222-3333
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    tools["record_decision"].invoke({"action": "승인 요청", "reason": "선금 안내", "clause_ids": ["C2"]})
    assert s.send_problems("받는 분 010-2222-3333 확인했어요.", ["C2"], check_approval=False) == []
    assert s.send_problems("받는 분 010-1234-5678 확인했어요.", ["C2"], check_approval=False)
    case = s.history.case("F4a")
    case["facts"]["notes"] = "연락처 010-9999-8888"  # AI가 원문에 없는 번호를 요약에 넣었다고 치자
    s.history.revise_case("F4a", case["facts"], "F4a")
    assert s.send_problems("받는 분 010-9999-8888 확인했어요.", ["C2"], check_approval=False)


def test_number_formats_and_amounts():
    """띄어 쓰거나 괄호를 쳐도 같은 번호로 본다. '원'이 붙은 숫자나 날짜는 번호가 아니다."""
    ids = guardrails.ids_in
    assert ids("계좌 123 456 789012") == {"123456789012"}
    assert "01099998888" in ids("(010) 9999-8888")  # 공백 조각 "9999-8888"도 원문에 있는 그대로라 같이 들어간다
    assert ids("123-4567890-12") == {"123456789012"}
    assert ids("문의 1588-9999") == {"15889999"}
    assert ids("받는 분 010-1234-5678, 리본") == {"01012345678"}
    assert ids("합계는 180000000원입니다") == set()
    assert ids("180,000,000원, 2026-12-15") == set()
    assert guardrails.check_draft_ids("선금은 123 456 789013 으로", {"123456789012"})
    # codex 2회차: 조사 '만', 두 칸 공백, 다른 모양 대시, 날짜·시각 옆 번호, 나란히 쓴 번호 두 개
    assert ids("계좌 123-456-789013만 이용해 주세요") == {"123456789013"}
    assert ids("계좌 123  456  789013") == {"123456789013"}
    assert ids("계좌 123–456–789013") == {"123456789013"}
    assert ids("1588 9998") == {"15889998"}
    assert ids("배송 2026-12-15 15:00") == set()
    assert guardrails.check_draft_ids("123-456-789012 010-1234-5678", {"123456789012", "01012345678"}) == []
    assert ids("꽃다발 18만 원") == set()
    # codex 3회차: 날짜 모양이 낀 계좌, 섞인 구분자, 구분자 없는 대표번호, 같은 번호 다른 표기
    known = {"123456789012", "01012345678"}
    for bad in ("계좌 1234-56-789013으로 입금해 주세요", "계좌 123-456 789013으로", "문의 15889998"):
        assert guardrails.check_draft_ids(bad, known), bad
    for ok in ("계좌 1234-56-789012", "연락처 010 1234-5678", "(010)1234.5678", "배송 2026-12-15 15:00"):
        assert guardrails.check_draft_ids(ok, known) == [], ok


def test_classify_and_link_called_at_the_same_time(tmp_path):
    """AI가 두 도구를 한 번에 부르면 실제로 동시에 돈다. 분류는 한 번만 하고 둘 다 정상 결과를 낸다."""
    import threading
    import time

    owner, state, ev = setup_shop(tmp_path, "flower")
    handle_f1(owner, state, ev)
    s, tools = session_and_tools(owner, state, ev["F3"])
    calls = []
    real = s.classifier

    def slow(e, names):
        calls.append(e.id)
        time.sleep(0.2)  # 분류가 도는 사이에 link 가 들어오게
        return real(e, names)

    s.classifier = slow
    out = {}
    threads = [threading.Thread(target=lambda n=n: out.__setitem__(n, tools[n].invoke({})))
               for n in ("classify_message", "link_message")]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert calls == ["F3"]
    assert json.loads(out["classify_message"])["kind"] == "정정"
    assert json.loads(out["link_message"])["relation"] == "정정"
    assert 2 in s.ledger["count"]  # 분류가 뽑은 수량이 장부에 들어갔다



def test_reason_amounts_must_come_from_code(tmp_path):
    """사장님이 승인 카드에서 보는 이유의 금액도 계산값이어야 한다(codex 2회차). 계산한 금액이면 통과."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    s, tools = session_and_tools(owner, state, ev["F1"])
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    bad = tools["record_decision"].invoke({"action": "승인 요청", "reason": "선금은 50,000원이라 올려요.", "clause_ids": ["C2"]})
    assert bad.startswith("거부") and "50,000원" in bad and s.decision is None
    tools["calc_quote"].invoke(F1_QUOTE)
    ok = tools["record_decision"].invoke(
        {"action": "승인 요청", "reason": "180,000원이라 15만 원을 넘어 선금 54,000원 안내를 올려요.", "clause_ids": ["C2"]})
    assert not ok.startswith("거부") and s.decision["action"] == "승인 요청"



def test_codex_round3_old_quote_first_and_reason_pairs(tmp_path):
    """codex 3회차: 정정 중 옛 품목 견적을 먼저 내도 옛 선금을 청구할 수 없다. 이유 칸도 정정 전 금액은 짝으로만.
    정상 계좌 뒤 조사 '만'은 금액으로 읽지 않는다. '0 원'도 '없음'과 같다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    handle_f1(owner, state, ev)
    s, tools = session_and_tools(owner, state, ev["F3"])
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    tools["calc_quote"].invoke(F1_QUOTE)  # 옛 품목(꽃다발 4개) 견적을 먼저
    tools["calc_quote"].invoke({**F1_QUOTE, "items": [{"name": "꽃바구니", "qty": 2}]})
    bad_reason = tools["record_decision"].invoke(
        {"action": "처리", "reason": "선금 54,000원을 받아야 해요.", "clause_ids": ["C2"]})
    assert bad_reason.startswith("거부")
    tools["record_decision"].invoke(
        {"action": "처리", "reason": "합계 180,000원 → 120,000원이라 선금은 54,000원 → 없음이에요.", "clause_ids": ["C2"]})
    assert s.decision["action"] == "처리"
    assert s.send_problems("선금 54,000원을 입금해 주세요.", ["C2"], check_approval=False)
    assert s.send_problems("선금은 54,000원 → 0 원이에요.", ["C2"], check_approval=False) == []
    assert s.send_problems("계좌 123-456-789012만 이용해 주세요.", ["C2"], check_approval=False) == []


def test_codex_round4_id_tails_amounts_and_link_order(tmp_path, monkeypatch):
    """codex 4회차: 알려진 번호 + 꼬리 숫자, 모르는 번호 + 금액, 번호와 같은 숫자의 금액, 축약 금액 뒤 비율,
    정정 연결 전에 견적부터 계산, 날짜만 바꾼 정정, 원문에 나란히 쓴 번호 두 개."""
    known = {"123456789012"}
    assert guardrails.check_draft_ids("계좌 123-456-789012-99로 입금해 주세요.", known)
    assert guardrails.check_draft_ids("계좌 99-123-456-789012로 입금해 주세요.", known)
    assert guardrails.check_draft_ids("입금 계좌 123-456-789013 120000원 보내 주세요.", set())
    assert guardrails.check_draft_ids("입금 계좌 123-456-789013\n120,000원 보내 주세요.", set())
    assert guardrails.check_draft_ids("계좌 123-456-789012 로 120,000원 보내 주세요.", known) == []
    assert guardrails.check_draft_ids("꽃다발 123-456-789012 3개", known) == []  # 번호 뒤 수량 조각은 번호가 아님
    allowed = guardrails.ledger_from_text("")
    allowed["won"].add(120000)
    stripped = guardrails.strip_known_ids("총액 15889999원 입금해 주세요.", {"15889999"})
    assert guardrails.check_draft_numbers(stripped, allowed)
    assert guardrails.check_reason_amounts("총액 99만\n30%를 선금으로 받아요.", {120000})
    assert guardrails.check_reason_amounts("총액 12만\n30%를 선금으로 받아요.", {120000}) == []
    both = guardrails.ids_in("계좌 123-456-789012 010-1234-5678 로 연락 주세요")
    assert guardrails.check_draft_ids("계좌 123-456-789012로 입금해 주세요.", both) == []
    assert guardrails.check_draft_ids("010-1234-5678로 연락드릴게요.", both) == []

    # 정정 연결보다 견적을 먼저 계산해도(한 번에 부른 경우) 옛 품목 견적은 장부에 안 들어간다
    owner, state, ev = setup_shop(tmp_path, "flower")
    handle_f1(owner, state, ev)
    s, tools = session_and_tools(owner, state, ev["F3"])
    for name in ("read_plan", "read_history", "read_precedents", "classify_message"):
        tools[name].invoke({})
    tools["calc_quote"].invoke(F1_QUOTE)  # link_message 보다 먼저
    assert s.link and s.link["relation"] == "정정"
    assert 54000 not in s.ledger["won"]

    # 날짜만 바꾼 정정: 주문이 그대로라 지금 견적 = 옛 견적, 정상 안내가 막히면 안 된다
    from judge_fixtures import FACTS
    from flow_sentinel.schemas import MessageFacts
    monkeypatch.setitem(FACTS, "F3d", MessageFacts(kind="정정", summary="배달 시간만 4시로", target_at="2026-12-15T16:00"))
    ev_d = ev["F3"].model_copy(update={"id": "F3d", "text": "내일 배달 3시 말고 4시로 바꿔 주세요"})
    s2, tools2 = session_and_tools(owner, state, ev_d)
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools2[name].invoke({})
    tools2["calc_quote"].invoke(F1_QUOTE)
    assert 54000 in s2.ledger["won"] and 180000 in s2.ledger["won"]


def test_draft_dates_and_times_must_come_from_what_ai_read_or_code(tmp_path, monkeypatch):
    """초안의 날짜·시각은 고객 문자·분류된 사실·인용 조항·조회한 가게 자료·판례·계산 도구 값, 그리고
    받은 날 기준 오늘·내일 중에 있어야 한다. 어디에도 없으면 막는다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    s, _ = handle_f1(owner, state, ev)  # 12/14 10시 받음, "내일 오후 3시" (분류: 12/15 15:00)
    assert s.send_problems("15일 오후 3시에 배달해 드릴게요.", ["C1"], check_approval=False) == []
    assert s.send_problems("오늘(12/14) 확인하고 내일(12/15) 3시에 갈게요.", ["C1"], check_approval=False) == []
    bad = s.send_problems("16일 오후 3시에 배달해 드릴게요.", ["C1"], check_approval=False)
    assert bad == ["초안의 16일 은(는) 코드가 계산하거나 계획서에 있는 값이 아니에요"]
    assert s.send_problems("내일 오후 5시에 배달해 드릴게요.", ["C1"], check_approval=False)
    assert s.send_problems("2026-12-17 에 배달해 드릴게요.", ["C1"], check_approval=False)

    # 조회한 가게 자료의 시각(중2 수학 17:00-18:30)은 조회한 뒤에만 쓸 수 있다
    from judge_fixtures import FACTS
    from flow_sentinel.schemas import MessageFacts
    monkeypatch.setitem(FACTS, "A1", MessageFacts(kind="새 요청", summary="중2 수학 상담 문의"))
    owner, state, ev = setup_shop(tmp_path / "a", "academy")
    s, tools = session_and_tools(owner, state, ev["A1"])
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    tools["record_decision"].invoke({"action": "처리", "reason": "상담 안내", "clause_ids": ["C1"]})
    draft = "중2 수학은 월·수 오후 5시부터 6시 반까지예요."
    assert s.send_problems(draft, ["C1"], check_approval=False)
    tools["lookup"].invoke({"name": "timetable"})
    assert s.send_problems(draft, ["C1"], check_approval=False) == []


def test_count_written_in_customer_message_may_appear_in_draft(tmp_path, monkeypatch):
    """손님 문자에 적힌 수량("6잔")은 분류 단계에서 품목으로 안 잡혀도 초안에 쓸 수 있다.
    문자에 없는 수량("7잔")은 막고, 금액은 손님 문자에 있어도 여전히 허용하지 않는다."""
    from judge_fixtures import FACTS
    from flow_sentinel.schemas import MessageFacts

    monkeypatch.setitem(FACTS, "Q6", MessageFacts(kind="새 요청", summary="음료 주문"))  # 품목 칸은 비었다
    owner, state, ev = setup_shop(tmp_path, "flower")
    e = ev["F1"].model_copy(update={"id": "Q6", "text": "라떼 6잔 주문할게요. 한 잔 5천원 맞죠?"})
    s, tools = session_and_tools(owner, state, e)
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    tools["record_decision"].invoke({"action": "처리", "reason": "주문 확인", "clause_ids": ["C1"]})
    assert s.send_problems("라떼 6잔 주문 확인했습니다.", ["C1"], check_approval=False) == []
    assert s.send_problems("라떼 7잔 주문 확인했습니다.", ["C1"], check_approval=False) == [
        "초안의 7개 은(는) 코드가 계산하거나 계획서에 있는 값이 아니에요"]
    assert s.send_problems("한 잔 5천원이에요.", ["C1"], check_approval=False)  # 금액은 손님 문자에 있어도 안 됨


def test_period_days_in_draft_are_checked_like_dates(tmp_path, monkeypatch):
    """"7일 이내 환불", "3일 전까지 취소" 같은 기간의 일수도 대조한다. 읽은 자료(고객 문자·조회한 가게 자료·판례)나
    인용한 조항에 그 일수가 있어야 초안에 쓸 수 있다. 전에는 '일' 뒤에 이내·전·후 등이 붙으면 검사 없이 나갔다."""
    from flow_sentinel.numbers import of_kind
    from judge_fixtures import FACTS
    from flow_sentinel.schemas import MessageFacts

    assert of_kind("7일 이내 환불, 3일 전까지 취소, 15일 전까지 입금", "days") == {7, 3, 15}
    assert of_kind("15일 오후 3시", "days") == set() and of_kind("15일 오후 3시", "date") == {"??-15"}

    monkeypatch.setitem(FACTS, "Q7", MessageFacts(kind="새 요청", summary="환불 기한 문의"))
    owner, state, ev = setup_shop(tmp_path, "flower")
    e = ev["F1"].model_copy(update={"id": "Q7", "text": "받고 나서 3일 안에 말하면 바꿔 주시나요?"})
    s, tools = session_and_tools(owner, state, e)
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    tools["record_decision"].invoke({"action": "처리", "reason": "교환 문의", "clause_ids": ["C1"]})
    bad = s.send_problems("받으신 뒤 7일 이내면 환불해 드려요.", ["C1"], check_approval=False)
    assert bad == ["초안의 7일(기간) 은(는) 코드가 계산하거나 계획서에 있는 값이 아니에요"]
    assert s.send_problems("말씀하신 3일 안이면 확인해 볼게요.", ["C1"], check_approval=False) == []  # 손님 문자에 있음
    # 인용한 조항에 적힌 일수면 쓸 수 있다
    monkeypatch.setattr(type(s), "clause_text", lambda self, ids: "받은 뒤 7일 이내 환불")
    assert s.send_problems("받으신 뒤 7일 이내면 환불해 드려요.", ["C1"], check_approval=False) == []


def test_day_count_that_is_also_a_known_date_passes():
    """"20일 전까지 입금"은 '20일이 되기 전까지'(날짜)로도 읽힌다. 허용된 날짜에 그 달의 20일이 있으면 통과한다.
    날짜로도 기간으로도 근거가 없는 일수("5일 전까지")는 여전히 막는다."""
    allowed = guardrails.ledger_from_text("배달은 12월 20일 오후 3시입니다. 취소는 3일 전까지 가능.")
    check = guardrails.check_draft_numbers
    assert check("12월 20일 전까지 입금 부탁드려요", allowed) == []
    assert check("12/20 전까지 입금 부탁드려요", allowed) == []
    assert check("20일 전까지 입금 부탁드려요", allowed) == []
    assert check("3일 전까지 취소 가능해요", allowed) == []
    assert check("5일 전까지 취소 가능해요", allowed) == ["초안의 5일(기간) 은(는) 코드가 계산하거나 계획서에 있는 값이 아니에요"]
    assert check("이번 달 15일 안으로 연락드릴게요", guardrails.ledger_from_text("상담은 12월 15일이에요.")) == []
    assert check("이번 달 15일 안으로 연락드릴게요", allowed) == [
        "초안의 15일(기간) 은(는) 코드가 계산하거나 계획서에 있는 값이 아니에요"]


def test_amount_written_in_looked_up_shop_text_may_appear_in_draft(tmp_path):
    """조회한 가게 자료 글에 원으로 적힌 금액("와이셔츠 3,000원")은 조항에 없어도 초안에 그대로 쓸 수 있다.
    조회 안 한 자료의 금액, 자료에 없는 금액, 맨 숫자 칸(unit_price 45000), 메모 칸(_note) 속 금액은 막는다."""
    owner, state, ev = setup_shop(tmp_path, "flower")
    (owner.dir / "shop_info.json").write_text(json.dumps({"가게 자료": "와이셔츠 3,000원 / 정장 12,000원"},
                                                         ensure_ascii=False), encoding="utf-8")
    s, tools = session_and_tools(owner, state, ev["F1"])
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    tools["record_decision"].invoke({"action": "처리", "reason": "가격 안내", "clause_ids": ["C1"]})
    draft = "와이셔츠는 3,000원이에요."
    assert s.send_problems(draft, ["C1"], check_approval=False)  # 조회 전엔 막힘
    tools["lookup"].invoke({"name": "shop_info"})
    assert s.send_problems(draft, ["C1"], check_approval=False) == []
    assert s.send_problems("와이셔츠는 4,000원이에요.", ["C1"], check_approval=False)  # 자료에 없는 금액
    tools["lookup"].invoke({"name": "stock"})
    assert s.send_problems("꽃다발은 45,000원이에요.", ["C1"], check_approval=False)  # 맨 숫자 칸
    assert s.send_problems("다발은 4만원대예요.", ["C1"], check_approval=False)  # _note 메모 속 금액
