# 웹 2차 개편(판례 원문 매칭, 이전 계획서 원문 열람·재적용 API, 화면 안전성) 테스트
from __future__ import annotations

import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

from flow_sentinel.history import HistoryStore, PrecedentStore
from flow_sentinel.storage import PlanStore, load_owner, save_edited_procedure
from flow_sentinel.web import UserError, WebApp, make_handler
from judge_fixtures import REPO, fake_classifier, setup_shop

PLAN_V1 = {
    "summary": "1안 요약",
    "clauses": [{"id": "C1", "when": "문의가 오면", "then": "1안대로 답한다", "owner_approval": False, "source": "문장"}],
    "open_questions": ["1안 열린 질문"],
}
PLAN_V2 = {
    "summary": "2안 요약",
    "clauses": [
        {"id": "C1", "when": "문의가 오면", "then": "2안대로 답한다", "owner_approval": False, "source": "문장"},
        {"id": "C2", "when": "당일 취소면", "then": "사장님께 묻는다", "owner_approval": True, "source": "판례"},
    ],
    "open_questions": [],
}


def _make_app(tmp_path):
    owner, state, _ = setup_shop(tmp_path, "flower")
    store = PlanStore(state, "flower")
    # setup_shop 이 넣은 기본 1안을 지우고 테스트용 1안·2안을 넣는다
    for p in store.dir.glob("v*.json"):
        p.unlink()
    h = owner.current_hash()
    store.save(PLAN_V1, status="approved", procedure_hash=h)
    store.save(PLAN_V2, status="approved", procedure_hash=h, promoted_from="P1")
    return WebApp(tmp_path, lambda: None, lambda m: fake_classifier, owner_ids=["flower"])


def test_plan_versions_expose_full_clauses_and_restore_creates_new_version(tmp_path):
    app = _make_app(tmp_path)
    st = app.state("flower")
    assert len(st["plan_history"]) == 2
    assert st["plan_history"][0]["summary"] == "1안 요약"
    assert st["plan_history"][0]["clauses"][0]["id"] == "C1"
    assert st["plan_history"][0]["open_questions"] == ["1안 열린 질문"]
    assert st["plan"]["version"] == 2

    res = app.restore_plan("flower", {"version": 1})
    assert res == {"version": 3, "restored_from": 1}

    after = app.state("flower")
    assert after["plan"]["version"] == 3
    assert after["plan"]["restored_from"] == 1
    assert after["plan"]["summary"] == "1안 요약"
    assert after["plan"]["stale"] is False
    assert len(after["plan_history"]) == 3  # 기존 1안·2안 이력은 지우지 않는다


def test_restore_plan_preserves_stale_when_procedure_changed(tmp_path):
    app = _make_app(tmp_path)
    owner = load_owner(tmp_path / "data", "flower", tmp_path / "state")
    save_edited_procedure(owner, "바뀐 사장님 문장")
    app.restore_plan("flower", {"version": 1})
    after = app.state("flower")
    # 문장 수정 전 계획서 지문을 그대로 두므로 낡은 계획서 가드레일을 우회할 수 없다
    assert after["plan"]["version"] == 3
    assert after["plan"]["stale"] is True


@pytest.mark.parametrize("bad", [{"version": None}, {"version": True}, {"version": 0}, {"version": 99}, {"version": 2}])
def test_restore_plan_rejects_bad_or_current_version(tmp_path, bad):
    app = _make_app(tmp_path)
    with pytest.raises(UserError):
        app.restore_plan("flower", bad)


def test_http_restore_plan_endpoint(tmp_path):
    app = _make_app(tmp_path)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, 0))
    port = server.server_address[1]
    server.RequestHandlerClass = make_handler(app, port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.request("POST", "/api/plan/restore?owner=flower", body=json.dumps({"version": 1}),
                  headers={"Content-Type": "application/json"})
        r = c.getresponse()
        assert r.status == 200
        assert json.loads(r.read()) == {"version": 3, "restored_from": 1}
    finally:
        server.shutdown()
        server.server_close()


def test_precedents_include_exact_event_id_and_situation(tmp_path):
    app = _make_app(tmp_path)
    hist = HistoryStore(tmp_path / "state", "flower")
    precs = PrecedentStore(tmp_path / "state", "flower")

    # 1) 물음에 답해서 생긴 판례(case_id 비어 있음) → pending 의 precedent_id 로 정확히 F6 매칭
    p1 = precs.add(customer="민지 님", case_id="", situation="고객: 사장님 허락 받았어요", decision="답", reason="내가 보고 보낼게")
    hist.add_pending("F6", "민지 님", {"source_text": "사장님 허락 받았어요"}, "F6", "확정할까요?")
    hist.close_pending("F6", "답함", "내가 보고 보낼게", precedent_id=p1)
    hist.mark_processed("F6")

    # 2) 거절 판례(case_id=F4a 이지만 실제 거절은 F4) → situation 원문 일치로 F4 정확히 매칭
    f4_text = json.loads((tmp_path / "data" / "owners" / "flower" / "events" / "06_F4.json").read_text(encoding="utf-8"))["text"]
    precs.add(customer="수진 님", case_id="F4a", situation=f"고객: {f4_text} / 초안: ...", decision="거절", reason="단골 반액")
    hist.mark_processed("F4a")
    hist.mark_processed("F4")

    st = app.state("flower")
    by_id = {p["id"]: p for p in st["precedents"]}
    assert by_id["P1"]["event_id"] == "F6"
    assert "사장님 허락" in by_id["P1"]["situation"]
    assert by_id["P2"]["event_id"] == "F4"


def test_web_page_v2_contract_and_safety():
    page = (REPO / "src" / "flow_sentinel" / "web_page.html").read_text(encoding="utf-8")
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert banned not in page, banned
    for token in ("/api/plan/restore", "restored_from", "event_id"):
        assert token in page, token


def test_web_page_new_fields_and_ui_rules():
    import re

    page = (REPO / "src" / "flow_sentinel" / "web_page.html").read_text(encoding="utf-8")
    # 바깥 주소(CDN·웹 글꼴·바깥 그림) 금지: SVG 네임스페이스만 허용
    urls = re.findall(r"https?://[^\s'\"<>]+", page)
    assert all(u == "http://www.w3.org/2000/svg" for u in urls), urls
    # 화면이 지어 붙이면 안 되는 과장·오해 표현 금지
    for forbidden in ("안전함", "검증 완료", "자동으로 답장"):
        assert forbidden not in page, forbidden
    # 9절 새 칸·규칙 연결 확인 (승인 카드 구분, 범위 카드, 판례, 직원 설정 독립 탭, 매뉴얼 둘, 일정표 역할)
    for token in (
        "ai-zone", "code-zone", "is-unchecked", "문장·말투",
        "scope_options", "scope-compare", "scope-kind", "scope-who", "scope-until", "AI 추천",
        "prec-reason", "prec-lesson", "lesson_by", "clause_ids", "scopeLabel", "expired",
        "renderSettingsTab", "setDraft", "/api/settings", "이 직원에게는 쓰이지 않아요",
        "/api/manual?owner=", "/api/manual?shop=",
        "source_role", "source_employee", "왜 묻나요",
    ):
        assert token in page, token

