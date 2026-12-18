# 판례의 '배운 것'과 적용 범위(이번만 / 한정 / 앞으로 계속): 날짜·해당 여부는 코드, 배운 것 한 줄은 작은 AI
"""판례의 '배운 것'(lesson)과 적용 범위(scope).

학원 장면으로 보면
------------------
A2: 수진 님이 "다음 주 화요일 보강 잡아 주세요". AI가 보강 일정을 올렸고 사장님이 취소했다.
사유 "그 주는 휴강 예정이라 보강 안 잡아." → 판례 P1. 바로 이어서 사장님께 묻는다.

    어디까지 적용할까요?
    AI가 이해한 것: 휴강인 주에 걸린 보강 요청은 잡지 않는다.   ← 작은 AI 가 쓴 한 줄 (사장님이 고쳐 쓸 수 있음)
    [1] 이번만   [2] 한정(대상·기한)   [3] 앞으로 계속(규칙으로)

사장님이 [2] 한정 → 모든 손님 → 이번 주까지를 고르면, '이번 주'가 며칠인지는 코드가 그 문자를 받은 날로 계산한다
(그 주 일요일). 다음 날 민지 님이 같은 주 보강을 부탁하면 판단 AI는 P1 을 근거로 대고 다시 묻지 않는다.
기한이 지난 날의 문자나(다른 주), '이 손님만'인데 다른 손님이면 코드가 그 판례를 근거로 못 대게 막는다.

나눈 일
- AI: 배운 것 한 문장 쓰기, 기한·대상 짐작(이번 주 같다 / 이 손님만 같다). 짐작은 화면에 '추천'으로만 보인다.
- 코드: 실제 날짜 계산, 사장님이 적은 날짜 확인, '지금 이 메시지에 해당하나(applies_now)' 계산,
  배운 것 문장에 원문에 없는 숫자가 있으면 그 문장을 버리기.
- 기본값은 가장 좁은 '이번만'이다. 사장님 말 원문(reason)·situation·decision 은 그대로 두고 옆 칸에만 적는다.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any, Literal

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

KINDS = ("once", "limited", "rule")  # 이번만 / 한정 / 앞으로 계속(규칙으로)
WHO = ("customer", "everyone")  # 이 손님만 / 모든 손님
UNTIL_WORDS = ("this_week", "this_month", "none")  # 코드가 날짜로 바꾸는 기한 낱말
KIND_KO = {"once": "이번만", "limited": "한정", "rule": "앞으로 계속(규칙으로)"}
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


class ScopeError(ValueError):
    """사장님이 고른 범위가 모양에 안 맞는다 (화면·답 파일에 그대로 보여줄 한 줄)."""


# ---------------------------------------------------------------- 날짜 (코드가 계산)


def received_date(received_at: str) -> date:
    """메시지 받은 때(ISO)의 날짜. 시간대가 붙어 있으면 그 시간대의 날짜다."""
    return datetime.fromisoformat(received_at).date()


def week_end(d: date) -> date:
    """그 주 일요일 (월요일에 시작하는 한 주)."""
    return d + timedelta(days=6 - d.weekday())


def month_end(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def _md(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.month}/{d.day}"


def scope_options(received_at: str, customer: str) -> dict[str, Any]:
    """'어디까지 적용할까요?'의 선택지. 날짜는 전부 코드가 그 메시지 받은 날로 계산한다."""
    d = received_date(received_at)
    wk, mo = week_end(d).isoformat(), month_end(d).isoformat()
    return {
        "received_date": d.isoformat(),
        "default": "once",
        "kinds": [{"value": k, "label": KIND_KO[k]} for k in KINDS],
        "who": [{"value": "customer", "label": f"{customer}만"}, {"value": "everyone", "label": "모든 손님"}],
        "until": [
            {"value": "this_week", "date": wk, "label": f"이번 주까지({_md(wk)})"},
            {"value": "this_month", "date": mo, "label": f"이번 달까지({_md(mo)})"},
            {"value": "none", "date": None, "label": "기한 없음"},
            {"value": "date", "date": None, "label": "날짜 직접 적기"},
        ],
    }


def check_shape(raw: Any) -> None:
    """답 파일을 읽을 때 보는 모양 검사 (받은 날과 비교하는 건 normalize_scope 에서)."""
    if not isinstance(raw, dict) or raw.get("kind") not in KINDS:
        raise ScopeError("scope.kind 는 once(이번만) / limited(한정) / rule(앞으로 계속) 중 하나로 적어요")
    if raw["kind"] != "limited":
        return
    if raw.get("who") not in WHO:
        raise ScopeError("한정(limited)이면 scope.who 를 customer(이 손님만) / everyone(모든 손님) 중 하나로 적어요")
    until = raw.get("until")
    if until is None or until in UNTIL_WORDS:
        return
    if not isinstance(until, str) or not _DATE_RE.fullmatch(until):
        raise ScopeError("scope.until 은 YYYY-MM-DD 날짜, this_week, this_month, 또는 null(기한 없음)로 적어요")
    try:
        date.fromisoformat(until)
    except ValueError:
        raise ScopeError(f"scope.until '{until}' 은(는) 없는 날짜예요") from None


def normalize_scope(raw: Any, received_at: str) -> dict[str, Any]:
    """사장님이 고른 범위를 저장할 모양으로: {"kind", "who", "until"}. 기한 낱말은 날짜로 바꾼다.
    사장님이 적은 날짜는 그 메시지 받은 날 이후(같은 날 포함)여야 한다."""
    check_shape(raw)
    kind = raw["kind"]
    if kind != "limited":
        return {"kind": kind, "who": None, "until": None}
    d = received_date(received_at)
    until = raw.get("until")
    if until in (None, "none"):
        until = None
    elif until == "this_week":
        until = week_end(d).isoformat()
    elif until == "this_month":
        until = month_end(d).isoformat()
    elif date.fromisoformat(until) < d:
        raise ScopeError(f"기한 {until} 이(가) 그 문자를 받은 날({d.isoformat()})보다 앞이에요. 받은 날 이후로 적어요")
    return {"kind": "limited", "who": raw["who"], "until": until}


# ---------------------------------------------------------------- 판례를 읽을 때 (코드가 계산)


def scope_of(p: dict) -> dict[str, Any]:
    """판례의 범위. 새 칸이 없는 옛 판례는 규칙으로 올라갔으면 rule, 아니면 이번만으로 본다."""
    sc = p.get("scope")
    if isinstance(sc, dict) and sc.get("kind") in KINDS:
        return {"kind": sc["kind"], "who": sc.get("who"), "until": sc.get("until")}
    promoted = (p.get("promotion") or {}).get("result") == "승인"
    return {"kind": "rule" if promoted else "once", "who": None, "until": None}


def applies_now(p: dict, customer: str, received_at: str) -> bool | None:
    """한정 판례가 이 메시지에 해당하나. 한정이 아니면 None (AI가 상황을 보고 고른다).
    대상이 '이 손님만'이면 손님이 같아야 하고, 기한이 있으면 이 메시지 받은 날이 기한 안(그날 포함)이어야 한다."""
    sc = scope_of(p)
    if sc["kind"] != "limited":
        return None
    if sc["who"] == "customer" and p.get("customer") != customer:
        return False
    if sc["until"] and received_date(received_at) > date.fromisoformat(sc["until"]):
        return False
    return True


def expired(p: dict, at: str) -> bool:
    """한정 판례의 기한이 at(ISO) 날짜 기준으로 지났나."""
    sc = scope_of(p)
    return bool(sc["kind"] == "limited" and sc["until"] and received_date(at) > date.fromisoformat(sc["until"]))


def describe(sc: dict, customer: str = "이 손님") -> str:
    """사람이 읽는 범위 한 줄: '이번만', '한정: 수진 님만 · 2026-12-20 까지', '앞으로 계속(규칙으로)'."""
    if sc.get("kind") != "limited":
        return KIND_KO.get(sc.get("kind", "once"), "이번만")
    who = f"{customer}만" if sc.get("who") == "customer" else "모든 손님"
    until = f"{sc['until']} 까지" if sc.get("until") else "기한 없음"
    return f"한정: {who} · {until}"


def not_applies_reason(p: dict, customer: str, received_at: str) -> str:
    """한정 판례가 해당하지 않는 까닭 한 마디."""
    sc = scope_of(p)
    if sc["who"] == "customer" and p.get("customer") != customer:
        return f"{p.get('customer')}에게만 정한 판례예요"
    return f"기한 {sc['until']} 이(가) 지났어요(이 문자는 {received_date(received_at).isoformat()})"


# ---------------------------------------------------------------- 배운 것 한 줄 (작은 AI)


class LessonDraft(BaseModel):
    """판례 하나에서 배운 것. 날짜는 쓰지 않고 짐작만 고른다(날짜는 코드가 계산)."""

    lesson: str = Field(description="배운 것 한 문장. '언제 → 무엇을 한다/하지 않는다'. 아래 글에 없는 숫자를 쓰지 않는다")
    until_guess: Literal["none", "this_week", "this_month", "unknown"] = Field(
        description="사장님 판정이 언제까지 해당해 보이나: none(기한 없이 계속), this_week(이번 주만), "
        "this_month(이번 달만), unknown(모르겠음)")
    who_guess: Literal["customer", "everyone", "unknown"] = Field(
        description="누구에게 해당해 보이나: customer(이 손님에게만), everyone(모든 손님), unknown(모르겠음)")


LESSON_PROMPT = """너는 작은 가게 사장님의 판정 하나를 '배운 것' 한 문장으로 정리하는 보조다.
AI 직원이 손님 문자를 보고 무언가를 하려 했고, 사장님이 그 일을 막거나(거절·취소) AI 물음에 답했다.
사장님 말과 그때 상황에서 '비슷한 일이 오면 어떻게 하나'를 한 문장으로 쓴다.

규칙
- lesson 은 "~한다" 또는 "~하지 않는다"로 끝나는 한 문장(60자 안팎)이다. 언제(상황)와 무엇을 하는지(할 일)를 담는다.
- 아래 글에 없는 숫자·날짜·금액·조건을 지어내지 않는다. 숫자는 아래 글에 있는 것만 그대로 쓴다.
- 날짜를 계산하지 않는다. 기한은 until_guess 로만 고른다.
- 사장님이 정하지 않은 것을 정한 것처럼 쓰지 않는다. 기한·대상을 짐작하기 어려우면 unknown 을 고른다.
- 사장님 말에 나온 사람(손님 이름)과 한정하는 말('이번만', '이번 주는', '단골이라' 등)을 빼거나 넓히지 않는다. 사장님이 한 사람에 대해 말했으면 문장의 주어도 그 사람이다. 사장님이 정하지 않은 '손님 전체의 규칙'으로 바꿔 쓰지 않는다.

손님: {customer}
손님 문자: {message}
AI가 하려던 일: {attempt}
사장님 결정: {decision}
사장님 말: {reason}
걸린 계획서 조항:
{clauses}"""

# 배운 것 AI: (입력 글 묶음) → LessonDraft. 진짜는 Claude 구조화 출력, 테스트는 가짜로 바꿔 끼운다.
LessonWriter = Callable[[dict[str, str]], LessonDraft]


def make_lesson_writer(model: BaseChatModel) -> LessonWriter | None:
    """분류 AI(make_classifier)처럼 넘겨받은 model 로 만든다.
    json_schema 구조화 출력을 직접 지원하는 모델(Claude)만 쓴다. 테스트의 대본 가짜 모델은 기본 구현(도구 호출 흉내)이라
    부르면 판단 에이전트의 다음 대본 한 줄을 먹어 버린다. 그런 모델이면 None: 배운 것 없이 범위만 묻는다."""
    if type(model).with_structured_output is BaseChatModel.with_structured_output:
        return None
    llm = model.with_structured_output(LessonDraft, method="json_schema")

    def write(inputs: dict[str, str]) -> LessonDraft:
        return llm.invoke(LESSON_PROMPT.format(**inputs), config={"run_name": "write_lesson", "tags": ["lesson"]})

    return write


def _numbers(text: str) -> set[str]:
    """글 속 숫자들 ('50,000' → '50000', '12/20' → '12', '20')."""
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*", text or "")}


def suggest_lesson(writer: LessonWriter | None, inputs: dict[str, str]) -> dict[str, Any]:
    """배운 것 한 줄과 짐작. 실패하거나 원문에 없는 숫자가 있으면 lesson=None 과 그 까닭(note).
    멈추지 않는다: 배운 것이 없어도 범위는 묻는다."""
    empty: dict[str, Any] = {"lesson": None, "until_guess": "unknown", "who_guess": "unknown", "note": ""}
    if writer is None:
        return {**empty, "note": "배운 것을 쓰는 AI 가 없어요"}
    try:
        d = writer(inputs)
    except Exception as e:  # noqa: BLE001 - AI 호출이 실패해도 범위 물음은 띄운다
        return {**empty, "note": f"배운 것을 쓰지 못했어요({type(e).__name__})"}
    if d is None or not str(d.lesson or "").strip():
        return {**empty, "note": "배운 것을 쓰지 못했어요"}
    lesson = " ".join(str(d.lesson).split())
    extra = _numbers(lesson) - _numbers(" ".join(inputs.values()))
    if extra:
        return {**empty, "note": f"AI가 쓴 문장에 원문에 없는 숫자({', '.join(sorted(extra))})가 있어 버렸어요"}
    return {"lesson": lesson, "until_guess": d.until_guess, "who_guess": d.who_guess, "note": ""}


def suggested_scope(sug: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
    """AI 짐작을 화면 '추천' 표시용으로. 날짜는 코드가 계산한 선택지에서 꺼낸다. 고른 값은 아니다."""
    until = sug.get("until_guess")
    until = until if until in UNTIL_WORDS else None
    who = sug.get("who_guess") if sug.get("who_guess") in WHO else None
    kind = "limited" if until in ("this_week", "this_month") or who == "customer" else None
    dates = {u["value"]: u["date"] for u in options["until"]}
    return {"kind": kind, "who": who, "until": until, "until_date": dates.get(until) if until else None}
