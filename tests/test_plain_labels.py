"""카드 35: 조항 번호(C1) 대신 이름, '프로그램이 되돌린 초안' 목록.

- 이름 규칙: title 이 있으면 그것, 없으면 '규칙 N', 겹치면 뒤에 숫자. 글 속 번호는 보여 줄 때만 이름으로.
- 화면 상태: 사람 눈에 보이는 글에 'C숫자'가 안 남는다. 내부 번호(clause_ids, 조항 id)는 그대로다.
- 되돌린 초안: 같은 문자에 그 뒤 사장님 화면에 무엇이 올라갔으면 '다시 올렸어요', 아무것도 없으면 '직접 확인해 주세요'.
"""

import re

from judge_fixtures import fake_classifier, setup_shop
from test_run import F4_DRAFT, READ, script
from test_web import wait, web_shop

from flow_sentinel.history import HistoryStore
from flow_sentinel.labels import GONE, clause_label, clause_labels, name_clauses, precedent_label
from flow_sentinel.review import render_plan
from flow_sentinel.web import AFTER_KO, WebApp

C_NUM = re.compile(r"(?<![A-Za-z0-9])C\d+(?![A-Za-z0-9])")
# 화면 상태에서 엔진 번호를 그대로 싣는 칸 (화면 API 의 기존 칸. 사람 눈에 그대로 보이지 않는다)
INTERNAL = {"id", "event_id", "case_id", "clause_ids", "precedent_ids", "precedent_id", "clause_lines",
            "approval_clauses", "labels", "clause_labels", "base_clause_labels", "payload", "procedure"}


def visible_texts(obj, key=None):
    """화면 상태에서 사람 눈에 보이는 글만 모은다 (엔진 번호 칸은 건너뛴다)."""
    if key in INTERNAL:
        return []
    if isinstance(obj, dict):
        return [t for k, v in obj.items() for t in visible_texts(v, k)]
    if isinstance(obj, list):
        return [t for v in obj for t in visible_texts(v, key)]
    return [obj] if isinstance(obj, str) else []


# ---------------------------------------------------------------- 이름 규칙


def test_untitled_plan_reads_rule_n_in_number_order():
    plan = {"clauses": [{"id": "C2"}, {"id": "C1"}, {"id": "C10"}]}
    assert clause_labels(plan) == {"C1": "규칙 1", "C2": "규칙 2", "C10": "규칙 3"}
    assert clause_label(plan, "C9") == GONE and clause_labels(None) == {}


def test_titles_are_used_and_duplicates_get_numbers():
    plan = {"clauses": [{"id": "C1", "title": " 당일  취소 "}, {"id": "C2", "title": "당일 취소"},
                        {"id": "C3", "title": "당일 취소 2"}, {"id": "C4", "title": ""}]}
    assert clause_labels(plan) == {"C1": "당일 취소", "C2": "당일 취소 2", "C3": "당일 취소 2 2", "C4": "규칙 4"}


def test_numbers_in_ai_text_become_names_with_matching_particles():
    names = {"C1": "선금 받기", "C2": "환불 기준", "C3": "규칙 3", "C4": "규칙 2"}
    assert name_clauses("조항 C1에 따라 C2를 보고 C1은 빼요", names) == "조항 ‘선금 받기’에 따라 ‘환불 기준’을 보고 ‘선금 받기’는 빼요"
    assert name_clauses("C3은 C4은 C2 이(가) 있어요", names) == "‘규칙 3’은 ‘규칙 2’는 ‘환불 기준’이 있어요"
    assert name_clauses("C9로 F4a P1 ABC1", names) == f"‘{GONE}’으로 F4a P1 ABC1"
    assert precedent_label("P3") == "3번 결정"


def test_terminal_plan_view_shows_names():
    out = render_plan({"summary": "s", "clauses": [
        {"id": "C1", "title": "선금 받기", "when": "a", "then": "b", "owner_approval": True, "source": "문장"},
        {"id": "C2", "when": "c", "then": "d", "owner_approval": False, "source": "문장"}]})
    assert "선금 받기: a → b [사장님 승인]" in out and "규칙 2: c → d" in out and not C_NUM.search(out)


# ---------------------------------------------------------------- 화면 상태


def test_old_records_show_rule_n_and_no_c_numbers(tmp_path):
    """이름 없는 옛 계획서와 옛 기록: 화면에는 '규칙 N'으로, 내부 번호는 그대로."""
    _, state, _ = setup_shop(tmp_path, "flower")
    h = HistoryStore(state, "flower")
    h.add_decision({"event_id": "F1", "customer": "수진 님", "action": "처리", "case_id": "F1",
                    "reason": "C1대로 견적을 보내요. C4는 해당 없어요", "clause_ids": ["C1"]})
    h.mark_processed("F1")
    s = WebApp(tmp_path, lambda: None, lambda m: fake_classifier, owner_ids=["flower"]).state("flower")
    assert s["clause_labels"]["C1"] == "규칙 1" and s["plan"]["clauses"][0]["id"] == "C1"
    assert s["events"][0]["decision"]["clause_ids"] == ["C1"]  # 내부 번호는 그대로
    assert s["events"][0]["decision"]["reason"] == "‘규칙 1’대로 견적을 보내요. ‘규칙 4’는 해당 없어요"
    assert s["plan_history"][0]["clause_labels"] == s["clause_labels"]
    bad = [t for t in visible_texts(s) if C_NUM.search(t)]
    assert bad == []


# ---------------------------------------------------------------- 되돌린 초안 두 갈래

SEND_FIRST = ("send_message", {"text": F4_DRAFT, "clause_ids": ["C4"]})  # 판단을 적기 전에 초안부터 올림


def test_blocked_drafts_split_into_resent_and_nothing_came_up(tmp_path):
    f4a = READ + [SEND_FIRST,
                  ("record_decision", {"action": "승인 요청", "reason": "C4대로 안내", "clause_ids": ["C4"]}),
                  ("send_message", {"text": F4_DRAFT, "clause_ids": ["C4"]})]
    # 감사 문자: 초안부터 올렸다가 되돌려지고, 침묵으로 끝나 사장님 화면엔 아무것도 안 올라간다
    f7 = READ + [("send_message", {"text": "감사해요!", "clause_ids": []}),
                 ("record_decision", {"action": "침묵", "reason": "감사 인사라 할 일 없음", "clause_ids": []})]
    app = web_shop(tmp_path, script(f4a, f7), skip=("F1", "F2", "F3", "F6", "F4", "F5a", "F5"))

    app.next_event("flower")
    s = wait(app)
    card = s["pending"]
    assert card["kind"] == "send" and card["clause_lines"][0].startswith("C4.")  # 엔진 칸은 그대로
    assert card["clause_lines_label"][0].startswith("규칙 4 · ") and card["approval_clause_labels"] == ["규칙 4"]
    assert [b["after"] for b in s["blocked"]] == ["again"]  # 카드가 지금 떠 있다
    app.answer("flower", {"id": card["id"], "decision": "approve"})
    wait(app)

    app.next_event("flower")
    s = wait(app)
    assert s["pending"] is None
    assert s["metrics"]["blocked_count"] == len(s["blocked"]) == 2
    first, second = s["blocked"]
    ev = {e["id"]: e for e in s["events"]}
    assert (first["event_id"], first["customer"]) == ("F4a", ev["F4a"]["customer"])
    assert first["label"] == ev["F4a"]["label"] and first["label"].endswith("번 문자")  # 몇 번 문자인지 사람 말로
    assert first["reasons"] == ["AI 가 판단을 적기 전에 초안부터 올려서 되돌렸어요."]
    assert first["after"] == "again" and first["after_text"] == AFTER_KO["again"] == "다시 올렸어요. 사장님이 할 일은 없어요."
    assert second["event_id"] == "F7" and second["label"] == ev["F7"]["label"]
    assert second["after"] == "none" and second["after_text"] == "이 문자는 아무것도 올라오지 않았어요. 직접 확인해 주세요."
    assert not [t for t in visible_texts(s) if C_NUM.search(t)]


def test_unknown_block_reason_is_shown_as_recorded(tmp_path):
    """바꿈표에 없는 까닭은 기록 문장 그대로 (번호만 이름으로)."""
    _, state, _ = setup_shop(tmp_path, "flower")
    h = HistoryStore(state, "flower")
    h.add_decision({"event_id": "F1", "customer": "수진 님", "action": "코드 거부", "case_id": "F1",
                    "reason": "코드 거부: 금액 30,000원은 조항 C3에 있어요; 사장님이 이번 메시지에서 이미 거절하셨어요. 다시 보내지 않아요.",
                    "draft": "초안"})
    h.mark_processed("F1")
    s = WebApp(tmp_path, lambda: None, lambda m: fake_classifier, owner_ids=["flower"]).state("flower")
    assert s["blocked"][0]["reasons"] == ["금액 30,000원은 ‘규칙 3’에 있어요",  # 이름 앞 '조항'은 뺀다
                                          "사장님이 이 문자에서 이미 거절하셔서 다시 올리지 않았어요."]
    assert s["blocked"][0]["after"] == "none"
