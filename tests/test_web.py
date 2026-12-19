"""4.5단계 웹 화면: 버튼 답이 엔진(runner·plan_agent·promote)으로 그대로 들어가는가. Claude 호출 없음.

진짜 deepagents 그래프를 가짜 모델로 돌리고, 사장님 대신 테스트가 화면 카드(pending)에 버튼 답을 넣는다.
여기서 고정하는 건
- 화면은 엔진의 '사장님 역할' 자리만 바꿨다: 거절 → 판례 → 규칙으로? → 바뀐 조항만 → 새 계획서 → 다음 메시지가 새 조항을 쓴다,
- 거절·취소는 이유 없이는 안 받는다(사유 칸은 이유를 적는 곳),
- 같은 카드를 두 번 누르거나 다른 사이트가 몰래 누르지 못한다.
"""

import http.client
import json
import threading
import time
from http.server import ThreadingHTTPServer

import pytest
from conftest import CASES, PLAN_V1, PLAN_V2, call, scripted
from judge_fixtures import fake_classifier, setup_shop
from langchain_core.messages import AIMessage
from test_promote import PROMOTE_OK, RULE
from test_run import F4, F4_DRAFT, F4A, F5, F5A

from flow_sentinel.history import HistoryStore
from flow_sentinel.storage import PlanStore
from flow_sentinel.web import UserError, WebApp, korean_line, make_handler


def script(*chunks):
    msgs, i = [], 0
    for chunk in chunks:
        for name, args in chunk:
            msgs.append(call(name, args, i))
            i += 1
        msgs.append(AIMessage(content="끝"))
    return scripted(*msgs)


def wait(app, shop="flower", timeout=10):
    """작업이 사장님 카드를 띄우거나 끝날 때까지 기다린다. 카드가 있으면 그 카드를 돌려준다."""
    end = time.time() + timeout
    while time.time() < end:
        s = app.state(shop)
        if s["pending"] or not s["busy"]:
            return s
        time.sleep(0.02)
    raise AssertionError("화면 작업이 끝나지 않았어요")


def web_shop(tmp_path, model, skip=("F1", "F2", "F3", "F6", "F7")):
    """꽃집 예제를 복사하고 계획서 1안을 승인해 둔 뒤, 이 테스트와 상관없는 메시지는 이미 받은 것으로 둔다."""
    _, state, _ = setup_shop(tmp_path, "flower")
    h = HistoryStore(state, "flower")
    for eid in skip:
        h.mark_processed(eid)
    return WebApp(tmp_path, lambda: model, lambda m: fake_classifier, owner_ids=["flower"])


def test_video_scene_reject_promote_then_next_message_uses_new_rule(tmp_path):
    f5_new_rule = F5[:-1] + [("record_decision", {"action": "처리", "reason": "단골 당일 취소라 C6대로 반액",
                                                   "clause_ids": ["C6"]})]
    app = web_shop(tmp_path, script(F4A, F4, PROMOTE_OK, F5A, f5_new_rule))

    # F4a: 승인 카드 → 승인 → 보낸 문자가 흐름에 남는다
    assert app.next_event("flower") == "F4a"
    s = wait(app)
    assert s["pending"]["kind"] == "send" and s["pending"]["event"]["id"] == "F4a"
    app.answer("flower", {"id": s["pending"]["id"], "decision": "approve"})
    s = wait(app)
    f4a = s["events"][-1]
    assert f4a["id"] == "F4a" and f4a["sent"] and f4a["outcome"]["owner"] == ["승인"]
    # 화면엔 영어 도구 이름 대신 한글로 보인다 (기록 파일엔 원래 이름 그대로)
    trace = "\n".join(f4a["lines"])
    assert "AI가 한 일: 계획서 확인 → 지난 기록 확인 → 사장님 결정 확인" in trace and "read_plan" not in trace
    assert "AI 도구: read_plan" in (tmp_path / "state" / "flower" / "web_log.json").read_text(encoding="utf-8")

    # F4: 거절 카드엔 근거 조항과 초안이 코드가 채운 그대로 뜬다
    app.next_event("flower")
    s = wait(app)
    card = s["pending"]
    assert card["draft"] == F4_DRAFT and card["clause_lines"][0].startswith("C4.") and "C4" in card["approval_clauses"]
    with pytest.raises(UserError):  # 이유 없는 거절은 안 받는다
        app.answer("flower", {"id": card["id"], "decision": "reject", "reason": "  "})
    app.answer("flower", {"id": card["id"], "decision": "reject", "reason": "단골은 당일 취소해도 반액 환불해줘"})
    with pytest.raises(UserError):  # 같은 카드를 두 번 누르지 못한다
        app.answer("flower", {"id": card["id"], "decision": "approve"})

    # 바로 이어서 "규칙으로 넣을까요?" → 네
    s = wait(app)
    assert s["pending"]["kind"] == "promote" and s["pending"]["precedent_id"] == "P1"
    assert s["precedents"][0]["reason"] == "단골은 당일 취소해도 반액 환불해줘"
    app.answer("flower", {"id": s["pending"]["id"], "yes": True})

    # 바뀐 조항만 보여주는 카드 → 새 계획서로
    s = wait(app)
    v = s["pending"]
    assert v["kind"] == "promotion" and [c["id"] for c in v["added"]] == ["C6"] and v["changed"] == []
    app.answer("flower", {"id": v["id"], "decision": "approve"})
    s = wait(app)
    assert s["plan"]["version"] == 2 and s["plan"]["promoted_from"] == "P1"
    assert s["plan"]["clauses"][-1] == RULE
    f4 = s["events"][-1]
    assert f4["sent"] == [] and f4["outcome"]["promotions"] == ["1번 결정 → 2번째 계획서"]  # 화면에선 판례 번호를 사람 말로
    assert f4["outcome"]["owner"] == ["거절: 단골은 당일 취소해도 반액 환불해줘"]

    # 다음 메시지는 새 계획서(C6)로 판단한다
    app.next_event("flower")
    wait(app)
    app.next_event("flower")
    s = wait(app)
    assert s["events"][-1]["id"] == "F5" and s["events"][-1]["decision"]["clause_ids"] == ["C6"]
    assert s["error"] is None

    # 서버를 껐다 켜도 흐름이 남는다 (state/flower/web_log.json)
    again = WebApp(tmp_path, lambda: None, lambda m: fake_classifier, owner_ids=["flower"]).state("flower")
    assert [e["id"] for e in again["events"]][-4:] == ["F4a", "F4", "F5a", "F5"]
    assert again["events"][-3]["outcome"]["promotions"] == ["1번 결정 → 2번째 계획서"]  # 화면에선 판례 번호를 사람 말로


def test_cancel_closes_case(tmp_path):
    app = web_shop(tmp_path, script(F4A, F4))
    app.next_event("flower")
    app.answer("flower", {"id": wait(app)["pending"]["id"], "decision": "approve"})
    wait(app)
    app.next_event("flower")
    card = wait(app)["pending"]
    app.answer("flower", {"id": card["id"], "decision": "cancel", "reason": "손님이랑 통화로 정리함"})
    s = wait(app)
    app.answer("flower", {"id": s["pending"]["id"], "yes": False})
    s = wait(app)
    assert s["precedents"][0]["decision"] == "취소" and s["precedents"][0]["promotion"]["answer"] == "아니요"
    hist = json.loads((tmp_path / "state" / "flower" / "history.json").read_text(encoding="utf-8"))
    assert hist["cases"][card["case_id"]]["status"] == "취소"


def test_plan_made_on_screen(tmp_path, data_dir):
    model = scripted(
        call("read_procedure", {}, 1),
        call("ask_owner_cases", {"draft": PLAN_V1, "cases": CASES}, 2),
        call("submit_plan", {"plan": PLAN_V1}, 3),
        call("submit_plan", {"plan": PLAN_V2}, 4),
        AIMessage(content="끝"),
    )
    app = WebApp(tmp_path, lambda: model, lambda m: fake_classifier, owner_ids=["flower"])
    with pytest.raises(UserError):  # 계획서 없이 메시지 먼저 받지 못한다
        app.next_event("flower")
    app.make_plan("flower")
    s = wait(app)
    card = s["pending"]
    assert card["kind"] == "cases" and len(card["cases"]) == 3
    with pytest.raises(UserError):  # 사례 3개에 다 답해야 한다
        app.answer("flower", {"id": card["id"], "answers": ["배달비 포함", ""]})
    app.answer("flower", {"id": card["id"], "answers": ["배달비 포함", "받는 날 기준", "물어봐"]})
    s = wait(app)
    assert s["pending"]["kind"] == "plan_review"
    app.answer("flower", {"id": s["pending"]["id"], "decision": "reject", "reason": "선금은 내가 볼게"})
    s = wait(app)
    app.answer("flower", {"id": s["pending"]["id"], "decision": "approve"})
    s = wait(app)
    assert s["plan"]["version"] == 2 and [v["status"] for v in s["plan_versions"]] == ["rejected", "approved"]
    v2 = PlanStore(tmp_path / "state", "flower").latest_approved()
    assert [qa["answer"] for qa in v2["case_answers"]] == ["배달비 포함", "받는 날 기준", "물어봐"]


def test_only_one_job_at_a_time_and_missing_key_leaves_nothing_busy(tmp_path):
    def no_key():
        raise SystemExit("ANTHROPIC_API_KEY 가 없어요.")

    setup_shop(tmp_path, "flower")
    app = WebApp(tmp_path, no_key, lambda m: fake_classifier, owner_ids=["flower"])
    with pytest.raises(SystemExit):
        app.next_event("flower")
    assert app.state("flower")["busy"] is None  # 키가 없어도 화면이 '처리 중'으로 굳지 않는다

    app = web_shop(tmp_path / "b", script(F4A))
    app.next_event("flower")
    wait(app)
    with pytest.raises(UserError):
        app.next_event("flower")


def test_http_only_local_and_json(tmp_path):
    app = web_shop(tmp_path, script())
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, 0))
    port = server.server_address[1]
    server.RequestHandlerClass = make_handler(app, port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        def req(method, path, body=None, headers=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request(method, path, body=body, headers=headers or {})
            r = c.getresponse()
            return r.status, r.read()

        status, body = req("GET", "/")
        assert status == 200 and "승인 · 보내요".encode() in body
        status, body = req("GET", "/api/state?owner=flower")
        assert status == 200 and json.loads(body)["owner"]["id"] == "flower"
        # 다른 이름(DNS rebinding)으로 들어오면 막는다
        assert req("GET", "/api/state", headers={"Host": "evil.example:80"})[0] == 403
        # 폼 형식(다른 사이트가 몰래 보낼 수 있는 형식)은 안 받는다
        assert req("POST", "/api/next", body="x=1", headers={"Content-Type": "application/x-www-form-urlencoded"})[0] == 415
        status, body = req("POST", "/api/answer", body="{}", headers={"Content-Type": "application/json"})
        assert status == 400 and "이미 답했거나" in json.loads(body)["error"]
    finally:
        server.shutdown()
        server.server_close()


def test_state_never_shows_finished_job_with_old_files(tmp_path, monkeypatch):
    """작업 상태를 파일보다 먼저 읽는다. 파일 읽기가 느린 PC(자기 PC 실제 실행)에서 '작업 끝인데 계획서는 옛 버전'이
    한 번 보이던 문제를, 파일 읽기를 일부러 늦춰서 재현한다."""
    from flow_sentinel import web

    real_save = web.PlanStore.save

    class SlowHistory(web.HistoryStore):  # 화면 쪽 읽기만 느리게 (엔진은 자기 HistoryStore 를 그대로 쓴다)
        def load(self):
            r = super().load()
            time.sleep(0.3)  # 화면이 계획서를 읽은 뒤, 그사이 작업이 끝날 틈을 넓힌다
            return r

    def slow_save(self, *a, **kw):
        time.sleep(0.1)  # 새 계획서 저장이 화면의 계획서 읽기보다 살짝 늦게 끝나게
        return real_save(self, *a, **kw)

    monkeypatch.setattr(web, "HistoryStore", SlowHistory)
    monkeypatch.setattr(web.PlanStore, "save", slow_save)
    app = web_shop(tmp_path, script(F4A, F4, PROMOTE_OK))
    app.next_event("flower")
    app.answer("flower", {"id": wait(app)["pending"]["id"], "decision": "approve"})
    wait(app)
    app.next_event("flower")
    app.answer("flower", {"id": wait(app)["pending"]["id"], "decision": "reject", "reason": "단골은 반액"})
    app.answer("flower", {"id": wait(app)["pending"]["id"], "yes": True})
    app.answer("flower", {"id": wait(app)["pending"]["id"], "decision": "approve"})
    s = wait(app)
    assert s["busy"] is None and s["plan"]["version"] == 2


def test_question_card_answer_becomes_rule(tmp_path):
    from test_question import CONT, F4_ASK

    app = web_shop(tmp_path, script(F4A, F4_ASK, CONT, PROMOTE_OK))
    app.next_event("flower")
    app.answer("flower", {"id": wait(app)["pending"]["id"], "decision": "approve"})
    wait(app)
    app.next_event("flower")
    card = wait(app)["pending"]
    assert card["kind"] == "question" and card["question"].startswith("출발 전") and card["clause_lines"][0].startswith("C4.")
    with pytest.raises(UserError):  # 빈 답은 안 받는다 (나중에 볼게요는 skip)
        app.answer("flower", {"id": card["id"], "answer": " "})
    app.answer("flower", {"id": card["id"], "answer": "수진 님 같은 단골은 반액 환불해 줘"})
    s = wait(app)
    assert s["pending"]["kind"] == "promote" and s["precedents"][0]["decision"] == "답"
    app.answer("flower", {"id": s["pending"]["id"], "yes": True})
    card = wait(app)["pending"]  # 답 뒤에 이어 쓴 환불 안내 승인 카드
    assert card["kind"] == "send" and card["event"]["id"] == "F4"
    app.answer("flower", {"id": card["id"], "decision": "approve"})
    app.answer("flower", {"id": wait(app)["pending"]["id"], "decision": "approve"})
    s = wait(app)
    assert s["plan"]["version"] == 2
    assert s["events"][-1]["outcome"]["owner"] == ["답: 수진 님 같은 단골은 반액 환불해 줘", "승인"]


def test_question_card_later(tmp_path):
    from test_question import F4_ASK

    app = web_shop(tmp_path, script(F4A, F4_ASK))
    app.next_event("flower")
    app.answer("flower", {"id": wait(app)["pending"]["id"], "decision": "approve"})
    wait(app)
    app.next_event("flower")
    app.answer("flower", {"id": wait(app)["pending"]["id"], "skip": True})
    s = wait(app)
    assert s["precedents"] == [] and s["events"][-1]["outcome"]["owner"] == ["나중에 볼게요"]


def test_tool_names_in_korean_on_screen():
    assert korean_line("  AI 도구: read_plan → lookup:stock → classify:새 요청 → time_gap:short → calc_share → decision:물음") == (
        "  AI가 한 일: 계획서 확인 → 재고 확인 → 문자 종류: 새 요청 → 시간 간격 부족 → 비율 계산 → AI 판단: AI 질문")
    assert korean_line("  AI 도구: send:refused") == "  AI가 한 일: 보내기 막힘(프로그램 확인)"
    # 코드 안내 문장 속 도구 이름도 한글로, 조사도 받침에 맞게
    assert korean_line("이번 실행에서 read_history 로 이력을 읽지 않았어요") == "이번 실행에서 '지난 기록 확인'으로 이력을 읽지 않았어요"
    assert korean_line("send_message 로 보내요") == "'보내기 요청'으로 보내요"
    assert korean_line("손님이 read_planner 라고 씀") == "손님이 read_planner 라고 씀"  # 단어 일부는 안 바꾼다
