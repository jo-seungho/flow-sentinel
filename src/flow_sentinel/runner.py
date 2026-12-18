"""이벤트 재생(`run`)과 사장님 승인 화면 (3단계).

꽃집 장면으로 보면
------------------
`run --owner flower` 를 치면 data/owners/flower/events/ 의 고객 메시지가 파일 이름 순서대로 하나씩 들어온다.
메시지마다 판단 에이전트(judge_agent.py)를 새로 만들어 돌린다. 이력·판례는 state/flower/ 파일에 남아서
다음 메시지가 그걸 읽는다.

AI가 고객에게 보내려고(send_message) 하면 deepagents 가 거기서 멈춘다(interrupt_on). 그 순간 이 파일이
- 먼저 코드 가드레일을 돌려 걸리는 초안은 사장님께 보여주지도 않고 돌려보내고,
- 통과한 초안만 승인 화면에 띄워 사장님 답을 받는다.

| 사장님 답 | 코드가 하는 일 | AI에게 돌려주는 말 |
|---|---|---|
| 승인 | 이 발송의 멱등키를 '사장님 승인'에 넣는다 → send_message 가 실제로 보낸다(모의: outbox.jsonl) | 승인 |
| 거절 | 사유를 판례(precedents.json)로 남긴다. 이번 메시지에선 더 못 보낸다 | 거절 + "다시 보내지 말고 끝내라" |
| 취소 | 사유를 판례로 남기고, 건 상태를 '취소'로 바꾼다(이후 그 건엔 못 보냄). 이번 메시지에선 더 못 보낸다 | 거절 + 취소 사유 |

일정 반영(record_schedule)·장부 기록(record_ledger)도 같은 길이다. 코드 검사 → 승인 화면 → 승인이면 실행, 거절·취소면 판례.
승인 화면의 '보낼 초안' 자리에는 코드가 도구 인자로 만든 한 줄(예: "일정 추가: 2026-12-15T15:00 · 민지 님 · 상담")이 뜬다.

deepagents 의 답은 승인/거절 두 가지뿐이라 '취소'는 거절에 취소 사유를 담아 넘긴다.
건이 끝났다는 기록은 AI 말에 맡기지 않고 여기 코드가 남긴다 (spikes/hitl/NOTES.md).

AI가 '물음'으로 끝내면(계획서에 없는 상황이라 지어내지 않고 멈춤) 사장님께 그 물음을 보여주고 답을 받는다.
답하면 그 답이 판례(decision '답')로 남아 다음 메시지부터 근거가 된다. 답하지 않으면(나중에 볼게요) 기록만 남는다.
답하면 AI가 그 답(판례)을 근거로 같은 문자를 한 번 더 판단해 손님 답장 초안을 쓴다. 초안은 다른 발송과 똑같이
승인 화면을 거친다. 다시 판단해도 물음이면 더 묻지 않고 진행 예정에 남긴다(끝없이 묻지 않게, 다시 판단은 한 번).
사장님 답이 "답장하지 마"라는 뜻이면 AI가 침묵을 고르고 그 답 판례를 근거로 댄다.

사장님 화면에 뜨는 카드 순서(물음에 답한 경우):
    물음 카드 → (답) → "규칙으로 넣을까요?" → 이어 쓴 초안의 승인 카드 → (규칙으로 '네'였으면) 새 계획서 안 카드
"규칙으로?"를 초안보다 먼저 묻는 까닭: 방금 적은 답에 대한 물음이라 그 답이 화면에 남아 있을 때 묻는 게 덜 헷갈리고,
거절·취소 때와 같은 순서(사유를 적자마자 "규칙으로?")다. 새 계획서는 메시지 처리가 다 끝난 뒤에 만들어서,
이어 쓰는 초안은 지금 계획서와 방금 받은 답으로 판단한다.

거절·취소·답으로 판례가 생기면 바로 이어서 "이번 판례를 규칙으로 반영해서 새 계획서를 만들까요?"를 묻는다.
'네'면 그 메시지 처리가 끝난 뒤 promote.py 가 새 계획서 안을 만들고, 사장님이 그 안을 고를지 정한다.
다음 메시지부터는 (골랐으면) 새 계획서로 판단한다.

사장님 창구에 ask_scope 가 있으면(터미널·답 파일·화면) 그 물음을 "어디까지 적용할까요?"로 넓혀 묻는다 (scope.py).
작은 AI 가 쓴 '배운 것' 한 줄을 보여주고, 이번만(기본) / 한정(대상·기한) / 앞으로 계속(규칙으로) 중 고르게 한다.
앞으로 계속이면 위의 '네'와 같은 길(promote.py)을 탄다. ask_scope 가 없는 창구(평가의 대역 등)는 예전처럼 네/아니요로
묻고 네 → 앞으로 계속, 아니요 → 이번만으로 적는다.
"""

from __future__ import annotations

import json
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from langchain_core.language_models import BaseChatModel
from langgraph.types import Command

from . import guardrails
from . import scope as scope_mod
from .history import HistoryStore
from .judge_agent import (
    WRITE_TOOLS,
    Classifier,
    Event,
    JudgeSession,
    add_pending_for,
    build_judge_agent,
    continue_message,
    kickoff_message,
    load_events,
    new_session,
)
from .promote import PromotionResult, PromotionView, promote_precedent, render_promotion
from .storage import Owner

SAY = Callable[[str], None]
INPUT = Callable[[str], str]

# 사장님 답: approve(승인) / reject(거절) / cancel(취소) / hold(답 파일에 답이 없어 보류)
DECISIONS = ("approve", "reject", "cancel")
LABEL = {"approve": "승인", "reject": "거절", "cancel": "취소", "hold": "보류"}
# 사장님이 승인했지만 같은 묶음의 다른 카드에서 건을 취소해 실행하지 않은 일. 판단 기록 action 칸에 코드가 적는다.
NOT_RUN_FOR_CANCEL = "건 취소로 실행 안 함"


# ---------------------------------------------------------------- 승인 화면


@dataclass
class SendRequest:
    """승인 화면 한 장에 보여줄 것. 숫자·승인 필요 여부는 전부 코드가 채운다."""

    event: Event
    case_id: str
    version: int
    text: str
    clause_lines: list[str]  # "C4. 당일 취소 → ..."
    approval_clauses: list[str]  # 인용 조항 중 계획서가 '사장님 승인'으로 정한 것 (코드 계산)
    action: str  # AI 판단: 처리 / 승인 요청
    reason: str
    precedents: list[dict]  # AI가 근거로 댄 판례
    # 사장님이 AI 물음에 답한 뒤 AI가 이어 쓴 초안이면 그 답 {"precedent_id", "answer"}, 아니면 None.
    # 답 파일 대역은 이걸 보고 questions.<이벤트>.then 에서 답을 꺼낸다. 화면(web.py)과 터미널 직접 입력은 쓰지 않는다.
    owner_answer: dict | None = None
    # 어떤 쓰기 도구의 승인 화면인가. 문자가 아니면 text 는 보낼 초안 대신 코드가 만든 사람용 한 줄이다.
    tool_name: str = "send_message"  # send_message | record_schedule | record_ledger
    payload: dict[str, Any] = field(default_factory=dict)  # 도구 인자 원본 (화면에서 칸별로 보여줄 때)
    # 코드가 확인한 것: 이 화면을 띄우기 전에 코드가 실제로 돌려서 통과한 검사만 [{"label", "detail"}] (카드 23).
    # AI 가 쓴 글은 여기 없다. 맨 끝은 '문장 표현과 말투는 코드가 확인하지 않아요' 고정 한 줄.
    checks: list[dict] = field(default_factory=list)


def render_request(req: SendRequest) -> str:
    lines = [
        "",
        f"┌─ 승인 화면 · {req.event.id} · {req.event.customer} · 건 {req.case_id}(v{req.version})",
        f"│ 고객 메시지: {req.event.text}",
        f"│ AI 판단: {req.action} ({req.reason})",
    ]
    for cl in req.clause_lines:
        lines.append(f"│ 근거 조항: {cl}")
    for p in req.precedents:
        lines.append(f"│ 근거 판례: {p['id']} {p['customer']} · 사장님 {p['decision']}: {p['reason']}")
    send = req.tool_name == "send_message"
    why = "밖으로 나가는 문자라" if send else "가게 기록을 바꾸는 일이라"
    need = ", ".join(req.approval_clauses) if req.approval_clauses else f"없음(그래도 {why} 확인받음)"
    lines.append(f"│ 계획서상 사장님 승인 조항: {need}")
    lines.append("│ " + {"record_schedule": "스케줄 반영 내용:", "record_ledger": "장부 기록 내용:"}.get(req.tool_name, "보낼 초안:"))
    lines += [f"│   {t}" for t in req.text.splitlines() or [""]]
    if req.checks:
        lines.append("│ 코드가 확인한 것:")
        lines += [f"│   · {c['label']}: {c['detail']}" for c in req.checks]
    if send:
        lines.append("└─ [y] 승인(보낸다)  [n] 거절(안 보내고 사유를 판례로)  [c] 취소(이 건을 끝낸다)")
    else:
        lines.append("└─ [y] 승인(반영한다)  [n] 거절(하지 않고 사유를 판례로)  [c] 취소(이 건을 끝낸다)")
    return "\n".join(lines)


@dataclass
class QuestionRequest:
    """AI가 '물음'으로 끝낸 메시지 하나. 사장님께 보여주고 답을 받는다."""

    event: Event
    case_id: str | None
    question: str  # 사장님께 묻는 한 줄 (AI가 record_decision 의 question 에 쓴 것. 없으면 이유 전체)
    clause_lines: list[str]
    precedents: list[dict]
    detail: str = ""  # 자세한 사정(이유). 화면에선 접어서 보여준다
    pending_id: str | None = None  # 진행 예정 번호 (사장님 답을 기다리는 칸)


def render_question(q: QuestionRequest) -> str:
    lines = ["", f"┌─ AI가 여쭤봐요 · {q.event.id} · {q.event.customer}" + (f" · 건 {q.case_id}" if q.case_id else ""),
             f"│ 고객 메시지: {q.event.text}", f"│ AI 물음: {q.question}"]
    if q.detail:
        lines.append(f"│ 사정: {q.detail}")
    lines += [f"│ 근거 조항: {cl}" for cl in q.clause_lines]
    lines += [f"│ 근거 판례: {p['id']} {p['customer']} · 사장님 {p['decision']}: {p['reason']}" for p in q.precedents]
    lines.append("└─ 어떻게 할지 적어 주시면 판례로 남아 다음 판단 근거가 돼요. (그냥 Enter 면 나중에 볼게요)")
    return "\n".join(lines)


PROMOTE_QUESTION = "이번 판례({pid})를 규칙으로 반영해서 새 계획서를 만들까요?"
SCOPE_QUESTION = "어디까지 적용할까요?"
# 사장님 결정 낱말 옆에 붙이는 짧은 풀이 (화면·터미널 공통)
DECISION_GLOSS = {"거절": "이 초안은 보내지 않음", "취소": "이 건을 끝냄", "답": "AI 물음에 답함"}


@dataclass
class ScopeQuestion:
    """판례를 만든 직후 '어디까지 적용할까요?' 한 장. 선택지·날짜는 코드가, 배운 것 한 줄과 짐작은 작은 AI 가 채운다."""

    event: Event
    precedent: dict
    request: SendRequest | QuestionRequest
    attempt: str  # AI가 하려던 일: 보낼 초안, 일정·장부의 사람용 한 줄, 또는 AI 물음
    options: dict  # scope.scope_options: 고를 것과 코드가 계산한 날짜
    # 배운 것 AI 를 부르는 함수. lesson·note·suggested 를 처음 읽을 때 한 번만 부른다.
    # 창구가 이 한 장을 보여주지 않고 옛 네/아니요로 넘기면(옛 답 파일) AI 를 아예 부르지 않는다.
    suggest: Callable[[], dict] = field(default=lambda: {"lesson": None, "until_guess": "unknown",
                                                         "who_guess": "unknown", "note": ""}, repr=False)
    _sug: dict | None = field(default=None, init=False, repr=False)

    def _got(self) -> dict:
        if self._sug is None:
            self._sug = self.suggest()
        return self._sug

    @property
    def asked_ai(self) -> bool:
        """배운 것 AI 를 불렀나 (창구가 이 한 장의 내용을 읽었나)."""
        return self._sug is not None

    @property
    def lesson(self) -> str | None:
        """AI가 이해한 것. None 이면 못 썼거나(실패·숫자 불일치) 쓰는 AI 가 없다."""
        return self._got()["lesson"]

    @property
    def note(self) -> str:
        """lesson 이 없는 까닭."""
        return self._got()["note"]

    @property
    def suggested(self) -> dict:
        """AI 짐작 (화면에 '추천'으로만)."""
        return scope_mod.suggested_scope(self._got(), self.options)


def _gloss(decision: str, attempt_is_send: bool = True) -> str:
    g = DECISION_GLOSS.get(decision, "")
    if decision == "거절" and not attempt_is_send:
        g = "이 일은 하지 않음"
    return f"{decision}({g})" if g else decision


def render_scope(q: ScopeQuestion) -> str:
    p, o, sg = q.precedent, q.options, q.suggested
    send = getattr(q.request, "tool_name", "send_message") == "send_message"
    until = {u["value"]: u["label"] for u in o["until"]}
    lines = [
        "",
        f"┌─ {SCOPE_QUESTION} · 판례 {p['id']} · {p['customer']}",
        f"│ AI가 하려던 일: {q.attempt}",
        f"│ 사장님 {_gloss(p['decision'], send)}: {p['reason']}",
        f"│ AI가 이해한 것: {q.lesson}" if q.lesson else f"│ AI가 이해한 것: (없음 · {q.note or '쓰지 못했어요'})",
        "│ [1] 이번만 (기본) · 이 일에만 적용해요",
        f"│ [2] 한정 · 대상({o['who'][0]['label']} / 모든 손님)과 기한({until['this_week']} / {until['this_month']} / 기한 없음 / 날짜 직접)을 골라요",
        f"│ [3] 앞으로 계속 · \"{PROMOTE_QUESTION.format(pid=p['id'])}\"에 '네'와 같아요(새 계획서 안을 보여드려요)",
    ]
    if sg.get("kind") or sg.get("who") or sg.get("until"):
        bits = [x for x in (dict(customer=o["who"][0]["label"], everyone="모든 손님").get(sg.get("who") or ""),
                            until.get(sg.get("until") or "")) if x]
        lines.append(f"└─ AI 추천: {' · '.join(bits) or '없음'} (고르는 건 사장님이에요)")
    else:
        lines.append("└─ AI 추천: 없음 (고르는 건 사장님이에요)")
    return "\n".join(lines)


class Approver(Protocol):
    def decide(self, req: SendRequest) -> tuple[str, str]: ...  # (approve|reject|cancel|hold, 사유)

    # 아래 둘은 판례를 규칙으로 올릴 때만 쓴다. 없는 사장님 대역(평가용 등)은 '아니요'로 본다.
    def ask_promote(self, req: SendRequest, precedent_id: str) -> bool: ...

    def review_promotion(self, view: PromotionView) -> str: ...  # approve | reject | hold

    # AI가 '물음'으로 끝냈을 때 사장님 답(없으면 None = 나중에 볼게요). 없는 사장님 대역은 묻지 않는다.
    def answer_question(self, q: QuestionRequest) -> str | None: ...

    # 판례를 만든 직후 "어디까지 적용할까요?". {"kind", "who", "until", "lesson"} 또는 None(= ask_promote 네/아니요로 묻기).
    # 없는 사장님 대역은 ask_promote 로 묻는다.
    def ask_scope(self, q: ScopeQuestion) -> dict | None: ...


class InteractiveApprover:
    """터미널에서 사장님(사람)이 직접 누른다. 영상의 '거절' 장면은 이쪽."""

    def __init__(self, ask: INPUT = input, say: SAY = print):
        self.ask = ask
        self.say = say

    def decide(self, req: SendRequest) -> tuple[str, str]:
        self.say(render_request(req))
        while True:
            d = self.ask("어떻게 할까요? [y 승인 / n 거절 / c 취소] > ").strip().lower()
            if d in ("y", "yes", "승인", "ㅇ"):
                return "approve", ""
            if d in ("n", "no", "거절", "ㄴ"):
                return "reject", self._reason("보내지 않는 이유를 적어 주세요. 고객에게 보낼 문장이 아니라 이유예요. 다음 건의 판례가 돼요 (예: 단골이라 이번만 반액 환불)> ")
            if d in ("c", "cancel", "취소", "ㅊ"):
                return "cancel", self._reason("이 건을 끝내는 이유를 적어 주세요 (예: 그 주는 휴강이라 보강 안 잡음)> ")

    def _reason(self, prompt: str) -> str:
        r = ""
        while not r.strip():
            r = self.ask(prompt)
        return r.strip()

    def answer_question(self, q: QuestionRequest) -> str | None:
        self.say(render_question(q))
        a = self.ask("사장님 답 (Enter 면 나중에)> ").strip()
        return a or None

    def ask_promote(self, req: SendRequest | QuestionRequest, precedent_id: str) -> bool:
        self.say("\n" + PROMOTE_QUESTION.format(pid=precedent_id))
        self.say("  [y] 네, 앞으로도 이렇게 해요 (새 계획서 안을 만들어 보여드려요)")
        self.say("  [n] 아니요, 이번 한 번만이에요 (판례로만 남아요)")
        while True:
            d = self.ask("어떻게 할까요? [y 네 / n 아니요] > ").strip().lower()
            if d in ("y", "yes", "네", "예", "ㅇ"):
                return True
            if d in ("n", "no", "아니요", "아니오", "ㄴ"):
                return False

    def review_promotion(self, view: PromotionView) -> str:
        self.say(render_promotion(view))
        while True:
            d = self.ask("이 안을 새 계획서로 쓸까요? [y 네 / n 아니요] > ").strip().lower()
            if d in ("y", "yes", "네", "예", "ㅇ"):
                return "approve"
            if d in ("n", "no", "아니요", "아니오", "ㄴ"):
                return "reject"

    def _pick(self, prompt: str, choices: dict[str, str], alias: dict[str, str] | None = None) -> str:
        """고른 값. alias(옛 대답)로 답했으면 값 앞에 '#'를 붙여 돌려준다."""
        while True:
            d = self.ask(prompt).strip()
            if d in choices:
                return choices[d]
            if alias and d.lower() in alias:
                return "#" + alias[d.lower()]

    def ask_scope(self, q: ScopeQuestion) -> dict:
        """번호로 고른다: 1 이번만(Enter) / 2 한정 → 대상 → 기한 / 3 앞으로 계속. 끝에 배운 것을 고쳐 쓸 수 있다."""
        self.say(render_scope(q))
        old = {**dict.fromkeys(("y", "yes", "네", "예", "ㅇ"), "rule"), **dict.fromkeys(("n", "no", "아니요", "아니오", "ㄴ"), "once")}
        kind = self._pick("번호를 골라 주세요 [1 이번만 / 2 한정 / 3 앞으로 계속] (Enter 면 1, 예전처럼 y 네 / n 아니요도 돼요) > ",
                          {"": "once", "1": "once", "2": "limited", "3": "rule"},
                          alias=old)
        if kind.startswith("#"):  # 옛 대답(y/n): 네 → 앞으로 계속, 아니요 → 이번만. 배운 것 고치기는 묻지 않는다
            return {"kind": kind[1:], "lesson": None}
        got: dict[str, Any] = {"kind": kind}
        if kind == "limited":
            o = q.options
            got["who"] = self._pick(f"대상은요? [1 {o['who'][0]['label']} / 2 모든 손님] > ", {"1": "customer", "2": "everyone"})
            labels = " / ".join(f"{i} {u['label']}" for i, u in enumerate(o["until"], 1))
            until = self._pick(f"기한은요? [{labels}] > ", {str(i): u["value"] for i, u in enumerate(o["until"], 1)})
            while until == "date":
                typed = self.ask(f"날짜를 YYYY-MM-DD 로 적어 주세요 ({o['received_date']} 이후) > ").strip()
                try:
                    scope_mod.normalize_scope({**got, "until": typed}, o["received_date"])
                    until = typed
                except scope_mod.ScopeError as e:
                    self.say(f"  {e}")
            got["until"] = until
        if q.lesson:
            edited = self.ask("AI가 이해한 것을 고칠까요? (Enter 면 그대로, 새 문장을 적으면 바꿔요) > ").strip()
        else:
            edited = self.ask("배운 것을 한 줄로 적어 주세요 (Enter 면 비워 둬요) > ").strip()
        got["lesson"] = edited or None
        return got


class ScriptedApprover:
    """answers.run.json 으로 답한다(사람 없이 재현). --ask 로 고른 이벤트만 사람에게 묻는다.

    파일 모양:
        {"approvals": {"F1": [{"decision": "approve"}],
                       "F4": [{"decision": "reject", "message": "단골이라 이번만 반액", "promote": false}],
                       "F6": [{"decision": "reject", "message": "확정 문자는 내가 보고", "promote": true,
                               "promote_review": "approve"}]}}
    한 메시지에서 여러 번 보내려 하면 목록에서 순서대로 꺼낸다. 답이 없는 발송은 보내지 않고 '보류'로
    기록한다(판례는 안 남긴다. 사람이 판정한 게 아니니까).

    거절·취소엔 "규칙으로 넣을까요?" 답(promote: true/false)을 같이 적는다. 없으면 '아니요'.
    promote 가 true 면 새 계획서 안을 쓸지(promote_review: approve/reject)도 적는다. 없으면 '보류'(안 바꿈).

    AI가 '물음'으로 끝낸 메시지의 사장님 답은 questions 에 적는다. 없으면 답하지 않은 것(기록만, 판례 없음).
        {"questions": {"F4": {"answer": "수진 님은 단골이라 반액 환불해줘", "promote": false,
                              "then": [{"decision": "approve"}]}}}
    사장님이 답하면 AI가 그 답으로 같은 문자를 한 번 더 판단해 초안을 쓸 수 있다. 그 '답한 뒤 이어 쓴 초안'의 답은
    then 에만 적는다(모양은 approvals 의 한 칸과 같다). approvals 는 AI가 묻지 않고 바로 보내려 한 초안에만 쓴다.
    AI가 어느 길로 갈지는 정해 줄 수 없어서 두 길을 다 적어 두는데, 섞어 꺼내면 "사장님이 시킨 대로 쓴 초안을
    같은 말로 거절한" 기록이 생기기 때문이다. then 이 없거나 다 썼으면 보류.
    이 대역은 초안을 읽지 않는다. 그래서 then 은 '그 답대로 이어 쓴 초안'에만 쓴다. 초안이 사장님 답 판례를 근거로
    대지 않았거나, 끊긴 뒤 재개했는데 그때 받은 답이 지금 파일의 answer 와 다르면 then 을 쓰지 않고 보류한다.
    """

    def __init__(self, data: dict, ask_ids: set[str] | None = None,
                 interactive: InteractiveApprover | None = None, say: SAY = print):
        self.approvals = {k: list(v) for k, v in data.get("approvals", {}).items()}
        self.questions: dict[str, dict] = dict(data.get("questions", {}))
        self.ask_ids = ask_ids or set()
        self.interactive = interactive
        self.say = say
        self.last: dict[str, dict] = {}  # 이벤트별로 마지막에 꺼낸 발송 답 (거절·취소 판례의 규칙 반영 답을 여기서 읽는다)
        # 판례별로 '규칙으로?'를 물을 때 쓴 답. 한 메시지에서 물음 답과 이어 쓴 초안 거절로 판례가 둘 생길 수 있어서
        # 새 계획서 안을 쓸지(promote_review)는 이벤트가 아니라 판례로 찾는다.
        self.promote_src: dict[str, dict] = {}
        for eid, answers in self.approvals.items():
            _check_send_answers(eid, answers)
        for eid, q in self.questions.items():
            if not isinstance(q, dict) or not str(q.get("answer", "")).strip():
                raise SystemExit(f"answers 파일 questions.{eid}: answer(사장님 답)를 적어요")
            if "promote" in q and not isinstance(q["promote"], bool):
                raise SystemExit(f"answers 파일 questions.{eid}: promote 는 true / false 로 적어요")
            _check_scope_fields(f"questions.{eid}", q)
            if "promote_review" in q and (not _wants_rule(q) or q["promote_review"] not in ("approve", "reject")):
                raise SystemExit(f"answers 파일 questions.{eid}: promote_review 는 promote 가 true(또는 scope.kind 가 rule)일 때만, approve / reject 로 적어요")
            if "then" in q:
                if not isinstance(q["then"], list):
                    raise SystemExit(f"answers 파일 questions.{eid}.then: approvals 처럼 [{{\"decision\": ...}}] 목록으로 적어요")
                _check_send_answers(f"questions.{eid}.then", q["then"])
        # 답한 뒤 이어 쓴 초안의 답 (꺼내 쓰면 줄어든다. questions 원본은 그대로 둔다)
        self.thens = {eid: list(q.get("then", [])) for eid, q in self.questions.items()}

    @classmethod
    def from_file(cls, path: Path, **kw) -> ScriptedApprover:
        return cls(json.loads(Path(path).read_text(encoding="utf-8")), **kw)

    def decide(self, req: SendRequest) -> tuple[str, str]:
        if req.event.id in self.ask_ids:
            if self.interactive is None:
                raise SystemExit("--ask 는 터미널에서 직접 실행할 때만 쓸 수 있어요.")
            return self.interactive.decide(req)
        # 물음에 답한 뒤 이어 쓴 초안은 questions.<이벤트>.then 에서만, 바로 보내려 한 초안은 approvals 에서만 꺼낸다
        ans = req.owner_answer
        queue = (self.thens if ans else self.approvals).get(req.event.id, [])
        self.say(render_request(req))
        if not queue:
            where = f"questions.{req.event.id}.then 에 이어 쓴 초안" if ans else "이 발송"
            self.say(f"→ 보류: 답 파일에 {where}에 대한 답이 없어서 보내지 않았어요")
            return "hold", "답 파일에 답이 없음"
        if ans:
            why = self._then_mismatch(req, ans)
            if why:
                self.say(f"→ 보류: {why}. then 은 사장님 답대로 이어 쓴 초안에만 써요")
                return "hold", why
        a = queue.pop(0)
        self.last[req.event.id] = a
        msg = a.get("message", "")
        self.say(f"→ {LABEL[a['decision']]}{': ' + msg if msg else ''}  (파일 답)")
        return a["decision"], msg

    def _then_mismatch(self, req: SendRequest, ans: dict) -> str:
        """then 을 쓰면 안 되는 까닭. 쓸 수 있으면 빈 글자."""
        file_answer = str(self.questions.get(req.event.id, {}).get("answer", "")).strip()
        if str(ans.get("answer", "")).strip() != file_answer:
            # 끊기기 전에 받은 답(이력)이 지금 파일의 답과 다르다. 지금 파일의 then 은 다른 답을 두고 적은 것이다.
            return f"이번 사장님 답(판례 {ans.get('precedent_id')})이 답 파일 questions.{req.event.id}.answer 와 달라요"
        if ans.get("precedent_id") not in {p.get("id") for p in req.precedents}:
            # AI가 사장님 답을 근거로 대지 않고 쓴 초안이다. 답과 반대 내용일 수 있어 파일 답으로 승인하지 않는다.
            return f"이어 쓴 초안이 사장님 답 판례 {ans.get('precedent_id')}를 근거로 대지 않았어요"
        return ""

    def answer_question(self, q: QuestionRequest) -> str | None:
        if q.event.id in self.ask_ids and self.interactive is not None:
            return self.interactive.answer_question(q)
        self.say(render_question(q))
        a = self.questions.get(q.event.id)
        if not a:
            self.say("→ 답 파일에 이 물음의 답이 없어서 기록만 남겨요")
            return None
        self.say(f"→ 사장님 답: {a['answer']}  (파일 답)")
        return str(a["answer"]).strip()

    def ask_promote(self, req: SendRequest | QuestionRequest, precedent_id: str) -> bool:
        if req.event.id in self.ask_ids and self.interactive is not None:
            return self.interactive.ask_promote(req, precedent_id)
        # 물음 답 판례는 questions 에서 읽는다(재개 때는 답을 다시 묻지 않아 last 가 비어 있다). 발송 판례는 방금 꺼낸 답에서.
        src = self.questions.get(req.event.id) if isinstance(req, QuestionRequest) else self.last.get(req.event.id)
        self.promote_src[precedent_id] = src or {}
        yes = bool(self.promote_src[precedent_id].get("promote", False))
        self.say(f"{PROMOTE_QUESTION.format(pid=precedent_id)} → {'네' if yes else '아니요'}  (파일 답)")
        return yes

    def ask_scope(self, q: ScopeQuestion) -> dict | None:
        """답 파일에 scope 나 lesson 을 적은 판례만 새 물음으로 답한다. 옛 답 파일(promote 만)은 None 을 돌려
        지금처럼 '규칙으로 넣을까요? 네/아니요'(ask_promote)로 묻게 한다. 이때 q 를 읽지 않으니 배운 것 AI 도 안 부른다.
        --ask 로 고른 메시지는 터미널의 '어디까지 적용할까요?'로 사람이 직접 답한다."""
        if q.event.id in self.ask_ids and self.interactive is not None:
            # --ask 로 고른 메시지는 사람이 터미널에서 "어디까지 적용할까요?"에 답한다.
            # 새 계획서 안을 쓸지(promote_review)도 사람이 고르므로 파일 답(promote_src)은 쓰지 않는다.
            return self.interactive.ask_scope(q)
        src = (self.questions.get(q.event.id) if isinstance(q.request, QuestionRequest)
               else self.last.get(q.event.id)) or {}
        if "scope" not in src and "lesson" not in src:
            return None
        self.promote_src[q.precedent["id"]] = src
        sc = src.get("scope") or {"kind": "rule" if src.get("promote") else "once"}
        try:
            got = scope_mod.normalize_scope(sc, q.event.received_at)
        except scope_mod.ScopeError as e:
            raise SystemExit(f"answers 파일 {q.event.id}: {e}") from None
        self.say(render_scope(q))
        self.say(f"{SCOPE_QUESTION} → {scope_mod.describe(got, q.precedent['customer'])}  (파일 답)")
        if src.get("lesson"):
            self.say(f"→ 배운 것(사장님이 고쳐 씀): {src['lesson']}  (파일 답)")
        return {**got, "lesson": src.get("lesson")}

    def review_promotion(self, view: PromotionView) -> str:
        if view.event_id in self.ask_ids and self.interactive is not None:
            return self.interactive.review_promotion(view)
        self.say(render_promotion(view))
        # 판례 번호로 찾는다. 이벤트의 마지막 답으로 대신하지 않는다(재개 때 다른 판례의 답을 빌려 쓰게 된다).
        src = self.promote_src.get(view.precedent.get("id", ""))
        if src is None and view.precedent.get("decision") == "답":
            src = self.questions.get(view.event_id)  # 재개 때 '규칙으로?'를 다시 묻지 않은 물음 답 판례
        answer = (src or {}).get("promote_review")
        if answer is None:
            self.say("→ 보류: 답 파일에 promote_review 가 없어서 계획서를 바꾸지 않았어요")
            return "hold"
        self.say(f"→ {'새 계획서로' if answer == 'approve' else '지금 계획서 그대로'}  (파일 답)")
        return answer


def _check_send_answers(where: str, answers: list) -> None:
    """발송 답 목록(approvals 의 한 칸, questions 의 then) 모양 검사. 틀리면 한 줄 안내로 멈춘다."""
    for a in answers:
        if not isinstance(a, dict) or a.get("decision") not in DECISIONS:
            raise SystemExit(f"answers 파일 {where}: decision 은 approve / reject / cancel 중 하나여야 해요")
        if "message" in a and not isinstance(a["message"], str):
            raise SystemExit(f"answers 파일 {where}: message(사유)는 글자로 적어요")
        if a["decision"] != "approve" and not a.get("message", "").strip():
            raise SystemExit(f"answers 파일 {where}: 거절·취소엔 message(사유)가 필요해요")
        if "promote" in a and (not isinstance(a["promote"], bool) or a["decision"] == "approve"):
            raise SystemExit(f"answers 파일 {where}: promote 는 거절·취소에만, true / false 로 적어요")
        if ("scope" in a or "lesson" in a) and a["decision"] == "approve":
            raise SystemExit(f"answers 파일 {where}: scope·lesson 은 거절·취소에만 적어요")
        _check_scope_fields(where, a)
        if "promote_review" in a and (not _wants_rule(a) or a["promote_review"] not in ("approve", "reject")):
            raise SystemExit(f"answers 파일 {where}: promote_review 는 promote 가 true(또는 scope.kind 가 rule)일 때만, approve / reject 로 적어요")


def _wants_rule(a: dict) -> bool:
    """답 한 칸이 '앞으로 계속(규칙으로)'을 골랐나: promote true 또는 scope.kind rule."""
    return a.get("promote") is True or (isinstance(a.get("scope"), dict) and a["scope"].get("kind") == "rule")


def _check_scope_fields(where: str, a: dict) -> None:
    """새 칸 scope(적용 범위)·lesson(사장님이 고쳐 쓴 배운 것) 모양, 그리고 promote 와 어긋나지 않는지."""
    if "scope" in a:
        try:
            scope_mod.check_shape(a["scope"])
        except scope_mod.ScopeError as e:
            raise SystemExit(f"answers 파일 {where}: {e}") from None
        if "promote" in a and isinstance(a["promote"], bool) and a["promote"] != (a["scope"]["kind"] == "rule"):
            raise SystemExit(f"answers 파일 {where}: promote 와 scope.kind 가 어긋나요. promote 가 true 면 scope.kind 는 rule, "
                             "false 면 once / limited 로 적어요")
    if "lesson" in a and (not isinstance(a["lesson"], str) or not a["lesson"].strip()):
        raise SystemExit(f"answers 파일 {where}: lesson(배운 것)은 비지 않은 글자로 적어요")


def make_approver(answers: Path | None, ask_ids: list[str], say: SAY = print) -> Approver:
    interactive = InteractiveApprover(say=say) if sys.stdin.isatty() else None
    if answers is None:
        if interactive is None:
            raise SystemExit("터미널이 아니면 --answers 파일이 필요해요.")
        return interactive
    if ask_ids and interactive is None:
        raise SystemExit("--ask 는 터미널에서 직접 실행할 때만 쓸 수 있어요.")
    return ScriptedApprover.from_file(answers, ask_ids=set(ask_ids), interactive=interactive, say=say)


# ---------------------------------------------------------------- 메시지 한 통


@dataclass
class EventOutcome:
    event_id: str
    action: str  # 처리 / 침묵 / 물음 / 승인 요청
    reason: str
    case_id: str | None
    owner: list[str] = field(default_factory=list)  # 사장님 답: "승인", "거절: ..." 등
    blocked: list[str] = field(default_factory=list)  # 코드가 사장님께 보여주기 전에 막은 발송
    promotions: list[PromotionResult] = field(default_factory=list)  # 판례를 규칙으로 올린 결과
    sent: int = 0
    thread_id: str = ""


class _Gate:
    """멈춘 쓰기 도구(send_message, record_schedule, record_ledger) 한 건에 답을 정한다:
    코드 가드레일 → 승인 화면 → 사장님 답 기록. 세 도구가 같은 길을 탄다."""

    def __init__(self, s: JudgeSession, approver: Approver, out: EventOutcome, say: SAY,
                 model: BaseChatModel | None = None, lesson_writer: scope_mod.LessonWriter | None = None):
        self.s, self.approver, self.out, self.say = s, approver, out, say
        self.to_promote: list[str] = []  # 사장님이 '네, 규칙으로'를 고른 판례 (메시지 처리가 끝나면 돈다)
        self.model, self._writer, self._writer_made = model, lesson_writer, lesson_writer is not None
        self._approved: dict | None = None  # 방금 answer 가 승인한 일 (answer_batch 가 읽는다)

    def lesson_writer(self) -> scope_mod.LessonWriter | None:
        """배운 것을 쓰는 작은 AI. 넘겨받은 게 없으면 판단에 쓰는 model 로 처음 쓸 때 만든다(분류 AI 와 같은 방식)."""
        if not self._writer_made:
            self._writer_made = True
            self._writer = scope_mod.make_lesson_writer(self.model) if self.model is not None else None
        return self._writer

    def answer(self, req: dict) -> dict:
        s = self.s
        name = req["name"]
        if name not in WRITE_TOOLS or name not in s.owner.capabilities:
            return {"type": "reject", "message": "이 도구는 쓰지 않는다."}
        args = dict(req.get("args", {}))
        send = name == "send_message"
        # 사람이 읽는 한 줄: 문자는 초안 그대로, 일정·장부는 도구 인자로 코드가 만든 한 줄
        text = str(args.get("text", "")) if send else s.action_summary(name, args)
        clause_ids = list(args.get("clause_ids", []))

        # 1) 사장님이 이번 메시지에서 이미 거절·취소했으면 다시 묻지도 않는다 (거절되면 재시도 안 함)
        if s.owner_stopped:
            again = "다시 보내지 않아요" if send else "다시 하지 않아요"
            return self._block([f"사장님이 이번 메시지에서 이미 {s.owner_stopped}하셨어요. {again}"], text, name)
        # 2) 판단 기록보다 발송이 먼저 오면: 순서만 틀린 거라 기록한 뒤 다시 보내게 한다
        #    (실제 실행 F3: "다시 보내지 마" 로 돌려보냈더니 정정 문자가 끝내 안 나갔다)
        if s.decision is None:
            then = ("record_decision 으로 먼저 기록한 다음, 같은 초안을 다시 보내도 돼요." if send
                    else "record_decision 으로 먼저 기록한 다음, 같은 내용으로 다시 불러도 돼요.")
            return self._block(["아직 판단을 기록하지 않았어요"], text, name, then=then)
        # 3) 코드 가드레일: 걸리는 초안·일정·장부는 사장님께 보여주지도 않는다
        problems = s.action_problems(name, args, check_approval=False)
        if problems:
            if send and (s.decision or {}).get("thanks_reply") and not s.thanks_blocked:
                return self._end_thanks(problems, text)
            return self._block(problems, text, name)

        cid, case = s.current_case()  # type: ignore[misc]  # 가드레일이 건이 있는지 확인했다
        plan = s.plan_record()["plan"]  # type: ignore[index]
        by_id = {c["id"]: c for c in plan["clauses"]}
        cited_p = {p["id"]: p for p in s.precedents.all()}
        dec = s.decision or {}
        sr = SendRequest(
            event=s.event, case_id=cid, version=case["version"], text=text,
            clause_lines=[f"{c}. {by_id[c]['when']} → {by_id[c]['then']}" for c in clause_ids if c in by_id],
            approval_clauses=guardrails.approval_clauses(plan, clause_ids),
            action=dec.get("action", ""), reason=dec.get("reason", ""),
            precedents=[cited_p[p] for p in dec.get("precedent_ids", []) if p in cited_p],
            owner_answer=dict(s.owner_answer) if s.owner_answer else None,
            tool_name=name, payload=args, checks=s.action_checks(name, args),
        )
        decision, reason = self.approver.decide(sr)
        self.out.owner.append(LABEL[decision] + (f": {reason}" if reason else ""))
        key = s.action_key(name, args)

        if decision == "approve":
            s.owner_approved.add(key)  # type: ignore[arg-type]
            self._approved = {"key": key, "tool_name": name, "summary": text, "case_id": cid, "send": send}
            # 사장님이 누른 승인도 판단 기록에 남긴다. 거절·취소·답만 남고 승인은 빠져 있었다.
            # 판단 기록을 읽는 쪽(평가·화면·trace)은 처리·침묵·물음·승인 요청 넷만 AI 판단으로 읽어서 이 줄은 건너뛴다.
            # 어떤 도구를 무슨 내용으로 승인했는지(tool_name, summary, payload)도 같이 남긴다. 화면이 '이 입력에서 한 일'을 여기서 읽는다.
            s.history.add_decision({"event_id": s.event.id, "customer": s.event.customer, "action": "사장님 승인",
                                    "case_id": cid, "version": case["version"],
                                    ("send_key" if send else "action_key"): key, "reason": "",
                                    "tool_name": name, "summary": text, "payload": args})
            return {"type": "approve"}

        base = {"event_id": s.event.id, "customer": s.event.customer, "case_id": cid, "reason": reason, "draft": text}
        if not send:
            base.update(tool_name=name, payload=args)
        if decision == "hold":
            s.history.add_decision({**base, "action": "사장님 답 없음"})
            s.owner_stopped = "보류"
            done = "보내지 않았다. 다시 보내지" if send else "하지 않았다. 다시 부르지"
            return {"type": "reject", "message": f"사장님 답을 못 받아 {done} 말고 여기서 끝내라."}

        word = "거절" if decision == "reject" else "취소"
        situation = f"고객: {s.event.text} / " + (f"보내려던 초안: {text}" if send else f"하려던 일: {text}")
        pid = s.precedents.add(customer=case["customer"], case_id=cid, situation=situation, decision=word, reason=reason)
        if decision == "cancel":
            s.history.set_status(cid, "취소")
        s.history.add_decision({**base, "action": f"사장님 {word}", "precedent_ids": [pid]})
        s.owner_stopped = word
        self.say(f"[사장님 {word} → 판례 {pid}로 기록" + (f", 건 {cid} 종료" if decision == "cancel" else "") + "]")
        self._ask_promote(sr, pid, clause_ids + list(dec.get("clause_ids", [])))
        if decision == "cancel":
            nothing = "아무것도 보내지" if send else "아무것도 하지"
            msg = f"사장님 취소: {reason}. 건 {cid} 는 끝났다(코드가 기록함). {nothing} 말고 여기서 끝내라."
        elif send:
            msg = f"사장님 거절: {reason}. 이 초안은 보내지 않았고 판례 {pid} 로 남겼다. 고쳐서 다시 보내지도 말고 여기서 끝내라."
        else:
            msg = f"사장님 거절: {reason}. 이 일은 하지 않았고 판례 {pid} 로 남겼다. 고쳐서 다시 부르지도 말고 여기서 끝내라."
        return {"type": "reject", "message": msg}

    def answer_batch(self, reqs: list[dict]) -> list[dict]:
        """한 번 멈춘 자리에 같이 올라온 카드 여럿에 답한다. 답은 AI 가 올린 원래 자리 순서로 돌려준다
        (deepagents 는 돌려준 답을 도구 호출 순서대로 짝짓는다).

        - 보여 주는 순서: 가게 기록을 바꾸는 일(일정·장부)을 먼저, 손님 답장을 나중에. 같은 종류끼리는 AI 가 올린 순서.
          일정·장부를 거절·보류·취소하면 답장은 '이미 ~하셨어요'로 사장님께 보이기 전에 막힌다
          (답장이 먼저 승인돼 "일정표에 올려 두었어요"가 나가고 일정은 거절되는 일을 막는다).
        - 취소가 이긴다: 이 묶음에서 사장님이 한 장이라도 '취소'(이 건을 끝냄)를 누르면, 같은 묶음에서 승인한 일도
          실행하지 않는다. 승인 줄은 사실이라 지우지 않고, 코드가 '건 취소로 실행 안 함' 줄을 같은 멱등키로 남긴다.
          보류·거절은 그 카드만 막고, 같은 묶음에서 승인한 일은 실행한다."""
        order = sorted(range(len(reqs)), key=lambda i: reqs[i].get("name") == "send_message")
        out: list[dict] = [{} for _ in reqs]
        approved: list[tuple[int, dict]] = []
        for i in order:
            self._approved = None
            out[i] = self.answer(reqs[i])
            if out[i]["type"] == "approve" and self._approved:
                approved.append((i, self._approved))
        if self.s.owner_stopped == "취소":
            for i, a in approved:
                out[i] = self._undo_for_cancel(a)
        return out

    def _undo_for_cancel(self, a: dict) -> dict:
        """같은 묶음의 다른 카드에서 사장님이 건을 취소했다. 승인한 이 일은 실행하지 않고, 그 사실을 코드가 기록한다."""
        s = self.s
        s.owner_approved.discard(a["key"])
        rec = {"event_id": s.event.id, "customer": s.event.customer, "action": NOT_RUN_FOR_CANCEL, "case_id": a["case_id"],
               "action_key": a["key"], "tool_name": a["tool_name"], "summary": a["summary"], "ended_by": "코드",
               "reason": "사장님이 같이 올라온 다른 카드에서 이 건을 취소해서, 승인한 이 일은 하지 않았어요"}
        if a["send"]:
            rec["send_key"] = a["key"]  # 승인 줄과 같은 칸 이름으로도 남긴다
        s.history.add_decision(rec)
        self.out.owner.append(f"{NOT_RUN_FOR_CANCEL}: {a['summary']}")
        self.say(f"[건 취소 → 승인했던 일도 하지 않음: {a['summary']}]")
        nothing = "보내지 않았다. 다시 보내지" if a["send"] else "하지 않았다. 다시 부르지"
        return {"type": "reject", "message": f"사장님이 같이 올라온 다른 카드에서 건 {a['case_id']} 를 취소해서 승인했던 이 일도 "
                                             f"{nothing} 말고 여기서 끝내라."}

    def _ask_promote(self, req: SendRequest | QuestionRequest, pid: str, clause_ids: list[str] | None = None) -> None:
        """판례가 저절로 규칙이 되진 않는다. 사장님께 묻고, 답을 판례에 적어 둔다.

        창구에 ask_scope 가 있으면 "어디까지 적용할까요?"(배운 것 한 줄 + 이번만 / 한정 / 앞으로 계속)로 묻고,
        없으면(또는 ask_scope 가 None 을 돌려주면) 예전처럼 "규칙으로 넣을까요? 네/아니요"로 묻는다.
        판례 원문(reason·situation·decision)은 그대로 두고 옆 칸(scope, lesson, lesson_by, clause_ids)만 적는다."""
        s = self.s
        p = s.precedents.get(pid) or {}
        plan_ids = {c["id"] for c in ((s.plan_record() or {}).get("plan") or {}).get("clauses", [])}
        extra: dict[str, Any] = {"clause_ids": [c for c in dict.fromkeys(clause_ids or []) if c in plan_ids]}
        got = None
        ask_scope = getattr(self.approver, "ask_scope", None)
        if ask_scope is not None:
            q = self._scope_question(req, p, extra["clause_ids"])
            got = ask_scope(q)
            # 사장님이 '어디까지 적용할까요?'에 답했을 때만 AI 문장을 남긴다. 옛 네/아니요 길이면 사장님이 못 본 문장이다.
            if got is not None and q.lesson:
                extra.update(lesson=q.lesson, lesson_by="ai")
        if got is None:
            ask = getattr(self.approver, "ask_promote", None)
            yes = bool(ask(req, pid)) if ask else False
            sc = {"kind": "rule" if yes else "once", "who": None, "until": None}
        else:
            try:
                sc = scope_mod.normalize_scope(got, s.event.received_at)
            except scope_mod.ScopeError as e:
                raise SystemExit(f"{s.event.id} 적용 범위: {e}") from None
            mine = " ".join(str(got.get("lesson") or "").split())
            if mine and mine != extra.get("lesson"):
                extra.update(lesson=mine, lesson_by="owner")  # 사장님이 고쳐 쓴 문장
            yes = sc["kind"] == "rule"
            self.say(f"[판례 {pid} 적용 범위: {scope_mod.describe(sc, p.get('customer', ''))}]")
        s.precedents.update(pid, scope=sc, **extra,
                            promotion={"answer": "네" if yes else "아니요",
                                       "asked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        if yes:
            self.to_promote.append(pid)

    def _scope_question(self, req: SendRequest | QuestionRequest, p: dict, clause_ids: list[str]) -> ScopeQuestion:
        """배운 것 AI 를 부르고 '어디까지 적용할까요?' 한 장을 만든다. 날짜·선택지는 코드가 계산한다."""
        s = self.s
        attempt = req.question if isinstance(req, QuestionRequest) else req.text
        plan = (s.plan_record() or {}).get("plan") or {"clauses": []}
        by_id = {c["id"]: c for c in plan["clauses"]}
        inputs = {
            "customer": p.get("customer", s.event.customer), "message": s.event.text, "attempt": attempt,
            "decision": p.get("decision", ""), "reason": p.get("reason", ""),
            "clauses": "\n".join(f"{c}. {by_id[c]['when']} → {by_id[c]['then']}" for c in clause_ids) or "(없음)",
        }
        options = scope_mod.scope_options(s.event.received_at, p.get("customer", s.event.customer))
        # 배운 것 AI 는 창구가 이 한 장을 실제로 보여줄 때(lesson 을 읽을 때) 부른다
        return ScopeQuestion(event=s.event, precedent=p, request=req, attempt=attempt, options=options,
                             suggest=lambda: scope_mod.suggest_lesson(self.lesson_writer(), inputs))

    def _end_thanks(self, problems: list[str], text: str) -> dict:
        """감사·후기 답장 초안이 코드에 막혔다. 다시 쓰게 하거나 사장님께 묻지 않고, 이 메시지를 침묵으로 끝낸다.
        (감사 문자 하나로 사장님을 부르지 않는다. 판단 기록은 침묵 한 줄을 더 남겨 화면·결과가 침묵으로 보이게 한다)"""
        s = self.s
        out = self._block(problems, text, "send_message",
                          then="이 감사 문자는 답장하지 않고 침묵으로 끝났다(코드가 기록함). 다시 보내지 말고 여기서 끝내라.")
        s.thanks_blocked = True
        rec = {"event_id": s.event.id, "customer": s.event.customer, "action": "침묵",
               "reason": "[코드] 감사 답장 초안이 코드 검사에 막혀 답하지 않고 침묵으로 끝냈어요",
               "clause_ids": [], "precedent_ids": [], "case_id": (s.decision or {}).get("case_id"),
               "thanks_reply": True, "ended_by": "코드"}
        s.history.add_decision(rec)
        s.decision = rec
        return out

    def _block(self, problems: list[str], text: str, tool_name: str = "send_message", then: str | None = None) -> dict:
        send = tool_name == "send_message"
        if then is None:
            then = "같은 내용을 다시 보내지 않는다." if send else "같은 내용으로 다시 부르지 않는다."
        msg = "코드 거부: " + "; ".join(problems) + "."
        self.out.blocked.append(msg)
        self.say(f"[{msg}]\n  막힌 {'초안' if send else '일'}: {text}")
        # 막힌 초안(일정·장부면 사람용 한 줄)도 기록한다. 왜 막혔는지 나중에 원문으로 확인할 수 있게.
        s = self.s
        rec = {"event_id": s.event.id, "customer": s.event.customer, "action": "코드 거부",
               "case_id": (s.decision or {}).get("case_id"), "reason": msg, "draft": text}
        if not send:
            rec["tool_name"] = tool_name
        s.history.add_decision(rec)
        return {"type": "reject", "message": f"{msg} {then}"}


def _ask_owner(s: JudgeSession, gate: _Gate, approver: Approver, out: EventOutcome) -> tuple[str, str] | None:
    """AI가 물음으로 끝냈다. 사장님께 물음을 보여주고, 답하면 판례로 남기고 '규칙으로 넣을까요?'까지 묻는다.
    사장님 답과 그 판례 번호를 돌려준다(이어서 다시 판단할 때 쓴다). 답이 없으면 None."""
    ask = getattr(approver, "answer_question", None)
    if ask is None:  # 평가용 사장님 대역 등: 묻지 않고 기록만
        return None
    dec = s.decision or {}
    plan = (s.plan_record() or {}).get("plan", {"clauses": []})
    by_id = {c["id"]: c for c in plan["clauses"]}
    cited_p = {p["id"]: p for p in s.precedents.all()}
    pending_id = dec.get("pending_id")
    if pending_id and pending_id != s.event.id:
        waiting = s.history.pending(pending_id) or {}
        if waiting.get("status") == s.history.WAITING:
            # 같은 물음이 이미 사장님 답을 기다리고 있다. 사장님 폰에 두 번 띄우지 않는다.
            out.owner.append(f"같은 물음이 진행 예정 {pending_id}에서 답을 기다려요")
            return None
    q = QuestionRequest(
        event=s.event, case_id=dec.get("case_id"), question=dec.get("question") or dec.get("reason", ""),
        clause_lines=[f"{c}. {by_id[c]['when']} → {by_id[c]['then']}" for c in dec.get("clause_ids", []) if c in by_id],
        precedents=[cited_p[p] for p in dec.get("precedent_ids", []) if p in cited_p],
        detail=dec.get("reason", "") if dec.get("question") else "", pending_id=pending_id,
    )
    earlier = s.history.pending(pending_id) if pending_id == s.event.id else None
    if earlier and earlier.get("status") == "사장님 답함" and earlier.get("precedent_id"):
        # 끊기기 전 시도에서 사장님이 이 메시지의 물음에 이미 답했다. 다시 묻지 않고, 판례도 새로 만들지 않는다.
        answer, pid = earlier["answer"], earlier["precedent_id"]
        s.history.add_decision({"event_id": s.event.id, "customer": s.event.customer, "case_id": q.case_id,
                                "action": "사장님 답", "reason": answer, "precedent_ids": [pid],
                                "earlier_answer": True})
        out.owner.append(f"답: {answer}")
        gate.say(f"[끊기기 전에 받은 사장님 답(판례 {pid})으로 이어가요]")
        promo = (s.precedents.get(pid) or {}).get("promotion")
        if promo is None:  # '규칙으로 넣을까요?'에 아직 답하지 않았다
            gate._ask_promote(q, pid, list(dec.get("clause_ids", [])))
        elif promo.get("answer") == "네" and "result" not in promo:  # '네'였는데 새 계획서 안을 아직 못 만들었다
            gate.to_promote.append(pid)
        return answer, pid
    answer = ask(q)
    if not answer:
        out.owner.append("나중에 볼게요")  # 진행 예정에 그대로 남는다
        return None
    pid = s.precedents.add(customer=s.event.customer, case_id=q.case_id or "",
                           situation=f"고객: {s.event.text} / AI 물음: {q.question}", decision="답", reason=answer)
    if pending_id:
        s.history.close_pending(pending_id, "사장님 답함", answer, precedent_id=pid)
    s.history.add_decision({"event_id": s.event.id, "customer": s.event.customer, "case_id": q.case_id,
                            "action": "사장님 답", "reason": answer, "precedent_ids": [pid]})
    out.owner.append(f"답: {answer}")
    gate.say(f"[사장님 답 → 판례 {pid}로 기록]")
    gate._ask_promote(q, pid, list(dec.get("clause_ids", [])))
    return answer, pid


def handle_event(
    owner: Owner, state_dir: Path, model: BaseChatModel, classifier: Classifier, approver: Approver,
    event: Event, *, say: SAY = print, lesson_writer: scope_mod.LessonWriter | None = None,
) -> EventOutcome:
    """고객 메시지 한 통을 끝까지 처리한다. lesson_writer 가 없으면 배운 것 AI 는 model 로 만든다(scope.py)."""
    s = new_session(owner, state_dir, classifier, event)
    # 처리 끝 표시가 없는데 판단 기록이 있으면 끊긴 1차 시도다. 그 기록은 retried 로 옮기고 새로 판단한다.
    if event.id not in s.history.processed():
        s.history.retire_attempt(event.id)
    agent = build_judge_agent(model, s)
    thread_id = f"run-{owner.id}-{event.id}-{uuid.uuid4().hex[:8]}"
    # LangSmith 에서 run:<가게>:<이벤트> 이름으로 찾는다. 승인 대기 전·후가 같은 thread 로 묶인다.
    config: dict[str, Any] = {
        "configurable": {"thread_id": thread_id},
        "run_name": f"run:{owner.id}:{event.id}",
        "tags": ["run", owner.id, event.id],
        "metadata": {"owner": owner.id, "event": event.id, "procedure_hash": owner.current_hash(),
                     "thread_id": thread_id},  # traces 명령이 멈추기 전·후 기록을 이걸로 묶는다
        "recursion_limit": 60,
    }
    out = EventOutcome(event_id=event.id, action="", reason="", case_id=None, thread_id=thread_id)
    gate = _Gate(s, approver, out, say, model=model, lesson_writer=lesson_writer)
    shown = 0

    def show_tools() -> None:
        nonlocal shown
        if len(s.events) > shown:
            say("  AI 도구: " + " → ".join(s.events[shown:]))
            shown = len(s.events)

    say(f"\n━━ {event.id} · {event.customer} · {event.received_at[:16].replace('T', ' ')}")
    say(f"고객: {event.text}")

    def drive(payload: Any) -> None:
        """에이전트를 돌린다. send_message 에서 멈추면 승인 화면을 거쳐 이어 간다."""
        result = agent.invoke(payload, config, version="v2")
        while result.interrupts:
            show_tools()
            # 멈춘 곳의 카드를 한 묶음으로 답한다(보여 주는 순서·취소가 이김은 answer_batch). 답은 원래 자리로 되돌린다.
            reqs = [(intr.id, r) for intr in result.interrupts for r in intr.value["action_requests"]]
            resumes: dict[str, Any] = {intr.id: {"decisions": []} for intr in result.interrupts}
            for (iid, _), a in zip(reqs, gate.answer_batch([r for _, r in reqs])):
                resumes[iid]["decisions"].append(a)
            # 멈춘 곳이 하나면 값만, 여러 개면 {interrupt id: 값} 으로 넘긴다 (plan_agent.py 와 같은 방식)
            resume = next(iter(resumes.values())) if len(resumes) == 1 else resumes
            result = agent.invoke(Command(resume=resume), config, version="v2")
        show_tools()

    def settle() -> None:
        if s.decision is None:
            # 침묵도 물음도 기록이다. AI가 기록 없이 끝내면 코드가 '물음'으로 남겨 사장님 눈에 띄게 한다.
            s.decision = {"event_id": event.id, "customer": event.customer, "action": "물음",
                          "reason": "[코드] AI가 판단을 기록하지 않고 끝났어요. 사장님이 직접 봐 주세요",
                          "clause_ids": [], "precedent_ids": [], "case_id": None}
            s.decision["pending_id"] = add_pending_for(s, s.decision["reason"])
            s.history.add_decision(s.decision)

    def report(sent_before: int) -> None:
        d = s.decision or {}
        if d["action"] == "물음":
            say(f"→ 사장님께 물음: {d['reason']}")
        else:
            say(f"→ {d['action']}" + (f" (건 {d['case_id']})" if d.get("case_id") else "") + f": {d['reason']}")
        sent = s.events.count("send:ok") - sent_before
        if sent:
            say(f"→ 보냄 {sent}통 (모의 발송: state/{owner.id}/outbox.jsonl)")

    drive({"messages": [{"role": "user", "content": kickoff_message(event)}]})
    settle()
    report(0)

    if s.decision["action"] == "물음":
        got = _ask_owner(s, gate, approver, out)
        if got:
            # 사장님 답을 근거로 같은 문자를 한 번 더 판단한다. 같은 대화(thread)에 이어 붙여서
            # LangSmith 에서도 물음 전·후가 같은 run:<가게>:<이벤트> 이름과 thread_id 로 묶인다.
            answer, pid = got
            say(f"[사장님 답(판례 {pid})으로 같은 문자를 다시 판단해요]")
            s.start_continuation(answer, pid)
            before = s.events.count("send:ok")
            drive({"messages": [{"role": "user", "content": continue_message(answer, pid)}]})
            settle()
            if s.decision["action"] == "물음":
                # 다시 판단해도 사장님이 정할 게 남았다. 더 묻지 않고 진행 예정에 다시 둔다(한 번에서 멈춤).
                if s.decision.get("pending_id"):
                    s.history.reopen_pending(s.decision["pending_id"],
                                             s.decision.get("question") or s.decision["reason"])
                say("→ 다시 판단해도 사장님이 정하실 게 남았어요. 더 여쭙지 않고 진행 예정에 남겨요: "
                    + s.decision["reason"])
            else:
                report(before)
    s.history.mark_processed(event.id)

    out.action, out.reason, out.case_id = s.decision["action"], s.decision["reason"], s.decision.get("case_id")
    out.sent = s.events.count("send:ok")

    # 사장님이 '네, 규칙으로'를 고른 판례가 있으면 새 계획서 안을 만들어 고르게 한다 (promote.py)
    review = getattr(approver, "review_promotion", None)
    for pid in gate.to_promote:
        if review is None:
            continue
        out.promotions.append(promote_precedent(owner, state_dir, model, approver, pid, event_id=event.id, say=say))
    return out


# ---------------------------------------------------------------- 여러 통 재생


@dataclass
class RunResult:
    outcomes: list[EventOutcome]
    skipped: list[str]  # 이미 처리해서 건너뛴 이벤트


def run_events(
    owner: Owner, state_dir: Path, model: BaseChatModel, classifier: Classifier, approver: Approver,
    *, events: list[Event] | None = None, until: str | None = None, say: SAY = print,
    lesson_writer: scope_mod.LessonWriter | None = None,
) -> RunResult:
    """이벤트를 순서대로 재생한다. 이미 처리한 건 건너뛰고(이어서 돌리기), until 까지만 돈다."""
    evs = load_events(owner) if events is None else events
    if until and until not in {e.id for e in evs}:
        raise SystemExit(f"--until {until}: 그런 이벤트가 없어요. 있는 것: {', '.join(e.id for e in evs)}")
    done = set(HistoryStore(state_dir, owner.id).processed())
    outcomes, skipped = [], []
    for ev in evs:
        if ev.id in done:
            skipped.append(ev.id)
        else:
            outcomes.append(handle_event(owner, state_dir, model, classifier, approver, ev, say=say,
                                         lesson_writer=lesson_writer))
        if until and ev.id == until:
            break
    return RunResult(outcomes=outcomes, skipped=skipped)
