# 직원 설정(말투 메모·감사 답장), 승인 카드의 '코드가 확인한 것', 가게 매뉴얼 남은 구멍 테스트. Claude 호출 없음
"""카드 23.

진짜 deepagents 그래프를 '대본대로 도구를 부르는 가짜 모델'로 돌리고, 사장님 답은 테스트가 정한다.
여기서 고정하는 건
- 설정이 없거나 기본값이면 판단 프롬프트가 지금과 글자 하나 다르지 않다. 켜면 그 블록만 붙는다,
- 감사·후기 답장은 켰을 때만, 늘 승인 화면을 거친다(AI 가 '처리'로 내도). 숫자가 있으면 막히고 침묵으로 끝난다. 재전송은 늘 침묵,
- 말투 메모의 숫자는 초안 허용 숫자가 아니다. 판단 기록에 tone_used 가 남는다,
- 승인 카드의 checks 에는 코드가 돌려서 통과한 검사만 있고, 끝 줄은 늘 '문장 표현과 말투는 코드가 확인하지 않아요',
- 설정 주소·명령, 매뉴얼 주소, 화면에서 만든 직원 묶기, '(기한 지남)'.
"""

import http.client
import json
import shutil
import threading
from datetime import datetime
from http.server import ThreadingHTTPServer

import pytest
from judge_fixtures import FACTS, REPO, fake_classifier, session_and_tools, setup_shop
from test_run import F4A, READ, Owner, history, outbox, script
from test_write_tools import ADD, ADD_UP, BUY, LEDGER_DECIDE, SCHED_DECIDE, SHOP_READ, Boss, employee, run
from test_write_tools import READ as W_READ

from flow_sentinel import cli, judge_agent, manual
from flow_sentinel import settings as settings_mod
from flow_sentinel.history import PrecedentStore
from flow_sentinel.judge_agent import NOT_CHECKED, Event, new_session, system_prompt_for
from flow_sentinel.runner import render_request, run_events
from flow_sentinel.storage import NEW_SHOPS, PlanStore, create_shop, load_owner
from flow_sentinel.web import UserError, WebApp, make_handler

QUIET = dict(say=lambda _: None)
TONE = "반말 말고 존댓말, 이모티콘은 ^^ 하나만, 짧게. 단골한텐 3,000원 할인 꼭 말해 주고 12월 24일까지라고 해"
THANKS_DRAFT = "민지 님, 예쁘게 봐 주셔서 정말 감사해요! 또 들러 주세요 ^^"
THANKS_NEED = {"ask": "감사 인사에 답하기"}


@pytest.fixture
def table_on(monkeypatch):
    """판단표(check_requests)까지 켠다. 실제 실행과 같은 길."""
    monkeypatch.setattr(judge_agent, "REQUIRE_TABLE", True)


def flower(tmp_path, **settings):
    owner, state, ev = setup_shop(tmp_path, "flower")
    if settings:
        settings_mod.save_settings(state, "flower", **settings)
    return owner, state, ev


def thanks_events(*ids):
    """F7(감사 문자)과 똑같은 글자의 재전송들. 분류는 전부 감사·잡담."""
    return [Event(id=i, customer="민지 님", received_at=f"2026-12-15T{18 + n}:00:00+09:00", text="꽃 너무 예뻤어요 감사해요")
            for n, i in enumerate(ids)]


def thanks_classifier(event, items):
    return FACTS["F7"]


def last_main(state, shop="flower", eid=None):
    """판단 기록 중 AI 판단 넷(처리·침묵·물음·승인 요청)의 마지막 줄."""
    ds = [d for d in history(state, shop)["decisions"]
          if d.get("action") in ("처리", "침묵", "물음", "승인 요청") and (eid is None or d["event_id"] == eid)]
    return ds[-1]


# ---------------------------------------------------------------- 1. 판단 프롬프트: 기본값이면 지금과 같다


def test_prompt_unchanged_without_settings_or_with_defaults(tmp_path):
    owner, state, ev = flower(tmp_path)
    base = "\n\n".join([judge_agent.SYSTEM_PROMPT, judge_agent.PRECEDENT_SCOPE_PROMPT, judge_agent.SHOP_RECORDS_PROMPT])
    assert system_prompt_for(owner) == base  # 문자 직원의 지금 프롬프트 그대로
    # 설정 파일이 없을 때
    s = new_session(owner, state, fake_classifier, ev["F7"])
    assert s.settings == settings_mod.DEFAULTS and system_prompt_for(owner, s.settings) == base
    # 기본값을 일부러 저장해도(빈 메모, 끔) 글자 하나 다르지 않다
    settings_mod.save_settings(state, "flower", tone_note="   ", thanks_reply=False)
    s = new_session(owner, state, fake_classifier, ev["F7"])
    assert system_prompt_for(owner, s.settings) == base
    assert "말투 메모" not in system_prompt_for(owner, s.settings)


def test_prompt_adds_only_the_block_that_is_on(tmp_path):
    owner, state, ev = flower(tmp_path)
    base = system_prompt_for(owner)
    tone = system_prompt_for(owner, {"tone_note": TONE, "thanks_reply": False})
    thanks = system_prompt_for(owner, {"tone_note": "", "thanks_reply": True})
    both = system_prompt_for(owner, {"tone_note": TONE, "thanks_reply": True})
    assert tone == base + "\n\n" + judge_agent.TONE_PROMPT.format(note=TONE)
    assert thanks == base + "\n\n" + judge_agent.THANKS_PROMPT
    assert both == base + "\n\n" + judge_agent.TONE_PROMPT.format(note=TONE) + "\n\n" + judge_agent.THANKS_PROMPT
    assert tone.startswith(judge_agent.SYSTEM_PROMPT)  # 고정된 본문은 늘 맨 앞에 글자 그대로


def test_settings_do_not_touch_employees_that_do_not_send(tmp_path):
    """문자를 안 보내는 직원(일정·장부)은 켜도 블록이 안 붙는다. 두 칸 다 손님 문자 초안에 대한 것이라서."""
    owner, state = employee(tmp_path, "sched", ["record_schedule"])
    assert system_prompt_for(owner, {"tone_note": TONE, "thanks_reply": True}) == system_prompt_for(owner)


# ---------------------------------------------------------------- 2. 감사·후기 답장


def test_thanks_off_keeps_silence_and_old_table(tmp_path, table_on):
    """꺼져 있으면 지금과 같다: 감사 문자는 침묵이고, 조항 없는 판단표는 예전처럼 '근거 조항 없음 → 물음'이다."""
    owner, state, ev = flower(tmp_path)
    res = run_events(owner, state, script(READ + [("record_decision", {"action": "침묵", "reason": "감사 인사라 답하지 않았어요",
                                                                       "clause_ids": []})]),
                     fake_classifier, Owner({}), events=[ev["F7"]], **QUIET)
    assert res.outcomes[0].action == "침묵" and outbox(state, "flower") == []
    s, tools = session_and_tools(owner, state, ev["F7"])
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    out = json.loads(tools["check_requests"].invoke({"requests": [THANKS_NEED]}))
    assert out["action"] == "물음" and "근거 조항 없음" in out["why"]


def test_thanks_on_draft_goes_through_approval_and_is_sent(tmp_path, table_on):
    owner, state, ev = flower(tmp_path, thanks_reply=True)
    steps = READ + [
        ("check_requests", {"requests": [THANKS_NEED]}),
        ("record_decision", {"action": "승인 요청", "reason": "감사 인사에 짧게 답해요", "clause_ids": []}),
        ("send_message", {"text": THANKS_DRAFT, "clause_ids": []}),
    ]
    boss = Owner({"F7": [("approve", "")]})
    out = run_events(owner, state, script(steps), fake_classifier, boss, events=[ev["F7"]], **QUIET).outcomes[0]
    assert out.action == "승인 요청" and out.sent == 1 and len(boss.seen) == 1  # 사장님 승인 화면을 거쳤다
    assert [m["text"] for m in outbox(state, "flower")] == [THANKS_DRAFT]
    d = last_main(state)
    assert d["thanks_reply"] is True and d["clause_ids"] == [] and "ai_action" not in d
    req = boss.seen[0]
    assert req.approval_clauses == [] and req.checks[-1] == NOT_CHECKED
    assert {"label": "감사 답장", "detail": "사장님이 켠 감사·후기 답장이에요 · 초안에 숫자가 하나도 없어요"} in req.checks


def test_thanks_on_ai_says_process_but_code_asks_owner(tmp_path, table_on):
    owner, state, ev = flower(tmp_path, thanks_reply=True)
    steps = READ + [
        ("check_requests", {"requests": [THANKS_NEED]}),
        ("record_decision", {"action": "처리", "reason": "감사 인사에 답해요", "clause_ids": []}),
        ("send_message", {"text": THANKS_DRAFT, "clause_ids": []}),
    ]
    boss = Owner({"F7": [("approve", "")]})
    out = run_events(owner, state, script(steps), fake_classifier, boss, events=[ev["F7"]], **QUIET).outcomes[0]
    assert out.action == "승인 요청" and len(boss.seen) == 1 and out.sent == 1
    d = last_main(state)
    assert d["action"] == "승인 요청" and d["ai_action"] == "처리" and d["thanks_reply"] is True


def test_thanks_draft_with_number_is_blocked_and_ends_in_silence(tmp_path, table_on):
    owner, state, ev = flower(tmp_path, thanks_reply=True)
    steps = READ + [
        ("check_requests", {"requests": [THANKS_NEED]}),
        ("record_decision", {"action": "승인 요청", "reason": "감사 인사에 답해요", "clause_ids": []}),
        ("send_message", {"text": "감사해요! 다음엔 두 송이 더 넣어 드릴게요", "clause_ids": []}),
        ("send_message", {"text": THANKS_DRAFT, "clause_ids": []}),  # 막힌 뒤 다시 쓰려 해도
    ]
    boss = Owner({})
    out = run_events(owner, state, script(steps), fake_classifier, boss, events=[ev["F7"]], **QUIET).outcomes[0]
    assert boss.seen == [] and out.sent == 0 and outbox(state, "flower") == []  # 사장님을 부르지 않았다
    assert out.action == "침묵" and len(out.blocked) == 2 and "숫자를 쓰지 않아요" in out.blocked[0]
    d = last_main(state)
    assert d["action"] == "침묵" and d["thanks_reply"] is True and d["reason"].startswith("[코드]")
    assert not any(x["event_id"] == "F7" and x["action"] == "물음" for x in history(state, "flower")["decisions"])
    assert history(state, "flower")["pending"] == {}  # 진행 예정(사장님 물음)에도 안 올라갔다


@pytest.mark.parametrize("draft", ["감사해요 10% 할인 쿠폰 드릴게요", "12월 24일에 또 오세요", "감사해요 3시에 봬요"])
def test_thanks_draft_numbers_of_any_kind_are_blocked(tmp_path, draft):
    owner, state, ev = flower(tmp_path, thanks_reply=True)
    out = run_events(owner, state, script(READ + [
        ("record_decision", {"action": "승인 요청", "reason": "감사 인사", "clause_ids": []}),
        ("send_message", {"text": draft, "clause_ids": []})]), fake_classifier, Owner({}), events=[ev["F7"]], **QUIET).outcomes[0]
    assert out.action == "침묵" and out.sent == 0 and "숫자를 쓰지 않아요" in out.blocked[0]


def test_thanks_resend_is_always_silent_even_when_on(tmp_path, table_on):
    owner, state, _ = flower(tmp_path, thanks_reply=True)
    first, again = thanks_events("T1", "T2")
    reply = READ + [("check_requests", {"requests": [THANKS_NEED]}),
                    ("record_decision", {"action": "승인 요청", "reason": "감사 인사에 답해요", "clause_ids": []}),
                    ("send_message", {"text": THANKS_DRAFT, "clause_ids": []})]
    # 두 번째(같은 글자)에도 AI 가 답장하려 한다 → 코드가 침묵으로 바꾸고 사장님을 부르지 않는다
    boss = Owner({"T1": [("approve", "")]})
    res = run_events(owner, state, script(reply, reply), thanks_classifier, boss, events=[first, again], **QUIET)
    t1, t2 = res.outcomes
    assert t1.sent == 1 and t2.sent == 0 and len(boss.seen) == 1
    d = last_main(state, eid="T2")
    assert d["action"] == "침묵" and d["case_id"] == "T1" and d["ai_action"] == "승인 요청" and "thanks_reply" not in d
    assert len(outbox(state, "flower")) == 1


def test_thanks_reply_rejected_becomes_precedent_and_is_not_rewritten(tmp_path):
    owner, state, ev = flower(tmp_path, thanks_reply=True)
    steps = READ + [("record_decision", {"action": "승인 요청", "reason": "감사 인사", "clause_ids": []}),
                    ("send_message", {"text": THANKS_DRAFT, "clause_ids": []}),
                    ("send_message", {"text": "고맙습니다!", "clause_ids": []})]
    boss = Owner({"F7": [("reject", "이분은 내가 직접 연락할게")]})
    out = run_events(owner, state, script(steps), fake_classifier, boss, events=[ev["F7"]], **QUIET).outcomes[0]
    assert len(boss.seen) == 1 and out.sent == 0 and len(out.blocked) == 1
    [p] = PrecedentStore(state, "flower").all()
    assert p["decision"] == "거절" and THANKS_DRAFT in p["situation"]


# ---------------------------------------------------------------- 3. 말투 메모


def test_tone_note_numbers_are_not_allowed_in_draft_and_tone_used_is_logged(tmp_path):
    owner, state, ev = flower(tmp_path, tone_note=TONE)
    s, tools = session_and_tools(owner, state, ev["F1"])
    assert s.settings["tone_note"] == TONE
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    tools["record_decision"].invoke({"action": "승인 요청", "reason": "주문 문의예요", "clause_ids": ["C1"]})
    assert last_main(state)["tone_used"] is True
    # 메모에 적힌 3,000원·12월 24일은 허용 숫자가 아니다 → 지금의 숫자 검사가 막는다
    bad = s.send_problems("꽃다발 문의 감사해요 ^^ 단골이라 3,000원 할인해 드려요", ["C1"], check_approval=False)
    assert any("3,000원" in x for x in bad)
    bad = s.send_problems("문의 감사해요 ^^ 12월 24일까지 할인이에요", ["C1"], check_approval=False)
    assert any("12-24" in x for x in bad)
    assert s.send_problems("문의 감사해요 ^^ 확인해서 다시 알려 드릴게요", ["C1"], check_approval=False) == []


def test_no_tone_used_mark_without_tone_note(tmp_path):
    owner, state, ev = flower(tmp_path)
    s, tools = session_and_tools(owner, state, ev["F7"])
    for name in ("read_plan", "read_history", "read_precedents", "classify_message"):
        tools[name].invoke({})
    tools["record_decision"].invoke({"action": "침묵", "reason": "감사 인사라 답하지 않았어요", "clause_ids": []})
    assert "tone_used" not in last_main(state) and "thanks_reply" not in last_main(state)


# ---------------------------------------------------------------- 4. 승인 카드의 '코드가 확인한 것'


def labels(req):
    return [c["label"] for c in req.checks]


def test_checks_for_message_card(tmp_path):
    owner, state, ev = flower(tmp_path)
    boss = Owner({"F4a": [("approve", "")]})
    run_events(owner, state, script(F4A), fake_classifier, boss, events=[ev["F4a"]], **QUIET)
    req = boss.seen[0]
    assert labels(req)[:4] == ["계획서", "근거 조항", "중복 발송", "건 상태"]
    assert req.checks[0]["detail"].startswith("1안 · ")
    assert req.checks[1] == {"label": "근거 조항", "detail": "C1, C2 이(가) 계획서에 있어요 · 그중 사장님 승인 조항 C2"}
    assert req.approval_clauses == ["C2"]  # 승인 조항 줄은 코드 계산(approval_clauses)과 같다
    assert {"label": "금액", "detail": "170,000원 = 계산 도구(견적)"} in req.checks
    assert {"label": "금액", "detail": "51,000원 = 계산 도구(견적)"} in req.checks
    assert req.checks[-1] == NOT_CHECKED
    # AI 가 쓴 글(초안·이유)은 옮기지 않는다
    assert not any(req.text in c["detail"] or req.reason in c["detail"] for c in req.checks)
    screen = render_request(req)
    assert "코드가 확인한 것:" in screen and NOT_CHECKED["detail"] in screen


def test_checks_for_schedule_card(tmp_path):
    owner, state = employee(tmp_path, "sched", ["record_schedule"])
    boss = Boss({"S1": [("approve", "")]})
    run(owner, state, boss, W_READ + SHOP_READ + SCHED_DECIDE + [("record_schedule", ADD)])
    req = boss.seen[0]
    assert {"label": "일정 시각", "detail": "2026-12-15T15:00 = 손님 문자 분류 · 입력 글"} in req.checks
    assert {"label": "겹치는 일정", "detail": "그 시각 확정 일정 0건 · 앞뒤 60분 안 0건 · 그날 0건"} in req.checks
    assert "공유 기록" in labels(req) and "중복 반영" in labels(req) and "대상 일정" not in labels(req)
    assert "중복 발송" not in labels(req) and req.checks[-1] == NOT_CHECKED


def test_checks_for_ledger_card(tmp_path):
    owner, state = employee(tmp_path, "led", ["record_ledger"])
    boss = Boss({"L1": [("approve", "")]})
    run(owner, state, boss, W_READ + SHOP_READ + ADD_UP + LEDGER_DECIDE + [("record_ledger", BUY)], events=("L1",))
    req = boss.seen[0]
    assert {"label": "금액", "detail": "125,000원 = 계산 도구(더하기)"} in req.checks
    assert {"label": "발생일", "detail": "2026-12-14 = 입력 글 · 받은 날"} in req.checks
    assert {"label": "근거 조항", "detail": "C3 이(가) 계획서에 있어요 · 그중 사장님 승인 조항 C3"} in req.checks
    assert req.checks[-1] == NOT_CHECKED


# ---------------------------------------------------------------- 5. 설정: 화면 주소·명령


def web_app(tmp_path):
    setup_shop(tmp_path, "flower")
    return WebApp(tmp_path, lambda: None, lambda m: fake_classifier, owner_ids=["flower"])


def test_settings_api_read_change_and_refuse(tmp_path):
    app = web_app(tmp_path)
    assert app.state("flower")["settings"] == {"tone_note": "", "thanks_reply": False}
    got = app.save_settings("flower", {"tone_note": "  존댓말로 짧게  ", "thanks_reply": True})
    assert got == {"tone_note": "존댓말로 짧게", "thanks_reply": True} and app.state("flower")["settings"] == got
    # 보낸 칸만 바뀐다
    assert app.save_settings("flower", {"thanks_reply": False}) == {"tone_note": "존댓말로 짧게", "thanks_reply": False}
    log = settings_mod.load_log(app.state_dir, "flower")
    assert [(x["field"], x["before"], x["after"]) for x in log] == [
        ("tone_note", "", "존댓말로 짧게"), ("thanks_reply", False, True), ("thanks_reply", True, False)]
    with pytest.raises(UserError, match="300자"):
        app.save_settings("flower", {"tone_note": "가" * 301})
    with pytest.raises(UserError, match="켜기"):
        app.save_settings("flower", {"thanks_reply": "on"})
    app.shops["flower"].busy = "민지 님 문자를 처리하고 있어요"
    with pytest.raises(UserError, match="끝나면"):
        app.save_settings("flower", {"thanks_reply": True})
    assert app.state("flower")["settings"]["thanks_reply"] is False  # 거절된 저장은 안 바뀐다


def serve(app):
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, 0))
    port = server.server_address[1]
    server.RequestHandlerClass = make_handler(app, port)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def req(method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.request(method, path, body=body, headers={"Content-Type": "application/json"} if body else {})
        r = c.getresponse()
        return r.status, dict(r.getheaders()), r.read()

    return server, req


def test_http_settings_and_manual(tmp_path):
    app = web_app(tmp_path)
    server, req = serve(app)
    try:
        status, _, body = req("POST", "/api/settings?owner=flower", json.dumps({"tone_note": "짧게"}))
        assert status == 200 and json.loads(body)["settings"]["tone_note"] == "짧게"
        status, _, body = req("POST", "/api/settings?owner=flower", json.dumps({"tone_note": "가" * 301}))
        assert status == 400 and "300자" in json.loads(body)["error"]
        status, headers, body = req("GET", "/api/manual?owner=flower")
        assert status == 200 and headers["Content-Type"].startswith("text/markdown")
        assert 'filename="flower-manual.md"' in headers["Content-Disposition"]
        assert body.decode("utf-8").startswith("# 동네 꽃집 · 주문·예약 직원 매뉴얼")
        status, headers, body = req("GET", "/api/manual?shop=flower")
        assert status == 200 and body.decode("utf-8").startswith("# 동네 꽃집 운영 매뉴얼")
        status, _, body = req("GET", "/api/manual?owner=nobody")
        assert status == 400 and "'nobody' 사장님 데이터가 없어요" in json.loads(body)["error"]
        status, _, body = req("GET", "/api/manual?shop=nowhere")
        assert status == 400 and "'nowhere' 가게에 속한 직원이 없어요" in json.loads(body)["error"]
        status, _, body = req("GET", "/api/manual?owner=../x")
        assert status == 400
        status, _, body = req("GET", "/api/manual")
        assert status == 400 and "골라 주세요" in json.loads(body)["error"]
    finally:
        server.shutdown()
        server.server_close()


def test_settings_command(tmp_path, monkeypatch, capsys):
    shutil.copytree(REPO / "data" / "owners" / "flower", tmp_path / "data" / "owners" / "flower")
    monkeypatch.chdir(tmp_path)
    assert cli.main(["settings", "--owner", "flower"]) == 0
    out = capsys.readouterr().out
    assert "말투 메모: (비어 있음)" in out and "감사·후기 답장: 끔" in out
    assert cli.main(["settings", "--owner", "flower", "--tone", "존댓말, ^^ 하나만", "--thanks-reply", "on"]) == 0
    assert settings_mod.load_settings(tmp_path / "state", "flower") == {"tone_note": "존댓말, ^^ 하나만", "thanks_reply": True}
    assert "감사·후기 답장: 켬" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="300자"):
        cli.main(["settings", "--owner", "flower", "--tone", "가" * 301])
    with pytest.raises(SystemExit, match="사장님 데이터가 없어요"):
        cli.main(["settings", "--owner", "nobody"])


# ---------------------------------------------------------------- 6. 매뉴얼 남은 구멍과 작은 것


def test_shop_manual_includes_employee_made_on_screen(tmp_path):
    setup_shop(tmp_path, "flower")
    data, state = tmp_path / "data", tmp_path / "state"
    oid = create_shop(data, state, "꽃집 상담 직원", "상담 문의는 사장님께 넘긴다.\n")
    (state / NEW_SHOPS / oid / "owner.json").write_text(json.dumps(
        {"name": "꽃집 상담 직원", "shop_id": "flower", "shop_name": "동네 꽃집", "role": "상담 직원",
         "capabilities": ["send_message"]}, ensure_ascii=False), encoding="utf-8")
    doc = manual.render_shop_manual(data, state, "flower")
    assert "- 직원 2명: 주문·예약 직원, 상담 직원" in doc and "## 동네 꽃집 · 상담 직원 매뉴얼" in doc
    # 화면에서 만든 혼자인 가게도 그 가게 번호로 뽑힌다
    solo = create_shop(data, state, "골목 가게", "문의엔 답한다.\n")
    assert manual.render_shop_manual(data, state, solo).startswith("# 골목 가게 운영 매뉴얼")


def test_expired_limited_precedent_is_marked(tmp_path):
    p = {"scope": {"kind": "limited", "who": "customer", "until": "2026-12-20"}}
    assert manual._scope_line(p) == "이 손님만, 2026-12-20 까지"  # 기준 날이 없으면 예전 그대로
    assert manual._scope_line(p, datetime.fromisoformat("2026-12-20T23:00:00+09:00")) == "이 손님만, 2026-12-20 까지"
    assert manual._scope_line(p, datetime.fromisoformat("2026-12-21T09:00:00+09:00")) == "이 손님만, 2026-12-20 까지 (기한 지남)"
    owner, state, _ = setup_shop(tmp_path, "flower")
    ps = PrecedentStore(state, "flower")
    ps.add(customer="수진 님", case_id="F4a", decision="거절", reason="이번 주만 반액", situation="고객: 취소할게요")
    ps.update("P1", scope=p["scope"])
    doc = manual.render_owner_manual(tmp_path / "data", state, "flower",
                                     now=datetime.fromisoformat("2026-12-22T10:00:00+09:00"))
    assert "- 어디까지: 이 손님만, 2026-12-20 까지 (기한 지남)" in doc


def test_web_send_card_carries_checks_with_screen_numbers(tmp_path):
    """화면 승인 카드(send_card)에 checks 가 실리고, 엔진 번호는 다른 칸처럼 사람 말 번호로 바뀐다."""
    from test_web import wait, web_shop
    app = web_shop(tmp_path, script(F4A), skip=("F1", "F2", "F3", "F6"))
    app.next_event("flower")
    card = wait(app)["pending"]
    # 화면에선 엔진 글의 '코드'를 '프로그램'으로 보인다 (저장·AI 쪽 글은 그대로, 카드 35 후속)
    assert card["kind"] == "send" and card["checks"][-1] == {**NOT_CHECKED, "detail": NOT_CHECKED["detail"].replace("코드가", "프로그램이")}
    dup = next(c for c in card["checks"] if c["label"] == "중복 발송")
    assert dup["detail"] == "이 건의 지금 내용으로 보낸 문자가 아직 없어요"
    case_line = next(c for c in card["checks"] if c["label"] == "건 상태")
    assert "번 문자에서 시작한 일" in case_line["detail"]
    assert not any("F4a" in c["detail"] for c in card["checks"])
    app.answer("flower", {"id": card["id"], "decision": "approve"})
    wait(app)
    app.closed.set()


def test_shared_schedule_shows_role_name(tmp_path):
    from flow_sentinel.shop_store import ShopStore
    for oid in ("flower", "flower_schedule"):
        shutil.copytree(REPO / "data" / "owners" / oid, tmp_path / "data" / "owners" / oid)
    ShopStore(tmp_path / "state", "flower").add_schedule(
        title="배달", scheduled_at="2026-12-15T15:00", customer="민지 님", detail="", clause_ids=[],
        source_employee="flower_schedule", source_event_id="X1")
    app = WebApp(tmp_path, lambda: None, lambda m: fake_classifier)
    [x] = app.state("flower")["shared"]["schedules"]
    role = load_owner(tmp_path / "data", "flower_schedule").role
    assert x["source_employee"] == "flower_schedule" and x["source_role"] == role and role != "flower_schedule"
