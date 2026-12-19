# 화면에서 직접 넣기(새 가게·손님 문자·문장 고치기)가 엔진으로 그대로 들어가는지 가짜 모델로 확인하는 테스트
"""화면에서 직접 넣기 (2026-12-15 결정). Claude 호출 없음.

여기서 고정하는 건
- 새 가게를 만들면 계획서 흐름(초안 → 사례 질문 → 승인)이 돌고, 승인 뒤 직접 넣은 문자가 승인 카드까지 간다,
- 가게 자료 칸의 글은 AI가 lookup 으로 읽고, 막힌 이름(hidden_gaps 등)은 여전히 못 연다,
- 문장을 고치면 계획서가 낡고 문자 처리가 막힌다. data/owners 원문은 바이트 그대로다,
- 직접 넣은 문자는 서버를 껐다 켜도 화면에 남는다,
- 빈칸·너무 긴 글·계획서 없는 문자는 한 줄 안내로 거절한다,
- 화면의 번호는 사람 말('1번 문자', '1번 판례')로 보인다.
"""

import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest
from conftest import CASES
from judge_fixtures import REPO, fake_classifier, session_and_tools, setup_shop
from test_web import script, wait

from flow_sentinel.judge_agent import Event
from flow_sentinel.schemas import MessageFacts
from flow_sentinel.storage import create_shop, load_owner, reset_owner
from flow_sentinel.web import LIMITS, UserError, WebApp, make_handler, number_labels, relabel

PROCEDURE = "와이셔츠는 이틀 뒤에 찾아가요. 돈 얘기는 꼭 내가 보고 보내요."
STORE = "와이셔츠 3,000원 / 정장 한 벌 12,000원 / 영업시간 오전 9시~오후 8시"
# 가게 자료 글에 원으로 적힌 가격은 AI가 lookup 으로 조회한 뒤 초안에 그대로 쓸 수 있다 (조항에 적힌 금액도 쓸 수 있다)
PLAN_SHOP = {"summary": "세탁 문의에 답한다.", "open_questions": [], "clauses": [
    {"id": "C1", "when": "가격 문의", "then": "와이셔츠 3,000원으로 안내", "owner_approval": True, "source": "문장"}]}
PLAN_STEPS = [("read_procedure", {}), ("ask_owner_cases", {"draft": PLAN_SHOP, "cases": CASES}), ("submit_plan", {"plan": PLAN_SHOP})]
DRAFT = "와이셔츠는 3,000원이에요. 맡겨 주시면 돼요."
M1_STEPS = [("read_plan", {}), ("read_history", {}), ("read_precedents", {}), ("classify_message", {}),
            ("link_message", {}), ("lookup", {"name": "shop_info"}),
            ("record_decision", {"action": "승인 요청", "reason": "가격 안내라 보내기 전에 여쭤봐요", "clause_ids": ["C1"]}),
            ("send_message", {"text": DRAFT, "clause_ids": ["C1"]})]


def classifier(event, item_names):
    return MessageFacts(kind="새 요청", summary="와이셔츠 가격 문의")


def data_bytes(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in (root / "data").rglob("*") if p.is_file()}


def approve_plan(app, oid):
    s = wait(app, oid)
    assert s["pending"]["kind"] == "cases"
    app.answer(oid, {"id": s["pending"]["id"], "answers": ["네", "이틀", "물어봐"]})
    s = wait(app, oid)
    assert s["pending"]["kind"] == "plan_review"
    app.answer(oid, {"id": s["pending"]["id"], "decision": "approve"})
    return wait(app, oid)


def test_new_shop_plan_then_direct_message_reaches_send_card(tmp_path, data_dir):
    before = data_bytes(tmp_path)
    app = WebApp(tmp_path, lambda: script(PLAN_STEPS, M1_STEPS), lambda m: classifier)

    oid = app.create_shop({"name": "골목 세탁소", "procedure": PROCEDURE, "store": STORE})
    assert oid == "new1"  # 가게 번호는 코드가 만든다 (가게 이름을 폴더 이름에 쓰지 않음)
    s = approve_plan(app, oid)
    assert s["plan"]["version"] == 1 and s["plan"]["stale"] is False
    assert {"id": "new1", "name": "골목 세탁소"} in s["shops"]
    assert s["procedure"] == PROCEDURE and s["has_prepared"] is False and s["waiting"] == []
    with pytest.raises(UserError):  # 새 가게엔 준비된 문자가 없다
        app.next_event(oid)

    # 손님 문자 직접 넣기 → 엔진이 처리 → 승인 카드
    assert app.receive_message(oid, {"customer": "김민수 님", "text": "와이셔츠 맡기면 얼마예요?"}) == "M1"
    s = wait(app, oid)
    card = s["pending"]
    assert card["kind"] == "send" and card["event"]["id"] == "M1" and card["draft"] == DRAFT
    assert card["event"]["text"] == "와이셔츠 맡기면 얼마예요?"
    app.answer(oid, {"id": card["id"], "decision": "approve"})
    s = wait(app, oid)
    m1 = s["events"][-1]
    assert (m1["id"], m1["label"], m1["direct"], m1["customer"]) == ("M1", "1번 문자", True, "김민수 님")
    assert m1["sent"] == [DRAFT] and m1["decision"]["action"] == "승인 요청" and s["error"] is None
    assert "가게 자료 확인" in "\n".join(m1["lines"])  # AI가 lookup("shop_info") 로 가게 자료를 읽었다
    assert m1["received_at"].endswith("+09:00")  # 누른 순간, 한국 시각

    # 서버를 껐다 켜도 새 가게와 직접 넣은 문자가 화면에 남는다
    again = WebApp(tmp_path, lambda: None, lambda m: classifier).state(oid)
    assert [(e["id"], e["label"], e["direct"]) for e in again["events"]] == [("M1", "1번 문자", True)]
    assert again["events"][0]["sent"] == [DRAFT] and again["owner"]["name"] == "골목 세탁소"

    # 전부 state/ 아래에만 저장했다
    assert data_bytes(tmp_path) == before
    assert (tmp_path / "state" / "new_shops" / "new1" / "procedure.md").exists()
    assert (tmp_path / "state" / "new1" / "web_events.json").exists()


def test_shop_info_is_readable_but_blocked_names_stay_blocked(tmp_path):
    state = tmp_path / "state"
    (tmp_path / "data" / "owners").mkdir(parents=True)
    oid = create_shop(tmp_path / "data", state, "골목 세탁소", PROCEDURE, STORE)
    owner = load_owner(tmp_path / "data", oid, state)
    # 엔진이 막는 이름과 같은 파일이 가게 폴더에 있어도 lookup 으로는 못 연다
    (owner.dir / "hidden_gaps.json").write_text('{"gaps": ["숨은 빈칸"]}', encoding="utf-8")
    _, tools = session_and_tools(owner, state, Event(id="M1", customer="김민수 님", received_at="2026-12-15T10:00:00+09:00",
                                                     text="얼마예요?"))
    assert json.loads(tools["lookup"].invoke({"name": "shop_info"})) == {"가게 자료": STORE}  # 표로 바꾸지 않고 글 그대로
    for blocked in ("hidden_gaps", "owner", "answers.plan", "../new_shops/new1/hidden_gaps"):
        out = tools["lookup"].invoke({"name": blocked})
        assert out.startswith(f"'{blocked}' 없음") and "숨은 빈칸" not in out
    # 계획서 AI는 같은 글을 사장님 문장과 함께 읽는다
    assert owner.snapshot()[:2] == (PROCEDURE, STORE)


def test_edit_procedure_makes_plan_stale_and_blocks_messages(tmp_path):
    owner, state, _ = setup_shop(tmp_path, "flower")
    original = (tmp_path / "data" / "owners" / "flower" / "procedure.md").read_bytes()
    repo_original = (REPO / "data" / "owners" / "flower" / "procedure.md").read_bytes()
    app = WebApp(tmp_path, lambda: script(), lambda m: fake_classifier, owner_ids=["flower"])
    assert app.state("flower")["plan"]["stale"] is False

    with pytest.raises(UserError, match="사장님 문장을 적어"):
        app.edit_procedure("flower", {"procedure": "   "})
    edited = original.decode("utf-8") + "\n단골은 당일 취소도 반액 환불해 줘."
    app.edit_procedure("flower", {"procedure": edited})
    s = app.state("flower")
    assert s["plan"]["stale"] is True and s["procedure"].endswith("단골은 당일 취소도 반액 환불해 줘.")
    with pytest.raises(UserError, match="낡았어요"):
        app.next_event("flower")
    with pytest.raises(UserError, match="낡았어요"):
        app.receive_message("flower", {"customer": "수진 님", "text": "내일 꽃다발 돼요?"})
    assert app.state("flower")["events"] == [] and not (state / "flower" / "web_events.json").exists()

    # 원문은 바이트 그대로, 고친 문장은 state/ 에. 계획서 AI·지문은 고친 문장을 읽는다
    assert (tmp_path / "data" / "owners" / "flower" / "procedure.md").read_bytes() == original
    assert (REPO / "data" / "owners" / "flower" / "procedure.md").read_bytes() == repo_original
    assert (state / "flower" / "procedure.md").read_text(encoding="utf-8") == edited.replace("\r\n", "\n").strip()
    fresh = load_owner(tmp_path / "data", "flower", state)
    assert fresh.snapshot()[0].endswith("반액 환불해 줘.") and fresh.current_hash() != owner.current_hash()

    # 초기화하면 원문으로 돌아간다
    reset_owner(state, "flower")
    assert load_owner(tmp_path / "data", "flower", state).current_hash() == owner.current_hash()


def test_inputs_rejected_with_one_line(tmp_path, data_dir):
    app = WebApp(tmp_path, lambda: script(), lambda m: classifier)
    cases = [
        ({"name": "  ", "procedure": PROCEDURE}, "가게 이름을 적어 주세요."),
        ({"name": "세탁소", "procedure": ""}, "사장님 문장을 적어 주세요."),
        ({"name": "세탁소" * 20, "procedure": PROCEDURE}, f"가게 이름은 {LIMITS['name']}자까지"),
        ({"name": "세탁소", "procedure": "가" * (LIMITS["procedure"] + 1)}, f"사장님 문장은 {LIMITS['procedure']:,}자까지"),
        ({"name": "세탁소", "procedure": PROCEDURE, "store": "가" * (LIMITS["store"] + 1)}, "가게 자료는"),
    ]
    for body, msg in cases:
        with pytest.raises(UserError) as e:
            app.create_shop(body)
        assert msg in str(e.value) and "\n" not in str(e.value)
    assert not (tmp_path / "state" / "new_shops").exists()  # 거절된 가게는 만들지 않는다

    # 계획서 없는 가게에 문자, 빈 문자, 너무 긴 문자
    with pytest.raises(UserError, match="승인된 계획서가 없어요"):
        app.receive_message("flower", {"customer": "수진 님", "text": "안녕하세요"})
    with pytest.raises(UserError, match="손님 이름을 적어"):
        app.receive_message("flower", {"customer": "", "text": "안녕하세요"})
    with pytest.raises(UserError, match="문자 내용을 적어"):
        app.receive_message("flower", {"customer": "수진 님", "text": " "})
    with pytest.raises(UserError, match="문자 내용은"):
        app.receive_message("flower", {"customer": "수진 님", "text": "가" * (LIMITS["text"] + 1)})
    assert not (tmp_path / "state" / "flower" / "web_events.json").exists()


def test_direct_message_numbers_do_not_clash_with_prepared(tmp_path):
    """꽃집(준비된 문자 F1…)에 직접 넣은 문자는 M1 로, 받은 순서대로 'n번 문자'로 보인다."""
    from test_run import READ

    from flow_sentinel.history import HistoryStore

    steps = READ + [("record_decision", {"action": "처리", "reason": "새 주문", "clause_ids": ["C1"]})]
    _, state, _ = setup_shop(tmp_path, "flower")
    for eid in ("F1", "F2"):
        HistoryStore(state, "flower").mark_processed(eid)
    facts = MessageFacts(kind="새 요청", summary="근조화환 2개", items=[{"name": "근조화환", "qty": 2}])
    app = WebApp(tmp_path, lambda: script(steps), lambda m: (lambda ev, items: facts), owner_ids=["flower"])
    assert app.receive_message("flower", {"customer": "수진 님", "text": "근조화환 2개 돼요?"}) == "M1"
    s = wait(app)
    m1 = s["events"][-1]
    assert (m1["id"], m1["label"]) == ("M1", "3번 문자") and s["labels"]["F1"] == "1번 문자"
    assert s["waiting"][0] == "F3" and "F1" not in s["waiting"]  # 준비된 문자는 그대로 남는다
    assert s["has_prepared"] is True


def test_relabel_reads_like_people_talk():
    labels = number_labels(["F1", "F4a", "M1"], ["P1", "P12"])
    assert labels == {"F1": "1번 문자", "F4a": "2번 문자", "M1": "3번 문자", "P1": "1번 결정", "P12": "12번 결정"}
    assert relabel("F1과 같은 문의라 답하지 않았어요.", labels) == "1번 문자와 같은 문의라 답하지 않았어요."
    assert relabel("계획서엔 환불 불가인데 판례 P1은 반액이라 여쭤봐요.", labels) == "계획서엔 환불 불가인데 1번 결정은 반액이라 여쭤봐요."
    assert relabel("[사장님 거절 → 판례 P12로 기록, 건 F4a 종료]", labels) == "[사장님 거절 → 12번 결정으로 기록, 2번 문자에서 시작한 일 종료]"
    assert relabel("P1이 있어서 M1을 F4a으로 묶어요", labels) == "1번 결정이 있어서 3번 문자를 2번 문자로 묶어요"
    assert relabel("P1이에요", labels) == "1번 결정이에요"
    assert relabel("P1 → 계획서 2안", labels) == "1번 결정 → 계획서 2안"
    assert relabel("이번 판례(P1)를 규칙으로", labels) == "이번 1번 결정을 규칙으로"
    assert relabel("F10, AF1, F1x 는 다른 글자", labels) == "F10, AF1, F1x 는 다른 글자"  # 번호 일부는 안 바꾼다
    assert relabel(None, labels) is None


def test_http_new_routes(tmp_path, data_dir):
    app = WebApp(tmp_path, lambda: script(), lambda m: classifier)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, 0))
    port = server.server_address[1]
    server.RequestHandlerClass = make_handler(app, port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        def post(path, body):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("POST", path, body=body, headers={"Content-Type": "application/json"})
            r = c.getresponse()
            return r.status, json.loads(r.read())

        assert post("/api/shops", json.dumps({"name": ""})) == (400, {"error": "가게 이름을 적어 주세요."})
        assert post("/api/message?owner=flower", json.dumps({"customer": "수진 님", "text": "안녕"}))[0] == 400
        assert post("/api/procedure?owner=flower", json.dumps({"procedure": ""}))[0] == 400
        assert post("/api/shops", json.dumps({"name": "가" * 200_000})) == (400, {"error": "글이 너무 길어요. 줄여서 다시 넣어 주세요."})
        assert post("/api/shops", "[1, 2]")[0] == 400
    finally:
        server.shutdown()
        server.server_close()


def test_page_has_new_inputs_and_keeps_text_safe():
    page = (REPO / "src" / "flow_sentinel" / "web_page.html").read_text(encoding="utf-8")
    for words in ("평소에 어떻게 일하는지 적어 주세요", "맞춤법은 신경 쓰지 않아도 돼요. 적은 그대로 계획서의 바탕이 돼요.",
                  "가게 자료 (없으면 비워 두세요)", "이 문자 받기", "문장 고치기", "시연 문자 받기", "/api/shops", "/api/message",
                  "/api/procedure"):
        assert words in page, words
    assert "innerHTML" not in page  # 넣은 글은 textContent 로만 그린다
