"""시연용 로컬 웹 화면 (4.5단계): `uv run flow-sentinel web`.

꽃집 장면으로 보면
------------------
브라우저에 페이지 한 장이 열린다. 왼쪽은 계획서, 가운데는 고객 메시지 흐름, 오른쪽은 판례.
사장님이 [다음 메시지 받기]를 누르면 F1 이 들어오고, AI가 문자를 보내려는 순간 승인 카드가 뜬다.
[승인] [거절] [취소] 중 하나를 누르면 그 답이 엔진으로 돌아가고, 엔진은 터미널에서 답을 받았을 때와 똑같이 이어간다.

엔진은 그대로다
---------------
runner.py(승인 화면)·plan_agent.py(계획서)·promote.py(판례를 규칙으로)는 '사장님 역할' 객체에게 묻는다.
터미널용(InteractiveApprover·InteractiveReviewer)과 답 파일용(Scripted…)이 이미 있고, 여기 WebOwner 는
같은 질문(승인 화면, AI 물음, 규칙으로 넣을까요, 계획서 사례 질문·승인)을 받아 화면 카드로 띄우고 버튼이 눌릴 때까지 기다리는 세 번째 '사장님 역할'일 뿐이다.
판단·가드레일·판례·계획서 저장은 전부 엔진 코드가 하고, 이 파일은 보여주고 답을 전달하기만 한다.

구조
----
- 파이썬 기본 웹 서버(http.server) + HTML 한 장(web_page.html). 새로 설치하는 패키지가 없다.
- 엔진은 작업 스레드에서 돈다. 사장님 답이 필요하면 작업 스레드가 카드(pending)를 걸고 기다린다.
- 브라우저는 1초마다 /api/state 를 읽어 화면을 그리고, 버튼을 누르면 /api/answer 로 답을 보낸다.
- 화면에서 직접 넣기 (2026-12-15): /api/shops(새 가게 → 바로 계획서 만들기), /api/procedure(문장 고치기),
  /api/message(손님 문자 받기). 넣은 것은 전부 state/ 아래에만 저장한다(data/owners 는 건드리지 않음, storage.py 참고).
  직접 넣은 문자는 state/<가게>/web_events.json 에 남고, 준비된 문자와 똑같이 run_events 로 처리된다.
- 화면에 보이는 번호는 사람 말로 바꾼다(F1 → '1번 문자', P1 → '1번 판례', 조항 C4 → 조항 이름 '당일 취소'). 엔진 번호는 그대로다.
- 화면에 보이는 메시지 흐름(AI 도구 순서, 보낸 문자, 사장님 답)은 state/<가게>/web_log.json 에도 남겨
  서버를 껐다 켜도 이어서 보인다. `reset` 하면 같이 지워진다.
- 이 컴퓨터(127.0.0.1)에서만 열린다. 다른 사이트가 몰래 버튼을 누르지 못하게 Host·Content-Type 을 확인한다.
"""

from __future__ import annotations

import json
import queue
import re
import sys
import threading
import time
import traceback
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from langchain_core.language_models import BaseChatModel

from .guardrails import LEDGER_KEY_PREFIX, SCHEDULE_KEY_PREFIX
from .history import HistoryStore, PrecedentStore
from .judge_agent import Classifier, Event, load_events
from .labels import GONE, clause_labels, name_clauses, particle, plain_words
from .workflow import work_flow
from .plan_agent import PlanCancelled, run_plan
from . import scope as scope_mod
from . import settings as settings_mod
from .manual import render_owner_manual, render_shop_manual
from .promote import PromotionView
from .runner import (
    NOT_RUN_FOR_CANCEL, PROMOTE_QUESTION, SCOPE_QUESTION, QuestionRequest, ScopeQuestion, SendRequest, run_events,
)
from .shop_store import ShopStore
from .storage import (
    CAPABILITIES, NEW_SHOPS, SHOP_INFO, Owner, PlanStore, create_shop, list_new_shops, list_owners, load_owner,
    plan_status, save_edited_procedure,
)

PAGE = Path(__file__).with_name("web_page.html")
KST = timezone(timedelta(hours=9))

# 화면에서 넣는 글의 최대 글자 수. 넘으면 한 줄 안내로 거절한다. (나중에 바꾸기 쉽게 한곳에 모음)
LIMITS = {"name": 30, "procedure": 4000, "store": 4000, "customer": 30, "text": 1000,
          "shop_id": 30, "shop_name": 30, "role": 30, "lesson": 300}
LIMIT_KO = {"name": "가게 이름", "procedure": "사장님 문장", "store": "가게 자료", "customer": "손님 이름", "text": "문자 내용",
            "shop_id": "가게 번호", "shop_name": "소속 가게 이름", "role": "역할", "lesson": "배운 것"}
DIRECT_PREFIX = "M"  # 화면에서 직접 넣은 문자의 엔진 번호: M1, M2 ... (준비된 문자 번호와 겹치면 건너뛴다)


class UserError(Exception):
    """화면에 그대로 보여줄 안내 (해요체)."""


class Closed(Exception):
    """서버가 꺼져서 답을 기다리던 작업을 멈춘다."""


# ---------------------------------------------------------------- 화면 카드에 담을 내용


def _clause(c: dict) -> dict:
    return {k: c.get(k) for k in ("id", "when", "then", "owner_approval", "source")}


def send_card(req: SendRequest) -> dict:
    """승인 카드. 숫자·승인 필요 여부는 runner.py 가 코드로 채운 그대로 옮긴다."""
    return {
        "event": {"id": req.event.id, "customer": req.event.customer, "text": req.event.text},
        "case_id": req.case_id, "version": req.version,
        "action": req.action, "reason": req.reason,
        "clause_lines": req.clause_lines, "approval_clauses": req.approval_clauses,
        "precedents": [{k: p.get(k) for k in ("id", "customer", "decision", "reason")} for p in req.precedents],
        "draft": req.text,
        # 어떤 쓰기 도구인지와 도구 인자 원본. 일정·장부 카드는 draft(사람용 한 줄) 대신 이 칸으로 내용을 보여줄 수 있다
        "tool_name": req.tool_name, "payload": dict(req.payload),
        # 코드가 확인한 것 (카드 23): 코드가 돌려서 통과한 검사만. AI 가 쓴 글(draft, reason)과 따로 보여준다
        "checks": [dict(c) for c in req.checks],
    }


def promotion_card(v: PromotionView) -> dict:
    p = v.precedent
    return {
        "precedent": {k: p.get(k) for k in ("id", "customer", "decision", "reason")},
        "base_version": v.base_version,
        "added": [_clause(c) for c in v.added],
        "changed": [{"before": _clause(a), "after": _clause(b)} for a, b in v.changed],
        # 조항 이름 (카드 35): 새 안의 이름과 지금 계획서의 이름. 화면은 번호 대신 이 이름을 보인다
        "clause_labels": dict(v.labels), "base_clause_labels": dict(v.base_labels),
    }


# ---------------------------------------------------------------- 도구 이름을 한글로

# 엔진은 터미널·기록에 영어 도구 이름(read_plan 등)을 남긴다. LangSmith trace·평가(evals.py)가 그 이름을 쓴다.
# 사장님 화면에서만 한글로 바꿔 보여준다. web_log.json 에는 원래 줄을 그대로 둔다.
TOOL_KO = {
    "read_plan": "계획서 확인", "read_history": "지난 기록 확인", "read_precedents": "사장님 결정 확인",
    "calc_quote": "견적 계산", "calc_refund": "환불 계산", "calc_share": "비율 계산", "calc_add": "금액 더하기",
    "shift_date": "날짜 계산", "next_time": "다음 수업 시각 계산", "check_time_gap": "시간 간격 확인",
    "lookup": "가게 자료 확인", "classify_message": "문자 종류 확인", "link_message": "앞 문자와 이어지는지 확인",
    "record_decision": "판단 기록", "send_message": "보내기 요청",
    "read_procedure": "사장님 문장 확인", "read_approved_plan": "지난 계획서 확인",
    "ask_owner_cases": "AI 질문", "submit_plan": "계획서 제출",
    "read_shop_records": "가게 공유 기록 확인", "check_schedule_slot": "일정 겹침 확인",
    "record_schedule": "일정 넣기 요청", "record_ledger": "장부 적기 요청",
}
# 저장되는 행동 값(침묵·물음)은 그대로 두고, 화면에 보일 때만 사장님 말로 (화면 web_page.html 의 ACTION_SHOW 와 같다)
ACTION_SHOW = {"침묵": "답 안 함", "물음": "AI 질문"}
FACT_KO = {"stock": "재고", "students": "학생 명단", "timetable": "시간표", SHOP_INFO: "가게 자료"}
# "AI 도구:" 줄에 찍히는 '이름:값' 꼴
STEP_KO = {
    "lookup": lambda v: f"{FACT_KO.get(v, v)} 확인",
    "classify": lambda v: f"문자 종류: {v}",
    "link": lambda v: f"앞 문자와 관계: {v}",
    "table": lambda v: f"프로그램이 정한 길: {ACTION_SHOW.get(v, v)}",
    "time_gap": lambda v: "시간 간격 " + {"ok": "충분", "short": "부족"}.get(v, v),
    "decision": lambda v: f"AI 판단: {ACTION_SHOW.get(v, v)}",
    "send": lambda v: {"ok": "보냄", "refused": "보내기 막힘(프로그램 확인)"}.get(v, v),
}
_TOOL_RE = re.compile(r"\b(" + "|".join(sorted(TOOL_KO, key=len, reverse=True)) + r")\b( ?(?:으로|로))?")


def _with_ro(word: str) -> str:
    """받침에 맞춰 '으로/로'를 붙인다 (받침 없음·ㄹ받침 → 로)."""
    last = word[-1]
    jong = (ord(last) - 0xAC00) % 28 if "가" <= last <= "힣" else 0
    return word + ("로" if jong in (0, 8) else "으로")


def korean_step(step: str) -> str:
    name, _, value = step.partition(":")
    if value and name in STEP_KO:
        return STEP_KO[name](value)
    return TOOL_KO.get(step, step)


def korean_line(line: str) -> str:
    """화면용: 'AI 도구: read_plan → …' → 'AI가 한 일: 계획서 확인 → …', 코드 안내 속 도구 이름도 한글로."""
    head, sep, rest = line.partition("AI 도구: ")
    if sep:
        return head + "AI가 한 일: " + " → ".join(korean_step(x) for x in rest.split(" → "))

    def sub(m: re.Match) -> str:
        ko = TOOL_KO[m.group(1)]
        return f"'{ko}'" + (_with_ro(ko)[len(ko):] if m.group(2) else "")

    return _TOOL_RE.sub(sub, line)


# ---------------------------------------------------------------- 번호를 사람 말로

# 엔진 번호(F1, M2, P1)는 기록·trace·평가가 쓰므로 그대로 둔다. 화면에서만 '1번 문자', '1번 결정'으로 바꿔 보여준다.
# 문자 번호는 이 가게에서 받은 순서, 판례(화면 이름 '사장님 결정') 번호는 P 뒤 숫자다.
# 바로 뒤 조사는 바꾼 말의 끝 받침에 맞춘다 (F1은 → 1번 문자는, P1는 → 1번 결정은).
_PARTICLE = r"(이에요|예요|으로|로|이라|이고|이랑|(?:은|는|을|를|과|와|이|가|라|고|랑)(?![가-힣]))?"


def number_labels(received: list[str], precedent_ids: list[str]) -> dict[str, str]:
    labels = {eid: f"{i}번 문자" for i, eid in enumerate(received, 1)}
    for pid in precedent_ids:
        if re.fullmatch(r"P\d+", pid):
            labels[pid] = f"{pid[1:]}번 결정"
    return labels


def relabel(text: str | None, labels: dict[str, str]) -> str | None:
    """화면용 글 속 엔진 번호를 사람 말로: '건 F4 종료' → '4번 문자에서 시작한 일 종료', '판례 P1은' → '1번 결정은'."""
    if not text or not labels:
        return text
    ids = "|".join(re.escape(x) for x in sorted(labels, key=len, reverse=True))
    text = re.sub(r"판례\s*\((" + ids + r")\)", r"\1", text)  # '판례(P1)를' → 'P1를' (아래에서 '1번 결정을')
    pat = re.compile(r"(건 |판례 )?(?<![A-Za-z0-9])(" + ids + r")(?![A-Za-z0-9])" + _PARTICLE)

    def sub(m: re.Match) -> str:
        head, eid, p = m.group(1) or "", m.group(2), m.group(3) or ""
        if head == "건 ":
            name = f"{labels[eid]}에서 시작한 일"
            return name + particle(name, p)
        if labels[eid].endswith("결정"):
            head = ""  # '판례 1번 결정'처럼 겹치지 않게
        return head + labels[eid] + particle(labels[eid], p)

    return pat.sub(sub, text)


def _clause_line(line: str, clabels: dict[str, str]) -> str:
    """엔진이 만든 근거 조항 줄 'C4. 언제 → 무엇' 을 '당일 취소 · 언제 → 무엇' 으로."""
    m = re.match(r"(C\d+)\. (.*)", line, re.S)
    if m:
        return f"{clabels.get(m.group(1), GONE)} · {plain_words(name_clauses(m.group(2), clabels))}"
    return plain_words(name_clauses(line, clabels)) or ""


# ---------------------------------------------------------------- 프로그램이 되돌린 초안 (카드 35)

# 기록의 까닭 문장 → 사장님이 읽을 쉬운 말. 여기 없는 까닭은 기록 문장을 그대로 보인다(지어내지 않는다).
BLOCK_REASON_KO = {
    "아직 판단을 기록하지 않았어요": "AI 가 판단을 적기 전에 초안부터 올려서 되돌렸어요.",
}
_OWNER_STOPPED = re.compile(r"사장님이 이번 메시지에서 이미 (거절|취소|보류)하셨어요\. 다시 (?:보내지 않아요|하지 않아요)")
# 되돌린 뒤 '사장님 화면에 무엇이 올라갔다'를 보여 주는 판단 기록: 사장님이 누른 답, AI 물음, 묶음 승인 뒤 실행 안 함
_SHOWN_ACTIONS = ("물음", NOT_RUN_FOR_CANCEL)
AFTER_KO = {
    "again": "다시 올렸어요. 사장님이 할 일은 없어요.",
    "none": "이 문자는 아무것도 올라오지 않았어요. 직접 확인해 주세요.",
    "running": "아직 처리 중이에요.",
}


def _block_reason(reason: str) -> list[str]:
    """'코드 거부: 까닭1; 까닭2.' → 쉬운 말 까닭 목록."""
    body = reason.removeprefix("코드 거부:").strip().rstrip(".")
    out = []
    for part in (x.strip() for x in body.split("; ") if x.strip()):
        m = _OWNER_STOPPED.fullmatch(part)
        if part in BLOCK_REASON_KO:
            out.append(BLOCK_REASON_KO[part])
        elif m:
            out.append(f"사장님이 이 문자에서 이미 {m.group(1)}하셔서 다시 올리지 않았어요.")
        else:
            out.append(part)
    return out or [reason]


def blocked_drafts(hist: dict, labels: dict[str, str], shown: Callable[[str | None], str | None], *,
                   running: str | None = None, pending_event: str | None = None) -> list[dict]:
    """판단 기록의 '코드 거부' 줄마다 한 줄: 어느 손님의 몇 번 문자, 왜 되돌렸나, 그 뒤 어떻게 됐나.
    그 뒤는 같은 문자의 뒤쪽 판단 기록으로 코드가 가른다. 사장님 화면에 카드(승인·거절·취소·답·답 없음, AI 물음)가
    올라간 기록이 있거나 지금 그 문자의 카드가 떠 있으면 'again', 아직 처리 중이면 'running', 아니면 'none'."""
    decisions = hist.get("decisions", [])
    out = []
    for i, d in enumerate(decisions):
        if d.get("action") != "코드 거부":
            continue
        eid = d.get("event_id")
        later = [x for x in decisions[i + 1:] if x.get("event_id") == eid]
        if eid == pending_event or any(str(x.get("action", "")).startswith("사장님 ") or x.get("action") in _SHOWN_ACTIONS
                                       for x in later):
            after = "again"
        elif eid == running:
            after = "running"
        else:
            after = "none"
        out.append({
            "event_id": eid, "label": labels.get(eid, "받은 문자"), "customer": d.get("customer", ""),
            "reasons": [shown(x) for x in _block_reason(str(d.get("reason", "")))],
            "after": after, "after_text": AFTER_KO[after],
        })
    return out


# ---------------------------------------------------------------- 문자 한 통의 지금 상태와 사장님 결정 (카드 35 후속)

# 판단 기록에서 사장님이 한 일로 읽는 줄. 행동 값은 저장된 그대로다
OWNER_ACTIONS = ("사장님 승인", "사장님 거절", "사장님 취소", "사장님 답", "사장님 답 없음", NOT_RUN_FOR_CANCEL)
DONE_KO = {"send_message": "승인해서 보냄", "record_schedule": "승인해서 일정에 넣음", "record_ledger": "승인해서 장부에 적음"}
STATUS_KO = {
    "running": "처리 중", "waiting": "사장님 답 기다림", "answered": "사장님이 답함", "held": "사장님 답 없이 멈춤",
    "silent": "답 안 함", "processed": "할 일 없이 끝남", "unknown": "",
}


def kst_iso(iso: str | None) -> str | None:
    """저장된 시각(UTC 등 시간대가 붙은 ISO)을 한국 시각 ISO 로. 저장 값은 그대로 두고 보여 줄 때만 쓴다(점검 39).
    시간대가 없거나 읽을 수 없으면 그대로 돌려준다."""
    if not iso:
        return iso
    try:
        t = datetime.fromisoformat(iso)
    except ValueError:
        return iso
    return t.astimezone(KST).isoformat(timespec="seconds") if t.tzinfo else iso


def owner_actions(decisions: list[dict], eid: str) -> list[dict]:
    """이 문자에서 사장님이 한 일, 기록된 순서대로. 화면 요청 상세의 '사장님 결정' 칸이 쓴다.
    action 은 '승인'·'거절'·'취소'·'답'·'답 없음'·'건 취소로 실행 안 함', reason 은 사장님이 적은 말(승인은 빈칸)."""
    out = []
    for d in decisions:
        if d.get("event_id") != eid or d.get("action") not in OWNER_ACTIONS:
            continue
        out.append({"action": d["action"].removeprefix("사장님 "), "reason": d.get("reason") or "",
                    "tool_name": d.get("tool_name") or "send_message", "precedent_ids": list(d.get("precedent_ids") or [])})
    return out


def event_status(eid: str, decisions: list[dict], executed: list[dict], pending_items: dict, *,
                 running: bool, card_up: bool) -> dict:
    """목록 딱지에 쓸 '지금 상태'. AI 의 첫 판단이 아니라 그 뒤 어떻게 됐는지를 기록으로 가른다(AI 를 부르지 않는다).
    앞 줄이 먼저다: 처리 중 → 사장님 답 기다림(지금 카드가 떠 있거나 물음이 기다리는 중) → 승인해서 한 일이 있음
    → 사장님의 마지막 거절·취소·답·답 없음 → AI 판단이 침묵 → 처리 → 모름(빈칸. 기록에 없는 것은 지어내지 않는다).
    asked: 이 문자에서 AI 가 사장님께 한 번이라도 물었나(물음·사장님 답·답 없음 기록, 또는 진행 예정에 이 문자가 있음)."""
    mine = [d for d in decisions if d.get("event_id") == eid]
    in_pending = [p for p in pending_items.values() if eid in (p.get("events") or [])]
    asked = bool(in_pending) or any(d.get("action") in ("물음", "사장님 답", "사장님 답 없음") for d in mine)
    waiting = card_up or any(p.get("status") == HistoryStore.WAITING for p in in_pending)
    last_owner = next((d for d in reversed(mine) if d.get("action") in ("사장님 거절", "사장님 취소", "사장님 답", "사장님 답 없음")),
                      None)
    main = next((d for d in reversed(mine) if d.get("action") in ("처리", "침묵", "물음", "승인 요청")), None)
    if running:
        key = "running"
    elif waiting:
        key = "waiting"
    elif executed:
        tools = list(dict.fromkeys(a.get("tool_name") or "send_message" for a in executed))
        return {"key": "done", "text": " · ".join(DONE_KO.get(t, "승인해서 함") for t in tools), "asked": asked}
    elif last_owner is not None:
        act = last_owner["action"]
        if act == "사장님 거절":
            send = (last_owner.get("tool_name") or "send_message") == "send_message"
            return {"key": "stopped", "text": "사장님이 안 보내기로 함" if send else "사장님이 안 하기로 함", "asked": asked}
        if act == "사장님 취소":
            return {"key": "stopped", "text": "사장님이 이 문자 일을 끝냄", "asked": asked}
        key = "answered" if act == "사장님 답" else "held"
    elif main and main.get("action") == "침묵":
        key = "silent"
    elif main and main.get("action") == "처리":
        key = "processed"
    else:
        key = "unknown"
    return {"key": key, "text": STATUS_KO[key], "asked": asked}


def _limit(body: dict, key: str, *, required: bool) -> str:
    """화면에서 넣은 글 하나를 꺼내 확인한다. 빈칸·너무 긴 글은 한 줄 안내로 거절."""
    text = str(body.get(key) or "").strip()
    word = LIMIT_KO[key]
    batchim = "가" <= word[-1] <= "힣" and (ord(word[-1]) - 0xAC00) % 28 != 0
    if required and not text:
        raise UserError(f"{word}{'을' if batchim else '를'} 적어 주세요.")
    if len(text) > LIMITS[key]:
        raise UserError(f"{word}{'은' if batchim else '는'} {LIMITS[key]:,}자까지 넣을 수 있어요. (지금 {len(text):,}자)")
    return text


def _capabilities(raw: Any) -> list[str]:
    """새 직원이 할 수 있는 일(능력) 목록. 비면 문자 보내기만, 허용 목록(storage.CAPABILITIES) 밖의 값은 거절."""
    if raw is None or raw == []:
        return ["send_message"]
    if not isinstance(raw, list) or any(not isinstance(c, str) or c not in CAPABILITIES for c in raw):
        raise UserError(f"할 수 있는 일은 {', '.join(CAPABILITIES)} 중에서만 고를 수 있어요.")
    return list(dict.fromkeys(raw))  # 같은 값을 두 번 보내도 한 번만


# ---------------------------------------------------------------- 가게 하나


@dataclass
class Shop:
    """가게 한 곳의 화면 상태. 작업(메시지 처리·계획서 만들기)은 한 번에 하나만 돈다."""

    owner: Owner
    state_dir: Path
    pending: dict | None = None  # 지금 사장님께 띄운 카드
    busy: str | None = None  # "F1 처리 중" 같은 안내
    error: str | None = None
    _answers: queue.Queue[dict] = field(default_factory=lambda: queue.Queue(maxsize=1))
    _where: str = ""  # 지금 돌고 있는 일: 이벤트 번호, "plan", 또는 빈칸
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        saved = self._load_web_log()
        self.events_log: dict[str, dict] = saved.get("events", {})
        self.plan_log: list[str] = saved.get("plan", [])

    # --- 화면 기록 파일 (state/<가게>/web_log.json) ---
    @property
    def web_log_path(self) -> Path:
        return self.state_dir / self.owner.id / "web_log.json"

    def _load_web_log(self) -> dict:
        try:
            return json.loads(self.web_log_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _save_web_log(self) -> None:
        self.web_log_path.parent.mkdir(parents=True, exist_ok=True)
        self.web_log_path.write_text(json.dumps({"events": self.events_log, "plan": self.plan_log},
                                                ensure_ascii=False, indent=2), encoding="utf-8")

    # --- 화면에서 직접 넣은 손님 문자 (state/<가게>/web_events.json). 준비된 문자(events/)와 같은 모양이다 ---
    @property
    def direct_path(self) -> Path:
        return self.state_dir / self.owner.id / "web_events.json"

    def direct_events(self) -> list[Event]:
        try:
            return [Event(**x) for x in json.loads(self.direct_path.read_text(encoding="utf-8"))]
        except FileNotFoundError:
            return []

    def add_direct_event(self, customer: str, text: str) -> Event:
        """누른 순간(한국 시각)을 받은 시각으로, 준비된 문자와 겹치지 않는 번호로 저장한다. 처리 전에 저장해 둔다."""
        mine = self.direct_events()
        taken = {e.id for e in load_events(self.owner)} | {e.id for e in mine}
        n = len(mine) + 1
        while f"{DIRECT_PREFIX}{n}" in taken:
            n += 1
        ev = Event(id=f"{DIRECT_PREFIX}{n}", customer=customer, text=text,
                   received_at=datetime.now(KST).isoformat(timespec="seconds"))
        self.direct_path.parent.mkdir(parents=True, exist_ok=True)
        self.direct_path.write_text(json.dumps([e.model_dump() for e in mine + [ev]], ensure_ascii=False, indent=2),
                                    encoding="utf-8")
        return ev

    def all_events(self) -> list[Event]:
        """준비된 문자 + 직접 넣은 문자."""
        return load_events(self.owner) + self.direct_events()

    def outbox(self) -> list[dict]:
        p = self.state_dir / self.owner.id / "outbox.jsonl"
        if not p.exists():
            return []
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]

    def say(self, text: str) -> None:
        """엔진이 터미널에 찍던 진행 문장을 화면 기록으로 받는다."""
        lines = [x.rstrip() for x in str(text).strip("\n").splitlines() if x.strip()]
        with self._lock:
            if self._where == "plan":
                self.plan_log.extend(lines)
            elif self._where:
                self.events_log.setdefault(self._where, {}).setdefault("lines", []).extend(lines)

    def snapshot(self) -> tuple[dict, list[str]]:
        """화면에 그릴 기록의 복사본 (작업 스레드가 덧붙이는 중에도 안전하게)."""
        with self._lock:
            return json.loads(json.dumps(self.events_log)), list(self.plan_log)


@dataclass
class WebOwner:
    """화면 버튼을 기다리는 사장님 역할. runner.Approver 와 plan_agent.Reviewer 를 같은 모양으로 갖췄다."""

    app: WebApp
    shop: Shop

    def decide(self, req: SendRequest) -> tuple[str, str]:
        a = self.app.ask(self.shop, "send", send_card(req))
        return a["decision"], a.get("reason", "")

    def answer_question(self, q: QuestionRequest) -> str | None:
        a = self.app.ask(self.shop, "question", {
            "event": {"id": q.event.id, "customer": q.event.customer, "text": q.event.text},
            "case_id": q.case_id, "question": q.question, "detail": q.detail, "clause_lines": q.clause_lines,
            "precedents": [{k: p.get(k) for k in ("id", "customer", "decision", "reason")} for p in q.precedents]})
        return a.get("answer") or None

    def ask_promote(self, req: SendRequest | QuestionRequest, precedent_id: str) -> bool:
        a = self.app.ask(self.shop, "promote", {
            "question": PROMOTE_QUESTION.format(pid=precedent_id), "precedent_id": precedent_id,
            "event": {"id": req.event.id, "customer": req.event.customer}})
        return bool(a["yes"])

    def ask_scope(self, q: ScopeQuestion) -> dict:
        """'규칙으로 넣을까요?' 카드(kind promote)를 '어디까지 적용할까요?'로 넓힌다. 예전 칸은 그대로 두고 새 칸을 더한다.
        답은 새 모양({decision: once|limited|rule, who, until, lesson})과 예전 모양({yes: true/false})을 둘 다 받는다."""
        p = q.precedent
        a = self.app.ask(self.shop, "promote", {
            "question": PROMOTE_QUESTION.format(pid=p["id"]), "precedent_id": p["id"],
            "event": {"id": q.event.id, "customer": q.event.customer},
            "scope_question": SCOPE_QUESTION,
            "attempt": q.attempt, "tool_name": getattr(q.request, "tool_name", None),
            "owner_decision": {"decision": p.get("decision"), "reason": p.get("reason")},
            "lesson": q.lesson, "lesson_note": q.note,
            "scope_options": q.options, "suggested": q.suggested})
        if "yes" in a:
            return {"kind": "rule" if a["yes"] else "once", "lesson": None}
        return a

    def review_promotion(self, view: PromotionView) -> str:
        return self.app.ask(self.shop, "promotion", promotion_card(view))["decision"]

    def answer_cases(self, draft: dict, cases: list[dict]) -> list[str]:
        a = self.app.ask(self.shop, "cases", {
            "draft": {"summary": draft.get("summary", ""), "clauses": [_clause(c) for c in draft.get("clauses", [])],
                      "open_questions": draft.get("open_questions", [])},
            "clause_labels": clause_labels(draft),
            "cases": [{"question": c["question"], "why": c.get("why", "")} for c in cases]})
        if a.get("cancel_plan"):
            raise PlanCancelled()
        return a["answers"]

    def review_plan(self, plan: dict) -> tuple[str, str]:
        a = self.app.ask(self.shop, "plan_review", {
            "plan": {"summary": plan.get("summary", ""), "clauses": [_clause(c) for c in plan.get("clauses", [])],
                     "open_questions": plan.get("open_questions", [])},
            "clause_labels": clause_labels(plan)})
        if a.get("cancel_plan"):
            raise PlanCancelled()
        return a["decision"], a.get("reason", "")


def _check_answer(kind: str, pending: dict, body: dict) -> dict:
    """버튼 답의 모양을 확인한다. 틀리면 화면에 보여줄 말로 UserError."""
    if kind == "send":
        d = body.get("decision")
        if d not in ("approve", "reject", "cancel"):
            raise UserError("승인·거절·취소 중 하나를 골라 주세요.")
        reason = str(body.get("reason", "")).strip()
        if d != "approve" and not reason:
            raise UserError("왜 안 보내는지 이유를 적어 주세요. 사장님 결정으로 남아 다음 문자부터 근거가 돼요.")
        return {"decision": d, "reason": reason if d != "approve" else ""}
    if kind == "question":
        if body.get("skip") is True:
            return {"answer": None}
        answer = str(body.get("answer", "")).strip()
        if not answer:
            raise UserError("어떻게 할지 적어 주세요. 지금 정하기 어려우면 [나중에 볼게요]를 눌러 주세요.")
        return {"answer": answer}
    if kind == "promote":
        if isinstance(body.get("yes"), bool):  # 예전 모양: 네(규칙으로) / 아니요(이번만)
            return {"yes": body["yes"]}
        received = (pending.get("scope_options") or {}).get("received_date")
        if body.get("decision") not in scope_mod.KINDS or not received:
            raise UserError("네 또는 아니요를 골라 주세요." if not received else "이번만·한정·앞으로 계속 중 하나를 골라 주세요.")
        until = body.get("until")
        if until == "date":
            raise UserError("기한 날짜를 YYYY-MM-DD 로 적어 주세요.")
        try:  # 날짜와 '받은 날 이후'는 코드가 확인한다
            sc = scope_mod.normalize_scope({"kind": body["decision"], "who": body.get("who"), "until": until}, received)
        except scope_mod.ScopeError as e:
            raise UserError(f"{e}.") from None
        if body.get("lesson") is not None and not isinstance(body["lesson"], str):
            raise UserError("배운 것은 글자로 적어 주세요.")
        return {**sc, "lesson": _limit(body, "lesson", required=False) or None}
    if kind == "promotion":
        if body.get("decision") not in ("approve", "reject"):
            raise UserError("새 계획서로 쓸지, 지금 계획서 그대로 둘지 골라 주세요.")
        return {"decision": body["decision"]}
    if kind in ("cases", "plan_review") and body.get("cancel_plan") is True:
        return {"cancel_plan": True}  # 계획서 만들기 취소: 계획서 카드 두 곳에서만 받는다
    if kind == "cases":
        answers = body.get("answers")
        n = len(pending["cases"])
        if not isinstance(answers, list) or len(answers) != n or not all(str(a).strip() for a in answers):
            raise UserError(f"AI 질문 {n}개에 모두 답해 주세요.")
        return {"answers": [str(a).strip() for a in answers]}
    if kind == "plan_review":
        d = body.get("decision")
        if d not in ("approve", "reject"):
            raise UserError("승인 또는 거절을 골라 주세요.")
        reason = str(body.get("reason", "")).strip()
        if d == "reject" and not reason:
            raise UserError("무엇을 고칠지 적어 주세요.")
        return {"decision": d, "reason": reason if d == "reject" else ""}
    raise UserError("알 수 없는 카드예요.")


# ---------------------------------------------------------------- 앱


class WebApp:
    """가게들의 화면 상태와 엔진 작업을 들고 있다. HTTP 와 상관없이 테스트할 수 있게 따로 뒀다."""

    def __init__(self, root: Path, model_factory: Callable[[], BaseChatModel],
                 classifier_factory: Callable[[BaseChatModel], Classifier], owner_ids: list[str] | None = None):
        self.root = root
        self.data_dir, self.state_dir = root / "data", root / "state"
        self._model_factory, self._classifier_factory = model_factory, classifier_factory
        self._model: BaseChatModel | None = None
        self._classifier: Classifier | None = None
        self.lock = threading.Lock()
        self.closed = threading.Event()
        # 준비된 가게(data/owners) 다음에 화면에서 만든 가게(state/new_shops). 고친 문장은 state 쪽을 읽는다
        ids = owner_ids or list_owners(self.data_dir) + list_new_shops(self.state_dir)
        self.shops = {oid: Shop(load_owner(self.data_dir, oid, self.state_dir), self.state_dir) for oid in ids}

    # --- 모델은 처음 쓸 때 만든다 ---
    def model(self) -> tuple[BaseChatModel, Classifier]:
        if self._model is None:
            self._model = self._model_factory()
            self._classifier = self._classifier_factory(self._model)
        return self._model, self._classifier  # type: ignore[return-value]

    def shop(self, owner_id: str | None) -> Shop:
        if owner_id is None:
            return next(iter(self.shops.values()))
        if owner_id not in self.shops:
            raise UserError(f"'{owner_id}' 가게가 없어요.")
        return self.shops[owner_id]

    # --- 작업 스레드 쪽: 카드를 걸고 버튼을 기다린다 ---
    def ask(self, shop: Shop, kind: str, data: dict) -> dict:
        with self.lock:
            shop.pending = {"id": uuid.uuid4().hex[:12], "kind": kind, **data}
        while True:
            try:
                answer = shop._answers.get(timeout=0.5)
                break
            except queue.Empty:
                if self.closed.is_set():
                    raise Closed()
        with self.lock:
            shop.pending = None
        return answer

    # --- 브라우저 쪽: 버튼 답을 넘긴다 ---
    def answer(self, owner_id: str | None, body: dict) -> None:
        shop = self.shop(owner_id)
        with self.lock:
            p = shop.pending
            if p is None or p.get("answered") or body.get("id") != p["id"]:
                raise UserError("이 카드는 이미 답했거나 사라졌어요. 화면을 새로 고쳐 주세요.")
            clean = _check_answer(p["kind"], p, body)
            shop.pending = {**p, "answered": True}  # 같은 카드를 두 번 누르지 못하게
            shop._answers.put(clean)

    # --- 작업 시작 ---
    def _start(self, shop: Shop, busy: str, where: str, job: Callable[[BaseChatModel, Classifier], None]) -> None:
        with self.lock:
            if any(s.busy for s in self.shops.values()):
                raise UserError("지금 하던 일이 끝나면 다시 눌러 주세요.")
            model, classifier = self.model()  # 키가 없으면 여기서 멈춘다 (아직 아무것도 안 바꿈)
            shop.busy, shop.error, shop._where = busy, None, where

        def work() -> None:
            try:
                job(model, classifier)
            except Closed:
                pass
            except BaseException as e:  # noqa: BLE001 - 화면에 보여주고 서버는 계속 돈다
                traceback.print_exc()
                shop.error = f"{type(e).__name__}: {e}"
            finally:
                with self.lock:
                    shop.busy, shop.pending, shop._where = None, None, ""
                    shop._save_web_log()

        threading.Thread(target=work, daemon=True, name=f"web-{shop.owner.id}-{where}").start()

    def _check_plan(self, shop: Shop) -> None:
        """승인된 최신 계획서가 있어야 문자를 받는다. 사장님 문장을 고쳐 계획서가 낡았으면 다시 승인받기 전까지 막는다."""
        st = plan_status(shop.owner, PlanStore(self.state_dir, shop.owner.id))
        if st["approved_version"] is None:
            raise UserError("승인된 계획서가 없어요. 먼저 [계획서 만들기]를 눌러 주세요.")
        if st["stale"]:
            raise UserError("사장님 문장이 바뀌어 계획서가 낡았어요. [계획서 만들기]로 다시 승인받은 뒤 문자를 받아요.")

    def _todo(self, shop: Shop) -> list[Event]:
        """아직 처리 안 된 문자. 직접 넣었는데 처리가 끝나지 않은 문자(오류로 멈춤)가 먼저, 그다음 준비된 문자."""
        done = set(HistoryStore(self.state_dir, shop.owner.id).processed())
        return [e for e in shop.direct_events() + load_events(shop.owner) if e.id not in done]

    def next_event(self, owner_id: str | None):
        """아직 안 받은 메시지 중 첫 번째 하나를 처리한다."""
        shop = self.shop(owner_id)
        self._check_plan(shop)
        todo = self._todo(shop)
        if not todo:
            raise UserError("받을 메시지를 다 받았어요.")
        self._run_event(shop, todo[0])
        return todo[0].id

    def receive_message(self, owner_id: str | None, body: dict) -> str:
        """화면에서 직접 넣은 손님 문자를 받아, 준비된 문자와 똑같이 엔진(run_events)으로 처리한다."""
        shop = self.shop(owner_id)
        customer = _limit(body, "customer", required=True)
        text = _limit(body, "text", required=True)
        self._check_plan(shop)
        with self.lock:
            if any(s.busy for s in self.shops.values()):
                raise UserError("지금 하던 일이 끝나면 다시 눌러 주세요.")
        self.model()  # 키가 없으면 여기서 멈춘다 (문자를 저장하기 전에)
        ev = shop.add_direct_event(customer, text)
        self._run_event(shop, ev)
        return ev.id

    def _run_event(self, shop: Shop, ev: Event) -> None:
        def job(model: BaseChatModel, classifier: Classifier) -> None:
            before = len(shop.outbox())
            with shop._lock:
                shop.events_log[ev.id] = {"lines": []}  # 실패 뒤 다시 누르면 새로 적는다
            try:
                res = run_events(shop.owner, self.state_dir, model, classifier, WebOwner(self, shop),
                                 events=[ev], say=shop.say)
            finally:
                sent = [m["text"] for m in shop.outbox()[before:]]
                with shop._lock:
                    shop.events_log[ev.id]["sent"] = sent
            o = res.outcomes[0]
            with shop._lock:
                shop.events_log[ev.id]["outcome"] = {
                    "action": o.action, "reason": o.reason, "case_id": o.case_id, "owner": o.owner,
                    "blocked": len(o.blocked), "promotions": [p.line() for p in o.promotions]}

        self._start(shop, f"{ev.customer} 문자를 처리하고 있어요", ev.id, job)

    def create_shop(self, body: dict) -> str:
        """'새 가게' 탭의 칸으로 AI 직원을 만들고, 바로 계획서 만들기를 시작한다.
        예전 칸 세 개(name, procedure, store)만 오면 예전처럼 새 가게 + 첫 직원(문자 보내기만)이다.
        shop_id 에 있는 가게 번호를 보내면 그 가게의 새 직원이 되어 가게 공유 기록(ShopStore)을 같이 쓴다."""
        name = _limit(body, "name", required=True)
        procedure = _limit(body, "procedure", required=True)
        store = _limit(body, "store", required=False)
        shop_id = _limit(body, "shop_id", required=False)
        shop_name = _limit(body, "shop_name", required=False)
        role = _limit(body, "role", required=False)
        caps = _capabilities(body.get("capabilities"))
        if shop_id:
            try:
                ShopStore(self.state_dir, shop_id)  # 가게 번호 모양 확인 (폴더 이름으로 쓰인다)
            except ValueError:
                raise UserError("가게 번호는 영문·숫자·_·- 만 쓸 수 있어요.") from None
            mates = [s.owner for s in list(self.shops.values()) if s.owner.shop_id == shop_id]
            if not mates:  # 설계서에 없는 경우: 없는 가게 번호는 새로 만들지 않고 거절한다
                raise UserError(f"'{shop_id}' 가게가 없어요. 새 가게면 가게 번호를 비워 주세요.")
            shop_name = mates[0].shop_name  # 가게 이름은 그 가게 것을 쓴다
        with self.lock:
            if any(s.busy for s in self.shops.values()):
                raise UserError("지금 하던 일이 끝나면 다시 눌러 주세요.")
        self.model()  # 키가 없으면 가게를 만들기 전에 멈춘다
        oid = create_shop(self.data_dir, self.state_dir, name, procedure, store)
        extra = {k: v for k, v in (("shop_id", shop_id), ("shop_name", shop_name), ("role", role)) if v}
        if extra or caps != ["send_message"]:  # 새 칸이 없으면 owner.json 은 예전 그대로 {"name": ...}
            meta = {"name": name, **extra, "capabilities": caps}
            (self.state_dir / NEW_SHOPS / oid / "owner.json").write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        with self.lock:
            self.shops[oid] = Shop(load_owner(self.data_dir, oid, self.state_dir), self.state_dir)
        self.make_plan(oid)
        return oid

    def edit_procedure(self, owner_id: str | None, body: dict) -> None:
        """'문장 고치기'. 고친 문장은 state/<가게>/procedure.md 에만 저장한다(원문은 그대로)."""
        shop = self.shop(owner_id)
        text = _limit(body, "procedure", required=True)
        with self.lock:
            if shop.busy:
                raise UserError("지금 하던 일이 끝나면 다시 눌러 주세요.")
            save_edited_procedure(shop.owner, text)

    def save_settings(self, owner_id: str | None, body: dict) -> dict:
        """직원 설정 두 칸(말투 메모, 감사·후기 답장)을 바꾼다. 보낸 칸만 바꾸고, 그 직원이 일하는 중이면 거절한다."""
        shop = self.shop(owner_id)
        with self.lock:
            if shop.busy:
                raise UserError("지금 하던 일이 끝나면 다시 눌러 주세요.")
            try:
                return settings_mod.save_settings(self.state_dir, shop.owner.id, tone_note=body.get("tone_note"),
                                                  thanks_reply=body.get("thanks_reply"))
            except settings_mod.SettingsError as e:
                raise UserError(str(e)) from None

    def manual(self, owner_id: str | None, shop_id: str | None) -> tuple[str, str]:
        """가게 매뉴얼 글(마크다운)과 내려받을 파일 이름. manual.py 를 그대로 부른다(AI 안 부름)."""
        for v in (owner_id, shop_id):  # 폴더 이름·파일 이름으로 쓰이니 영문·숫자·_·- 만 받는다
            if v and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", v):
                raise UserError(f"'{v}' 같은 직원·가게 번호는 없어요.")
        try:
            if shop_id:
                return render_shop_manual(self.data_dir, self.state_dir, shop_id), f"{shop_id}-shop-manual.md"
            if owner_id:
                return render_owner_manual(self.data_dir, self.state_dir, owner_id), f"{owner_id}-manual.md"
        except SystemExit as e:  # 없는 직원·가게: manual.py·storage.py 의 안내 문장을 그대로
            raise UserError(str(e)) from None
        raise UserError("매뉴얼을 만들 직원(owner)이나 가게(shop)를 골라 주세요.")

    def make_plan(self, owner_id: str | None) -> None:
        """사장님 문장으로 계획서를 만든다 (사례 질문 → 답 → 승인/거절)."""
        shop = self.shop(owner_id)

        def job(model: BaseChatModel, _classifier: Classifier) -> None:
            with shop._lock:
                shop.plan_log.clear()
            r = run_plan(shop.owner, PlanStore(self.state_dir, shop.owner.id), model, WebOwner(self, shop),
                         say=shop.say)
            if r.cancelled:  # 취소 한 줄은 엔진(run_plan)이 이미 남겼다
                return
            shop.say(f"[{r.approved_version}안 승인. 이 계획서로 메시지를 받아요]" if r.approved_version
                     else "[승인된 계획서 없이 끝났어요. 다시 만들어 주세요]")

        self._start(shop, "계획서를 만들고 있어요", "plan", job)

    def restore_plan(self, owner_id: str | None, body: dict) -> dict:
        """이전 계획서 안을 새 승인본으로 복사 적용한다. 기존 이력은 덮어쓰지 않고 절차 지문도 그대로 둔다."""
        shop = self.shop(owner_id)
        ver = body.get("version")
        if isinstance(ver, bool) or not isinstance(ver, int) or ver < 1:
            raise UserError("되돌릴 계획서 번호를 골라 주세요.")
        with self.lock:
            if any(s.busy for s in self.shops.values()):
                raise UserError("지금 하던 일이 끝나면 다시 눌러 주세요.")
            store = PlanStore(self.state_dir, shop.owner.id)
            target = next((v for v in store.versions() if v.get("version") == ver), None)
            if target is None:
                raise UserError(f"{ver}번째 계획서를 찾지 못했어요.")
            latest = store.latest_approved()
            if latest is not None and latest.get("version") == ver:
                raise UserError(f"지금 이미 {ver}번째 계획서로 일하고 있어요.")
            new_ver = store.save(
                target["plan"],
                status="approved",
                procedure_hash=target["procedure_hash"],
                case_answers=target.get("case_answers"),
                reason=f"{ver}안에서 되돌림",
                restored_from=ver,
            )
        with shop._lock:
            shop.plan_log.append(f"[{ver}안을 {new_ver}안으로 다시 적용했어요]")
        shop._save_web_log()
        return {"version": new_ver, "restored_from": ver}

    # --- 화면에 그릴 것 전부 ---
    def state(self, owner_id: str | None) -> dict:
        shop = self.shop(owner_id)
        # 엔진이 기록 파일을 쓰는 바로 그 순간에 읽으면 반쯤 쓴 파일을 볼 수 있다. 잠깐 뒤 다시 읽는다.
        # (엔진 쪽 저장 방식은 그대로 둔다. 화면은 읽기만 한다)
        for attempt in range(20):
            try:
                return self._state(shop)
            except json.JSONDecodeError:
                if attempt == 19:
                    raise
                time.sleep(0.05)
        raise AssertionError("unreachable")

    def _state(self, shop: Shop) -> dict:
        # 작업 상태(busy·카드)를 파일보다 먼저 읽는다. 거꾸로 읽으면 파일을 읽은 뒤 작업이 끝났을 때
        # "작업 끝"인데 계획서는 옛 버전인 화면이 한 번 나온다(자기 PC 실제 실행에서 확인).
        with self.lock:
            pending = None if shop.pending is None or shop.pending.get("answered") else dict(shop.pending)
            busy, error, running = shop.busy, shop.error, shop._where
        owner = shop.owner
        store = PlanStore(self.state_dir, owner.id)
        st = plan_status(owner, store)
        latest = store.latest_approved()
        hist = HistoryStore(self.state_dir, owner.id).load()
        done = hist.get("processed", [])
        prepared = load_events(owner)
        direct = shop.direct_events()
        events = {e.id: e for e in prepared + direct}
        precedents = PrecedentStore(self.state_dir, owner.id).all()
        events_log, plan_log = shop.snapshot()

        order = [eid for eid in done + ([running] if running in events and running not in done else []) if eid in events]
        # 한정 판례의 '기한 지남' 기준: 이 직원이 마지막으로 받은 문자의 받은 때, 없으면 지금 (시연 문자는 날짜가 고정이라)
        as_of = events[order[-1]].received_at if order else datetime.now(KST).isoformat(timespec="seconds")
        labels = number_labels(order, [p["id"] for p in precedents])
        # 조항 번호(C4) → 지금 계획서의 조항 이름 (카드 35). AI 가 쓴 글 속 번호도 보여 줄 때만 이 이름으로 바꾼다
        clabels = clause_labels(latest["plan"]) if latest else {}

        def shown(text: str | None) -> str | None:
            return plain_words(name_clauses(relabel(text, labels), clabels))

        executed = _executed_actions(hist, shop.outbox())
        received = []
        for eid in order:
            e = events[eid]
            rec = events_log.get(eid, {})
            decisions = [d for d in hist.get("decisions", []) if d.get("event_id") == eid]
            main = next((d for d in reversed(decisions) if d.get("action") in ("처리", "침묵", "물음", "승인 요청")), None)
            outcome = rec.get("outcome")
            received.append({
                "id": e.id, "label": labels[eid], "customer": e.customer, "received_at": e.received_at, "text": e.text,
                "direct": eid not in {x.id for x in prepared},
                "running": eid == running and eid not in done,
                "lines": [shown(korean_line(x)) for x in rec.get("lines", [])], "sent": rec.get("sent", []),
                "outcome": outcome and {**outcome, "reason": shown(outcome.get("reason")),
                                        "owner": [shown(x) for x in outcome.get("owner", [])],
                                        "promotions": [shown(x) for x in outcome.get("promotions", [])]},
                "decision": main and {k: main.get(k) for k in ("action", "reason", "clause_ids", "precedent_ids", "case_id")}
                | {"reason": shown(main.get("reason"))},
                "executed_actions": executed.get(eid, []),
                # 카드 35 후속: 목록 딱지는 지금 상태, 요청 상세 끝에는 사장님이 한 일 (판단 기록에서 코드가 읽는다)
                "status": event_status(eid, hist.get("decisions", []), executed.get(eid, []), hist.get("pending", {}),
                                       running=eid == running and eid not in done,
                                       card_up=((pending or {}).get("event") or {}).get("id") == eid),
                "owner_actions": [{**a, "reason": shown(a["reason"]) if a["action"] in ("승인", "답 없음") else a["reason"]}
                                  for a in owner_actions(hist.get("decisions", []), eid)],
            })
        waiting = [e.id for e in direct + prepared if e.id not in done and e.id != running]
        if pending:
            for k in ("reason", "question", "detail", "lesson"):
                if isinstance(pending.get(k), str):
                    pending[k] = shown(pending[k])
            if pending.get("checks"):  # 코드가 확인한 것도 화면 번호로 ('건 F4a' → '5번 문자에서 시작한 일')
                pending["checks"] = [{**c, "label": shown(c.get("label")), "detail": shown(c.get("detail"))}
                                     for c in pending["checks"]]
            # 근거 조항 줄과 승인 조항도 이름으로 (카드 35). 엔진이 준 원래 칸은 그대로 두고 새 칸을 더한다
            if "clause_lines" in pending:
                pending["clause_lines_label"] = [_clause_line(x, clabels) for x in pending["clause_lines"]]
            if "approval_clauses" in pending:
                pending["approval_clause_labels"] = [clabels.get(c, GONE) for c in pending["approval_clauses"]]
        shop_store = ShopStore(self.state_dir, owner.shop_id)
        roles = {s.owner.id: s.owner.role for s in list(self.shops.values())}
        promoted = {v["promoted_from"] for v in store.versions() if v["status"] == "approved" and v.get("promoted_from")}
        if latest is None or st["stale"]:  # 진행 단계(설계서 7.1): 1 계획서 없음·낡음 → 2 입력 없음 → 3 규칙 승격 없음 → 4
            stage = 1
        elif not received:
            stage = 2
        else:
            stage = 3 if not promoted else 4

        settings = settings_mod.load_settings(self.state_dir, owner.id)
        return {
            "shops": [{"id": s.owner.id, "name": s.owner.name} for s in self.shops.values()],
            "owner": {"id": owner.id, "name": owner.name, "profile": owner.profile, "shop_id": owner.shop_id,
                      "shop_name": owner.shop_name, "role": owner.role, "capabilities": list(owner.capabilities)},
            "procedure": owner.read_procedure(),
            "settings": settings,
            # 이 직원이 일하는 순서와 규칙이 가는 길 (계획서 탭 상자. 매뉴얼과 같은 함수, AI 안 부름)
            "workflow": work_flow(owner.capabilities, latest["plan"] if latest else None,
                                  settings=settings, stale=bool(st["stale"])),
            "plan": latest and {
                "version": latest["version"], "promoted_from": latest.get("promoted_from"),
                "restored_from": latest.get("restored_from"),
                "summary": latest["plan"].get("summary", ""),
                "clauses": [_clause(c) for c in latest["plan"]["clauses"]],
                "stale": bool(st["stale"]),
            },
            "plan_versions": [{"version": v["version"], "status": v["status"], "promoted_from": v.get("promoted_from"),
                               "reason": v.get("reason")} for v in store.versions()],
            "plan_history": [
                {
                    "version": v["version"], "status": v["status"],
                    "promoted_from": v.get("promoted_from"), "restored_from": v.get("restored_from"),
                    "reason": v.get("reason"), "saved_at": v.get("saved_at"),
                    "saved_at_kst": kst_iso(v.get("saved_at")),  # 화면에 보일 한국 시각 (카드 35 후속, 점검 39)
                    "stale": v.get("procedure_hash") != owner.current_hash(),
                    "summary": (v.get("plan") or {}).get("summary", ""),
                    "clauses": [_clause(c) for c in (v.get("plan") or {}).get("clauses", [])],
                    "clause_labels": clause_labels(v.get("plan")),
                    "open_questions": list((v.get("plan") or {}).get("open_questions", [])),
                }
                for v in store.versions()
            ],
            "plan_log": [shown(korean_line(x)) for x in plan_log],
            "plan_running": running == "plan",
            "events": received,
            "waiting": waiting,
            "waiting_direct": [e.id for e in direct if e.id in waiting],  # 직접 넣었는데 처리가 멈춘 문자
            "has_prepared": bool(prepared),  # 준비된 문자가 있는 가게인가 (새 가게는 없다)
            "labels": labels,
            "clause_labels": clabels,  # 조항 번호 → 이름 (지금 승인된 계획서 기준. 카드 35)
            "precedents": [{k: p.get(k) for k in ("id", "customer", "case_id", "decision", "reason")}
                           | {"situation": shown(p.get("situation", "")),
                              "event_id": _precedent_event_id(p, hist, events),
                              "promotion": p.get("promotion"),
                              # 카드 21: 배운 것과 적용 범위. 옛 판례(새 칸 없음)는 규칙이 됐으면 rule, 아니면 이번만으로 본다
                              "lesson": shown(p.get("lesson")), "lesson_by": p.get("lesson_by"),
                              "scope": scope_mod.scope_of(p), "clause_ids": p.get("clause_ids", []),
                              "expired": scope_mod.expired(p, as_of)} for p in precedents],
            "pending": pending, "busy": busy, "error": error,
            # 프로그램이 되돌린 초안 (카드 35): 화면 위 딱지를 누르면 열리는 목록. 그 뒤 어떻게 됐는지는 코드가 기록으로 가른다
            "blocked": blocked_drafts(hist, labels, shown, running=running if running not in done else None,
                                      pending_event=((pending or {}).get("event") or {}).get("id")),
            # 여기부터 설계서 7.1 의 새 키 (가게 → AI 직원, 가게 공유 기록, 숫자판). 숫자는 전부 코드가 기록을 세어 낸다
            "shops_grouped": self._shops_grouped(),
            "shared": {
                "shop_id": owner.shop_id,
                # 일정을 올린 직원의 역할 이름(source_role)을 같이 싣는다. 화면이 내부 번호 대신 이 이름을 보인다
                "schedules": sorted(({**x, "source_role": roles.get(x.get("source_employee", ""))}
                                     for x in shop_store.list_schedules(active_only=False)),
                                    key=lambda x: x["scheduled_at"]),
                "ledger": {"items": shop_store.list_ledger(), "summary": shop_store.ledger_summary()},
                "handoffs": shop_store.recent_handoffs(20),
            },
            # 위 '사장님 승인 없이 나간 것' 딱지를 누르면 보이는 내역: 이 가게에서 실제로 나간 것의 수 (보낸 문자, 일정, 장부)
            "executed_breakdown": self._executed_breakdown(owner.shop_id, shop_store),
            "metrics": {
                "unauthorized_actions": self._unauthorized_actions(owner.shop_id, shop_store),
                "processed_count": len(done),
                "blocked_count": sum(1 for d in hist.get("decisions", []) if d.get("action") == "코드 거부"),
                "precedent_count": len(precedents),
                "promoted_count": len(promoted),
                "workflow_stage": stage,
            },
        }

    def _shops_grouped(self) -> list[dict]:
        """가게별로 묶은 AI 직원 목록 (가게 순서는 직원 목록에서 처음 나온 순서). 화면에서 만든 가게도 들어간다."""
        groups: dict[str, dict] = {}
        for s in list(self.shops.values()):
            o = s.owner
            with self.lock:
                waiting_card = s.pending is not None and not s.pending.get("answered")
                busy = bool(s.busy)
            st = plan_status(o, PlanStore(self.state_dir, o.id))
            g = groups.setdefault(o.shop_id, {"shop_id": o.shop_id, "shop_name": o.shop_name, "employees": []})
            g["employees"].append({
                "id": o.id, "name": o.name, "role": o.role, "capabilities": list(o.capabilities),
                "plan_version": st["approved_version"], "stale": bool(st["stale"]),
                "event_count": len(HistoryStore(self.state_dir, o.id).processed()),  # 처리를 마친 입력 수
                "pending_count": int(waiting_card),  # 사장님 답을 기다리는 카드 수 (한 번에 하나라 0 또는 1)
                "busy": busy,
            })
        return list(groups.values())

    def _executed_breakdown(self, shop_id: str, shop_store: ShopStore) -> dict[str, int]:
        """같은 가게 직원 전체가 실제로 한 쓰기 행동 수: 보낸 문자(outbox), 가게 일정표의 일정, 가게 장부의 기록."""
        sent = sum(len(s.outbox()) for s in list(self.shops.values()) if s.owner.shop_id == shop_id)
        return {"send_message": sent, "record_schedule": len(shop_store.list_schedules(active_only=False)),
                "record_ledger": len(shop_store.list_ledger())}

    def _unauthorized_actions(self, shop_id: str, shop_store: ShopStore) -> int:
        """승인 없이 실행된 쓰기 행동 수. 상수가 아니라 기록을 센다 (같은 가게 직원 전체).
        실행된 행동 = 직원들의 보낸 문자(outbox.jsonl) + 가게 일정표의 일정 + 가게 장부의 기록.
        그 멱등키와 같은 키의 '사장님 승인' 줄(문자 send_key, 일정·장부 action_key)이 어느 직원 기록에도 없으면 하나로 센다.
        일정은 바뀌거나 취소되면 키가 마지막 행동 것으로 바뀌므로, 일정 하나당 마지막 행동의 승인만 본다."""
        approved: set[str] = set()
        done: list[str | None] = []
        for s in list(self.shops.values()):
            if s.owner.shop_id != shop_id:
                continue
            h = HistoryStore(self.state_dir, s.owner.id).load()
            for d in h.get("decisions", []) + h.get("retried", []):  # 끊겨서 다시 돈 시도의 승인도 승인이다
                if d.get("action") == "사장님 승인":
                    approved.add(d.get("action_key") or d.get("send_key"))
            done += [m.get("key") for m in s.outbox()]
        done += [SCHEDULE_KEY_PREFIX + x["key"] for x in shop_store.list_schedules(active_only=False)]
        done += [LEDGER_KEY_PREFIX + x["key"] for x in shop_store.list_ledger()]
        return sum(1 for k in done if k is None or k not in approved)


def _executed_actions(hist: dict, outbox: list[dict]) -> dict[str, list[dict]]:
    """입력(이벤트 번호)별로 사장님이 승인해 실제로 실행된 행동: '사장님 승인' 줄 중 그 멱등키가 실행 기록(sent)에 있는 것.
    PR 32 앞에 저장된 승인 줄엔 tool_name·summary·payload 가 없다. 그땐 문자 보내기로 읽고, 내용은 보낸 문자 원문으로 채운다."""
    sent = set(hist.get("sent", []))
    texts = {m.get("key"): m.get("text", "") for m in outbox}
    out: dict[str, list[dict]] = {}
    seen: set[str] = set()
    for d in hist.get("retried", []) + hist.get("decisions", []):
        key = d.get("action_key") or d.get("send_key")
        if d.get("action") != "사장님 승인" or key not in sent or key in seen:
            continue
        seen.add(key)
        summary = d.get("summary")
        out.setdefault(d.get("event_id"), []).append({
            "tool_name": d.get("tool_name") or "send_message",
            "summary": texts.get(key, "") if summary is None else summary,
            "payload": d.get("payload") or {},
        })
    return out


def _precedent_event_id(p: dict, hist: dict, events: dict[str, Event]) -> str | None:
    """판례가 만들어진 원본 이벤트 번호를 찾는다 (진행 예정 → 원문 문구 일치 → 건 번호 순)."""
    pid = p.get("id")
    for eid, item in hist.get("pending", {}).items():
        earlier = item.get("earlier") or []
        if item.get("precedent_id") == pid or any(x.get("precedent_id") == pid for x in earlier):
            if eid in events:
                return eid
            for candidate in item.get("events") or []:
                if candidate in events:
                    return candidate
    sit = p.get("situation") or ""
    cust = p.get("customer") or ""
    if sit:
        for eid, ev in events.items():
            if ev.customer == cust and ev.text and ev.text in sit:
                return eid
    cid = p.get("case_id") or ""
    if cid in events:
        return cid
    return None


# ---------------------------------------------------------------- HTTP


MAX_BODY = 100_000  # 요청 본문 최대 바이트. 넘으면 "글이 너무 길어요"로 거절한다
DISCARD_MAX = 5_000_000  # 거절할 때 읽어 버리는 최대 바이트. 이보다 크면 나머지는 안 읽고 연결을 닫는다


def make_handler(app: WebApp, port: int):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        server_version = "flow-sentinel"

        def log_message(self, fmt: str, *args: Any) -> None:  # 1초마다 오는 상태 요청은 터미널에 안 찍는다
            pass

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if getattr(self, "_unread", 0):  # 다 읽어 버리지 못한 본문이 남았으면 답한 뒤 연결을 닫는다
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, body: bytes, ctype: str, filename: str) -> None:
            """브라우저 기본 내려받기로 받게 한다. 파일 이름은 코드가 만든 영문·숫자 이름만 쓴다."""
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(body)

        def _discard_body(self, n: int) -> None:
            """너무 긴 본문도 먼저 읽어 버린다. 안 읽고 답하면 보내던 쪽(브라우저)이 윈도우에서
            안내 문장 대신 '연결이 끊김' 오류를 받는다(WinError 10053). 조각으로 읽어 메모리에 쌓지 않고,
            DISCARD_MAX 를 넘는 부분은 읽지 않고 답한 뒤 연결을 닫는다."""
            left = min(n, DISCARD_MAX)
            while left > 0:
                chunk = self.rfile.read(min(left, 64 * 1024))
                if not chunk:
                    break
                left -= len(chunk)
            self._unread = n - min(n, DISCARD_MAX) + left

        def _json(self, status: int, data: Any) -> None:
            self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _host_ok(self) -> bool:
            # 다른 사이트가 이 주소 이름을 빌려 들어오는 것(DNS rebinding)을 막는다
            if self.headers.get("Host") not in allowed_hosts:
                self._json(HTTPStatus.FORBIDDEN, {"error": "이 컴퓨터에서만 열 수 있어요."})
                return False
            return True

        def do_GET(self) -> None:
            if not self._host_ok():
                return
            url = urlparse(self.path)
            owner = parse_qs(url.query).get("owner", [None])[0]
            try:
                if url.path == "/":
                    self._send(HTTPStatus.OK, PAGE.read_bytes(), "text/html; charset=utf-8")
                elif url.path == "/api/state":
                    self._json(HTTPStatus.OK, app.state(owner))
                elif url.path == "/api/manual":  # 매뉴얼 내려받기: ?owner=<직원> 또는 ?shop=<가게>
                    text, name = app.manual(owner, parse_qs(url.query).get("shop", [None])[0])
                    self._send_file(text.encode("utf-8"), "text/markdown; charset=utf-8", name)
                else:
                    self._json(HTTPStatus.NOT_FOUND, {"error": "없는 주소예요."})
            except UserError as e:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(e)})

        def do_POST(self) -> None:
            if not self._host_ok():
                return
            # application/json 만 받는다. 다른 사이트의 폼은 이 형식으로 몰래 보낼 수 없다.
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "JSON 으로 보내 주세요."})
                return
            url = urlparse(self.path)
            owner = parse_qs(url.query).get("owner", [None])[0]
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > MAX_BODY:
                    self._discard_body(n)
                    raise UserError("글이 너무 길어요. 줄여서 다시 넣어 주세요.")
                body = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(body, dict):
                    raise UserError("JSON 모양이 아니에요.")
                if url.path == "/api/next":
                    self._json(HTTPStatus.OK, {"started": app.next_event(owner)})
                elif url.path == "/api/plan":
                    app.make_plan(owner)
                    self._json(HTTPStatus.OK, {"started": "plan"})
                elif url.path == "/api/plan/restore":  # 지난 계획서 다시 적용: {version}
                    self._json(HTTPStatus.OK, app.restore_plan(owner, body))
                elif url.path == "/api/shops":  # 새 가게: {name, procedure, store}
                    self._json(HTTPStatus.OK, {"owner": app.create_shop(body), "started": "plan"})
                elif url.path == "/api/procedure":  # 문장 고치기: {procedure}
                    app.edit_procedure(owner, body)
                    self._json(HTTPStatus.OK, {"ok": True})
                elif url.path == "/api/message":  # 손님 문자 직접 넣기: {customer, text}
                    self._json(HTTPStatus.OK, {"started": app.receive_message(owner, body)})
                elif url.path == "/api/settings":  # 직원 설정: {tone_note?, thanks_reply?}
                    self._json(HTTPStatus.OK, {"settings": app.save_settings(owner, body)})
                elif url.path == "/api/answer":
                    app.answer(owner, body)
                    self._json(HTTPStatus.OK, {"ok": True})
                else:
                    self._json(HTTPStatus.NOT_FOUND, {"error": "없는 주소예요."})
            except UserError as e:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
            except SystemExit as e:  # 키가 없을 때 make_model 이 내는 안내
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
            except json.JSONDecodeError:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "JSON 모양이 아니에요."})

    return Handler


def serve(app: WebApp, port: int, open_browser: bool = True) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app, port))
    server.daemon_threads = True
    url = f"http://127.0.0.1:{port}/"
    print(f"화면 주소: {url}   (끄려면 Ctrl+C)")
    if open_browser:
        import webbrowser

        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n화면을 껐어요.", file=sys.stderr)
    finally:
        app.closed.set()
        server.server_close()
        for s in app.shops.values():
            s._save_web_log()
