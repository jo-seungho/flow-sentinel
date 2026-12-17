"""PLAN 7절 가드레일. AI가 어길 수 없게 '도구 안의 코드'가 검사한다 (LLM 없이).

한 줄: AI는 제안하고, 코드가 집행하고, 사장님은 승인한다.

| 우선 | 장치 | 함수 |
|---|---|---|
| 1 | 초안 숫자 대조 | check_draft_numbers |
| 1 | 초안 번호 대조(계좌·전화) | check_draft_ids |
| 1 | 승인·계약 검사 | check_contract, approval_clauses |
| 2 | 멱등키 | send_key, check_not_sent |
| 2 | 침묵 검증 | check_silence |
| 3 | 읽고 나서만 판단 | check_read_first, check_precedents_read |
| + | 판례 인용 범위 (한정 판례는 손님·기한) | check_precedent_ids |
| + | 끝난 건엔 안 보냄 | check_case_open |
| + | 일정 반영·장부 기록 (승인 화면 전) | check_schedule_action, check_ledger_action |
| + | 감사·후기 답장엔 숫자 없음 (사장님이 켰을 때) | check_no_numbers |

함수는 전부 '문제 목록'(빈 목록이면 통과)을 돌려준다. 도구는 문제가 있으면 실행하지 않고
"거부: ..." 를 AI에게 돌려준다. 그 문장이 그대로 LangSmith trace 에 남는다.
"""

from __future__ import annotations

import re
from fractions import Fraction

from . import numbers, scope
from .shop_store import _parse_when  # 날짜·시각 모양은 가게 저장소와 똑같은 규칙으로 본다

# 초안에서 대조하는 숫자 종류. 퍼센트와 분수는 같은 '비율'로 본다.
CHECKED_KINDS = ("won", "ratio", "count", "date", "time", "days")
# 계산 없이도 늘 쓸 수 있는 값: "1개당 4만 5천 원" 의 1개
ALWAYS_ALLOWED = {"count": {1}}


def _bucket(n: numbers.Num) -> tuple[str, object] | None:
    if n.kind in ("percent", "fraction"):
        return ("ratio", Fraction(n.value))
    if n.kind in ("won", "count", "date", "time", "days"):
        return (n.kind, n.value)
    return None  # 시간 길이·거리는 대조하지 않는다


def _choices(v: object) -> set[str]:
    """시각 "03:00|15:00"(오전·오후 없이 쓴 3시)은 둘 중 하나라 둘로 펼친다."""
    return set(str(v).split("|"))


def is_allowed(kind: str, v: object, allowed: set, dates: set | None = None) -> bool:
    """초안 값 하나가 허용 장부에 있나. 날짜·시각은 표기가 덜 적힌 쪽을 넓게 맞춘다.
    - 날짜: 달 없는 "??-15" 는 장부에 15일이 하나라도 있으면, 장부의 "??-15" 는 어느 달 15일이든 맞는다.
    - 시각: 오전·오후 없는 "3시"("03:00|15:00")는 둘 중 하나라도 장부에 있으면 맞는다.
    - 기간 일수: "20일 전까지"는 '20일이 되기 전까지'(날짜)로도 읽혀서, 허용된 날짜(dates)에 그 달의 20일이 있어도 맞는다.
      한계: "3일 전까지 취소"가 우연히 허용된 3일(날짜) 때문에 통과할 수 있다(전에는 이 숫자를 아예 안 봤다)."""
    if v in allowed or v in ALWAYS_ALLOWED.get(kind, set()):
        return True
    if kind == "days" and dates and isinstance(v, int) and 1 <= v <= 31:
        return is_allowed("date", f"??-{v:02d}", dates)
    if kind == "time":
        have = set().union(*(_choices(a) for a in allowed)) if allowed else set()
        return bool(_choices(v) & have)
    if kind == "date":
        day = str(v)[-2:]
        if str(v).startswith("??"):
            return any(str(a)[-2:] == day for a in allowed)
        return f"??-{day}" in allowed
    return False


def ledger_from_text(text: str) -> dict[str, set]:
    """문장(계획서 조항 등)에 적힌 숫자를 대조용 장부 모양으로."""
    out: dict[str, set] = {k: set() for k in CHECKED_KINDS}
    for n in numbers.extract(text):
        b = _bucket(n)
        if b:
            out[b[0]].add(b[1])
    return out


def _fmt(kind: str, v: object) -> str:
    if kind == "won":
        return f"{v:,}원"
    if kind == "ratio":
        return f"{float(v) * 100:g}%"
    if kind == "count":
        return f"{v}개"
    if kind == "days":
        return f"{v}일(기간)"
    if kind == "date" and str(v).startswith("??-"):
        return f"{int(str(v)[3:])}일"
    if kind == "time":
        return " 또는 ".join(sorted(_choices(v)))
    return str(v)


# ---------- 1. 초안 숫자 대조 ----------


def check_draft_numbers(draft: str, allowed: dict[str, set], before: dict[int, set] | None = None,
                        uncited: dict[str, dict[str, set]] | None = None) -> list[str]:
    """초안 속 금액·비율·수량·날짜가 전부 allowed(코드 계산값 + 인용한 계획서 조항의 숫자)에 있어야 한다.

    uncited 는 인용하지 않은 조항 번호 → 그 조항의 숫자 장부다. 막힌 금액·비율·수량이 거기 있으면 거부 문장만
    "조항 C6에 있어요. 그 조항을 근거로 대야 써요"로 바꾼다. 판정은 바꾸지 않는다(돈·수량은 근거 조항이 기록에 남아야 한다).

    before 는 정정 전 금액 → 정정 후 금액(없어졌으면 None) 짝이다. 정정 전 금액은 "180,000원 → 120,000원",
    "54,000원에서 없음으로"처럼 바로 뒤에 그 짝(새 금액이나 '없음')이 이어질 때만 쓸 수 있다.
    (codex 검토 2회: 옛 금액을 아무 데나, 또 '앞서' 같은 말만 붙으면 허용했더니 "선금 54,000원 입금해 주세요" 같은
    잘못된 청구가 통과했다)
    """
    before = before or {}
    problems = set()
    paired_ok = _paired_old_amounts(draft, before)
    for n in numbers.extract(draft):
        b = _bucket(n)
        if b is None or is_allowed(b[0], b[1], allowed.get(b[0], set()), dates=allowed.get("date", set())):
            continue
        if b[0] == "won" and b[1] in before and b[1] in paired_ok:
            continue
        where = [cid for cid, ledger in (uncited or {}).items()
                 if b[0] in ("won", "ratio", "count") and b[1] in ledger.get(b[0], set())]
        if where:
            problems.add(f"초안의 {_fmt(*b)} 은(는) 인용하지 않은 계획서 조항 {', '.join(where)}에 있어요. "
                         "그 조항을 근거(clause_ids)로 대야 쓸 수 있어요")
            continue
        problems.add(f"초안의 {_fmt(*b)} 은(는) 코드가 계산하거나 계획서에 있는 값이 아니에요")
    # 짝 없이 쓰인 정정 전 금액이 한 군데라도 있으면 막는다(같은 금액이 다른 데서 짝지어 쓰였어도)
    masked = numbers.mask_non_money(draft)
    for v, start, end in numbers.money_spans(masked):
        if v in before and v not in allowed.get("won", set()) and not _has_pair(masked, end, before[v]):
            problems.add(f"초안의 {_fmt('won', v)} 은(는) 정정 전 금액이라 '→ 새 금액'과 같이만 쓸 수 있어요")
    return sorted(problems)


# 정정 전 금액 바로 뒤에 올 수 있는 연결: "→", "->", "에서"
_PAIR_LINK = re.compile(r"\s*(?:→|->|에서)\s*")


def _has_pair(text: str, end: int, news: set) -> bool:
    m = _PAIR_LINK.match(text, end)
    if not m:
        return False
    rest = text[m.end():m.end() + 15]
    if None in news and (rest.startswith("없") or re.match(r"0\s*원", rest)):
        return True
    spans = numbers.money_spans(rest)
    return bool(spans) and spans[0][1] == 0 and spans[0][0] in news


def _paired_old_amounts(text: str, before: dict[int, set]) -> set[int]:
    text = numbers.mask_non_money(text)
    return {v for v, _, end in numbers.money_spans(text) if v in before and _has_pair(text, end, before[v])}


# ---------- 1. 승인 카드에 보일 '초안 숫자의 출처' (카드 23. 판정은 check_draft_numbers 가 한다) ----------

KIND_KO = {"won": "금액", "ratio": "비율", "count": "수량", "date": "날짜", "time": "시각", "days": "기간"}
_KIND_ORDER = {k: i for i, k in enumerate(CHECKED_KINDS)}


def _show(kind: str, v: object) -> str:
    if kind == "date" and not str(v).startswith("??-"):
        m, d = str(v).split("-")
        return f"{int(m)}월 {int(d)}일"
    return _fmt(kind, v)


def explain_numbers(draft: str, sources: list[tuple[str, dict[str, set]]],
                    before: dict[int, set] | None = None) -> list[dict]:
    """초안 숫자마다 어느 출처에 있던 값인지. sources 는 (출처 이름, 그 출처의 숫자 장부) 목록이다.
    한 출처로 가릴 수 없으면 sources 가 빈 목록이다(부르는 쪽이 '허용 목록에 있음'으로 묶어 적는다).
    보여 주기만 한다. 허용 여부 판정은 check_draft_numbers 가 이미 했다."""
    before = before or {}
    paired = _paired_old_amounts(draft, before)
    found = {b for n in numbers.extract(draft) if (b := _bucket(n)) is not None}
    out = []
    for kind, v in sorted(found, key=lambda b: (_KIND_ORDER[b[0]], str(b[1]))):
        if v in ALWAYS_ALLOWED.get(kind, set()):
            names = ["늘 쓸 수 있는 값"]
        else:
            names = [name for name, led in sources
                     if is_allowed(kind, v, led.get(kind, set()), dates=led.get("date", set()))]
        if not names and kind == "won" and v in before and v in paired:
            names = ["정정 전 금액(코드 계산, 새 금액과 짝)"]
        out.append({"kind": kind, "label": KIND_KO[kind], "text": _show(kind, v), "sources": names})
    return out


def check_no_numbers(draft: str) -> list[str]:
    """감사·후기 답장(사장님이 켬)엔 숫자를 하나도 쓰지 않는다. 아라비아 숫자, 코드가 읽는 금액·날짜·비율,
    한글 수량("두 송이")까지 본다. 한계: '오만 원'처럼 한글로만 쓴 금액은 못 본다."""
    if re.search(r"[0-9０-９]", draft) or numbers.extract(draft) or numbers.native_counts(draft):
        return ["감사 답장에는 숫자를 쓰지 않아요(금액·날짜·시각·수량·할인 모두)"]
    return []


# ---------- 1. 초안 번호 대조 (계좌·전화번호) ----------

# 번호는 '모르는 모양이면 막는다'(fail-closed)로 본다. 정규식으로 번호 모양을 하나하나 맞히는 방식은
# codex 검토 때마다 새 표기("123-456 789013", "1234-56-789013")로 빠져나가는 구멍이 나왔다.
# 1) 알려진 번호(가게 자료·그 고객 원문)를 어떤 표기로 썼든 먼저 지우고
# 2) 날짜·시각을 지운 뒤
# 3) 남은 글에서 숫자 덩어리(숫자 사이에 하이픈·점·공백·괄호가 두 글자 이하로 끼어도 한 덩어리)가
#    8자리 이상이면 모르는 번호로 보고 막는다. 덩어리 끝의 금액·수량 조각("… 120000원")은 번호에서 뺀다.
_SEP = r"[\s\-‐‑–—.()]"
_CLUSTER = re.compile(r"\d(?:" + _SEP + r"{0,2}\d)*")
_DATE_TIME = re.compile(
    r"(?<!\d)\d{4}[-./]\s?(?:0?[1-9]|1[0-2])[-./]\s?(?:0?[1-9]|[12]\d|3[01])(?!\d)"  # 2026-12-15, 2026. 12. 15
    r"|(?<!\d)\d{1,2}:\d{2}(?!\d)"  # 15:00
)
ID_MIN_DIGITS = 8  # 1588-9999 같은 대표번호부터 번호로 본다


# 번호 뒤에 이어지면 그 마지막 숫자 조각은 번호가 아니라 금액·수량이다: "…789012 120000원", "… 120,000원", "… 3개"
_AMOUNT_AFTER = re.compile(r",\d{3}|\s*(?:원|만\s*원|천\s*원|개|명|다발|송이|%)")


def _segmentable(digits: str, known: set[str]) -> bool:
    """숫자열이 알려진 번호를 이어 붙인 것으로만 이루어졌나. "123456789012"+"99" 처럼 꼬리가 붙으면 아니다.
    (codex 검토 4회: 알려진 번호 앞부분만 지우고 남은 '99'는 짧아서 통과했다)"""
    if not digits:
        return False
    ok = [True] + [False] * len(digits)
    for i in range(1, len(digits) + 1):
        ok[i] = any(ok[i - len(k)] and digits[i - len(k):i] == k for k in known if len(k) <= i)
    return ok[-1]


def _id_spans(text: str):
    """숫자 덩어리마다 (시작, 번호 부분의 끝, 번호 숫자). 덩어리 뒤에 원·개·",000" 이 붙으면 마지막
    공백 조각은 금액·수량이라 번호에서 뺀다. (codex 검토 4회: "123-456-789013 120000원" 을 통째로 금액으로 보고 넘겼다)"""
    for m in _CLUSTER.finditer(text):
        seg = m.group()
        if _AMOUNT_AFTER.match(text, m.end()):
            cut = max(seg.rfind(c) for c in " \t\n\r\u3000")
            seg = seg[:cut] if cut > 0 else ""
        digits = re.sub(r"\D", "", seg)
        if digits:
            yield m.start(), m.start() + len(seg), digits


def strip_known_ids(text: str, known: set[str]) -> str:
    """알려진 번호(나란히 둘 이상 써도)를 글에서 지운다(표기 무관). 번호 숫자가 금액으로 잘못 읽히지 않게
    숫자 대조 전에도 쓴다. 번호 뒤에 붙은 금액·수량 조각은 남겨 금액 대조를 받게 한다(번호와 같은 숫자의
    '15889999원'도 지우지 않는다: 번호의 출처가 금액의 근거는 아니다)."""
    if not known:
        return text
    def blank(t: str, spans: list[tuple[int, int]]) -> str:
        for start, end in spans:
            t = t[:start] + " " * (end - start) + t[end:]
        return t

    def known_spans(t: str) -> list[tuple[int, int]]:
        return [(start, end) for start, end, digits in _id_spans(t) if _segmentable(digits, known)]

    text = blank(text, known_spans(text))
    # 날짜가 붙어 한 덩어리로 묶였던 번호도 다시 본다. 날짜·시각은 지운 글에서 번호 자리만 찾고,
    # 돌려주는 글에선 날짜·시각을 그대로 둔다(뒤이은 숫자 대조가 날짜·시각도 보게).
    dated = _DATE_TIME.sub(lambda m: " " * len(m.group()), text)
    return blank(text, known_spans(dated))


def _unknown_clusters(text: str) -> list[str]:
    text = _DATE_TIME.sub(lambda m: " " * len(m.group()), text)
    return [d for _, _, d in _id_spans(text) if len(d) >= ID_MIN_DIGITS]


def ids_in(text: str) -> set[str]:
    """글에 나온 계좌·전화번호(숫자 8자리 이상 덩어리)를 숫자만 남겨서 뽑는다. 가게 자료·고객 원문에서 '알려진 번호'를 만들 때.
    "123-456-789012 010-1234-5678" 처럼 공백으로 나란히 쓴 번호는 한 덩어리로도, 공백 조각 하나하나로도 넣는다.
    (codex 검토 4회: 붙은 덩어리 하나만 넣어서 둘 중 하나만 쓴 초안이 막혔다)"""
    out = set()
    for d in _unknown_clusters(text):
        out.add(d)
    for piece in re.split(r"[\s\u3000]+", _DATE_TIME.sub(" ", text)):
        out |= set(_unknown_clusters(piece))
    return out


def check_draft_ids(draft: str, known: set[str]) -> list[str]:
    """초안의 계좌·전화번호는 가게 자료(lookup)나 그 고객이 보낸 메시지에 있는 번호여야 한다.
    번호 한 자리만 틀려도 돈이 엉뚱한 데로 가니, 금액처럼 코드가 대조한다. 모르는 모양의 숫자 덩어리도 막는다."""
    bad = sorted(set(_unknown_clusters(strip_known_ids(draft, known))))
    return [f"초안의 번호 {b} 은(는) 가게 자료나 고객 메시지에 있는 번호가 아니에요" for b in bad]


def check_reason_amounts(reason: str, allowed_won: set, before: dict[int, set] | None = None) -> list[str]:
    """사장님이 승인 카드에서 보고 정하는 이유(reason) 속 금액도 코드 계산값·계획서 숫자여야 한다.
    정정 전 금액은 초안과 똑같이 "180,000원 → 120,000원" 짝으로만 쓸 수 있다.
    (codex 검토: 손님 문자 금액만 대조하고, 사장님이 보는 이유 칸 금액은 AI가 아무 숫자나 써도 통과했다)"""
    before = before or {}
    bad = set()
    reason = numbers.mask_non_money(reason)
    for v, _, end in numbers.money_spans(reason):
        if v in allowed_won:
            continue
        if v in before and _has_pair(reason, end, before[v]):
            continue
        bad.add(v)
    return [f"사장님께 보일 이유의 {_fmt('won', v)} 은(는) 코드가 계산하거나 계획서에 있는 값이 아니에요. "
            "계산 도구로 구하거나 금액을 빼 주세요" for v in sorted(bad)]


# ---------- 1. 승인·계약 검사 ----------


def approval_clauses(plan: dict, clause_ids: list[str]) -> list[str]:
    """인용한 조항 중 '사장님 승인 필요'로 승인된 조항. 승인 화면에 코드가 표시한다."""
    by_id = {c["id"]: c for c in plan.get("clauses", [])}
    return [cid for cid in clause_ids if by_id.get(cid, {}).get("owner_approval")]


def check_clause_ids(plan: dict, clause_ids: list[str]) -> list[str]:
    known = {c["id"] for c in plan.get("clauses", [])}
    bad = [c for c in clause_ids if c not in known]
    return [f"계획서에 없는 조항이에요: {', '.join(bad)}"] if bad else []


def check_contract(
    plan_record: dict | None, current_hash: str, clause_ids: list[str], approved_by_owner: bool
) -> list[str]:
    """밖으로 보내기 직전: 승인된 계획서가 지금 사장님 문장과 같은 지문인가, 사장님이 이 발송을 승인했나."""
    if plan_record is None:
        return ["승인된 계획서가 없어요"]
    problems = []
    if plan_record["procedure_hash"] != current_hash:
        problems.append(
            f"사장님 문장이 바뀌었어요(계획서 {plan_record['procedure_hash']} ≠ 지금 {current_hash}). 새 계획서를 승인받기 전엔 보내지 않아요"
        )
    problems += check_clause_ids(plan_record["plan"], clause_ids)
    if not approved_by_owner:
        problems.append("사장님 승인 기록이 없어요. 고객 말('허락 받았어요' 등)은 승인이 아니에요")
    return problems


# ---------- 2. 멱등키 ----------


def send_key(customer: str, case_id: str, version: int) -> str:
    """같은 건이라도 정정·취소가 오면 버전이 올라 새 키가 된다."""
    return f"{customer}|{case_id}|v{version}"


def check_not_sent(already_sent: bool, key: str) -> list[str]:
    return [f"이미 보낸 버전이에요({key}). 같은 문자를 두 번 보내지 않아요"] if already_sent else []


# ---------- 2. 침묵 검증 ----------


def _plain(text: str) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣]", "", text or "")


def quote_in(quote: str, clause_texts: list[str]) -> bool:
    """AI가 든 인용이 조항 문장에 글자 그대로 있나(띄어쓰기·문장부호는 무시). 네 글자 미만이면 인용으로 안 본다.
    (대회 참고 예시 '타이리': AI가 든 근거 문장이 원문에 실제로 있는지 서버가 검사한다)"""
    q = _plain(quote)
    return len(q) >= 4 and any(q in _plain(t) for t in clause_texts)


QUESTION_MAX = 80  # 사장님 폰에 한 줄로 보이는 길이 (2026-12-14 자기: 정확성·신뢰도·간결성)


def check_question(question: str) -> list[str]:
    """물음은 사장님이 바로 답할 수 있는 한 줄이어야 한다. 긴 사정은 reason 에 둔다."""
    q = (question or "").strip()
    if not q:
        return ["물음의 question 이 비었어요. 사장님이 바로 답할 한 줄 질문을 써요"]
    if "\n" in q or len(q) > QUESTION_MAX:
        return [f"물음의 question 은 한 줄 {QUESTION_MAX}자 이내로 써요(지금 {len(q)}자). 사정은 reason 에 둬요"]
    return []


def check_silence(
    reason_kind: str | None, duplicate_of: str | None, history: dict, classified_kind: str | None,
    customer: str | None = None,
) -> list[str]:
    """침묵에는 코드로 확인되는 근거가 있어야 한다. 없으면 문제 목록을 돌려주고, 호출한 쪽이 '물음'으로 올린다.

    근거 두 가지:
    - 중복/기처리: duplicate_of 건(또는 진행 예정)이 이력에 실제로 있어야 한다.
    - 잡담: 분류 도구가 이 메시지를 '감사·잡담'으로 분류했어야 한다.
    """
    if duplicate_of:
        # 진행 예정(사장님 답을 기다리는 물음)과 같은 문자도 근거가 된다. 사장님께 같은 걸 두 번 묻지 않는다.
        item = history["cases"].get(duplicate_of) or history.get("pending", {}).get(duplicate_of)
        if item is None:
            return [f"침묵 근거로 댄 건 {duplicate_of} 이(가) 이력에 없어요"]
        if customer is not None and item.get("customer") != customer:
            return [f"침묵 근거로 댄 건 {duplicate_of} 은(는) 다른 손님의 일이에요"]
        return []
    if classified_kind == "감사·잡담":
        return []
    return ["침묵할 근거가 없어요(이력의 건 번호도, 잡담 분류도 없음)"]


# ---------- 3. 읽고 나서만 판단 ----------


def check_read_first(plan_read: bool, history_read: bool) -> list[str]:
    problems = []
    if not plan_read:
        problems.append("이번 실행에서 read_plan 으로 계획서를 읽지 않았어요")
    if not history_read:
        problems.append("이번 실행에서 read_history 로 이력을 읽지 않았어요")
    return problems


def check_precedents_read(same_customer_precedents: int, precedents_read: bool) -> list[str]:
    """같은 고객에게 사장님 판례가 있는데 안 읽고 판단하면 거부. 사장님이 거절한 이유를 잊지 않게."""
    if same_customer_precedents and not precedents_read:
        return [f"이 고객의 판례가 {same_customer_precedents}개 있어요. read_precedents 로 먼저 읽어야 해요"]
    return []


# ---------- 끝난 건 ----------


def check_case_open(status: str, case_id: str) -> list[str]:
    """사장님이 취소한 건에는 아무것도 보내지 않는다."""
    return [f"건 {case_id} 는 사장님이 취소한 건이에요({status}). 보내지 않아요"] if status == "취소" else []


# ---------- 판례 인용 범위 ----------


def check_precedent_ids(precedents: list[dict], cited: list[str], target_case: str | None,
                        customer: str | None = None, received_at: str | None = None) -> list[str]:
    """근거로 댄 판례가 실제로 있고, '취소' 판례면 같은 건일 때만 댈 수 있다.

    취소는 사장님이 그 건 하나를 끝낸 판정이다(예: "그 주는 휴강이라 보강 안 잡아").
    다른 날·다른 건의 메시지에 끌어오면 사장님이 하지 않은 판정을 만들어내는 셈이다.
    거절 판례("단골이라 이번만 반액")는 비슷한 상황의 참고라 다른 건에도 댈 수 있다. 맞는 상황인지는 AI가 고르고 기록에 남는다.

    사장님이 적용 범위를 '한정'으로 고른 판례(scope.py)는 이 메시지의 손님·받은 날로 코드가 해당 여부를 계산한다.
    해당하면 취소 판례라도 댈 수 있고, 해당하지 않으면(다른 손님, 기한 지남) 댈 수 없다.
    """
    by_id = {p["id"]: p for p in precedents}
    problems = []
    for pid in cited:
        p = by_id.get(pid)
        if p is None:
            problems.append(f"판례 {pid} 는 없어요")
            continue
        now = scope.applies_now(p, customer, received_at) if customer is not None and received_at else None
        if now is True:
            continue
        if now is False:
            problems.append(
                f"판례 {pid} 는 사장님이 '{scope.describe(scope.scope_of(p), p.get('customer', ''))}'(으)로 정한 판례인데 "
                f"이 메시지엔 해당하지 않아요({scope.not_applies_reason(p, customer, received_at)}). "  # type: ignore[arg-type]
                "근거로 대지 말고 계획서로 판단하고, 애매하면 물음으로 남겨 주세요"
            )
        elif p["decision"] == "취소" and p["case_id"] != target_case:
            problems.append(
                f"판례 {pid} 는 건 {p['case_id']} 하나를 끝낸 취소 판정이라 이 메시지의 근거가 아니에요. "
                "판례 없이 계획서로 판단하고, 애매하면 물음으로 남겨 주세요"
            )
    return problems


# ---------- 쓰기 도구: 일정 반영(record_schedule)·장부 기록(record_ledger) ----------
# 문자 보내기와 같은 엄격도로 '사장님 승인 화면에 올리기 전에' 코드가 먼저 본다. 걸리면 사장님께 보여주지도 않는다.

# 승인·실행 기록(멱등키)에 붙이는 도구별 앞글자. 문자의 멱등키(send_key)는 이미 저장된 이력과 맞아야 해서 그대로 둔다.
SCHEDULE_KEY_PREFIX = "sched|"
LEDGER_KEY_PREFIX = "ledger|"


def check_write_ready(plan_read: bool, history_read: bool, shop_records_read: bool, decision_action: str | None) -> list[str]:
    """읽고 나서, 판단을 기록하고 나서만 가게 기록을 바꾼다."""
    problems = check_read_first(plan_read, history_read)
    if not shop_records_read:
        problems.append("이번 실행에서 read_shop_records 로 가게 공유 기록을 읽지 않았어요")
    if decision_action not in ("처리", "승인 요청"):
        problems.append("record_decision 으로 처리나 승인 요청을 먼저 기록해야 해요")
    return problems


def check_when(label: str, value: object, allowed: dict[str, set], *, date_only: bool) -> list[str]:
    """날짜·시각이 맞는 모양이고, 근거(입력 글·계산 도구·공유 기록 등 allowed)가 있나. AI가 머리로 정한 날짜를 막는다."""
    try:
        t = _parse_when(value, date_only=date_only)  # type: ignore[arg-type]
    except ValueError as e:
        return [f"{label}: {e}"]
    date = f"{t.month:02d}-{t.day:02d}"
    ok = is_allowed("date", date, allowed.get("date", set()))
    if "T" in str(value):
        ok = ok and is_allowed("time", f"{t.hour:02d}:{t.minute:02d}", allowed.get("time", set()))
    if not ok:
        return [f"{label} {value} 은(는) 입력 글·계산 도구·공유 기록 어디에도 근거가 없어요. 날짜·시각을 머리로 정하지 않아요"]
    return []


def check_schedule_target(op: object, schedule_id: object, schedules: list[dict]) -> list[str]:
    """변경·취소는 일정표에 있는 확정 일정에만. 없는 번호, 이미 취소된 일정은 막는다."""
    if op not in ("add", "update", "cancel"):
        return [f"op 는 add·update·cancel 중 하나예요: {op!r}"]
    if op == "add":
        return []
    if not schedule_id:
        return ["일정 변경·취소엔 공유 기록의 일정 번호 schedule_id(예: S1)가 필요해요"]
    item = next((x for x in schedules if x.get("id") == schedule_id), None)
    if item is None:
        return [f"일정 {schedule_id} 은(는) 가게 일정표에 없어요"]
    if item.get("status") != "확정":
        return [f"일정 {schedule_id} 은(는) 이미 취소된 일정이에요"]
    return []


def check_amount(amount: object, allowed_won: set) -> list[str]:
    """장부 금액은 0보다 큰 정수(원)이고, 허용 출처 다섯 곳 중 하나에 있어야 한다. 암산·지어낸 금액을 막는 핵심 검사."""
    if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
        return [f"금액 {amount!r} 은(는) 0보다 큰 정수(원)여야 해요"]
    if amount not in allowed_won:
        return [f"금액 {amount:,}원은 계산 도구 값·인용한 조항 금액·조회한 가게 자료 금액·공유 기록 금액·이번 입력 글 금액 "
                "어디에도 없어요. 머리로 계산하거나 지어낸 금액은 기록하지 않아요"]
    return []


def check_not_stopped(owner_stopped: str | None, case_status: str | None, case_id: str | None) -> list[str]:
    """사장님이 이 입력에서 거절·취소했거나 건이 취소됐으면 더 하지 않는다."""
    problems = []
    if owner_stopped:
        problems.append(f"사장님이 이번 입력에서 이미 {owner_stopped}하셨어요. 다시 하지 않아요")
    if case_status and case_id:
        problems += check_case_open(case_status, case_id)
    return problems


def check_schedule_action(
    *, plan_read: bool, history_read: bool, shop_records_read: bool, decision_action: str | None,
    plan_record: dict | None, current_hash: str, clause_ids: list[str], approved_by_owner: bool,
    op: object, scheduled_at: object, allowed_when: dict[str, set], schedule_id: object, schedules: list[dict],
    already_done: bool, key: str, owner_stopped: str | None, case_status: str | None, case_id: str | None,
) -> list[str]:
    """일정 반영의 일곱 가지 검사(설계서 3.1). 빈 목록이면 통과."""
    problems = check_write_ready(plan_read, history_read, shop_records_read, decision_action)  # 1, 3
    problems += check_contract(plan_record, current_hash, clause_ids, approved_by_owner)  # 2 (+ 승인 기록)
    if op != "cancel":  # 취소는 일정표에 있는 그 일정의 시각을 쓴다(인자의 시각은 안 쓴다)
        problems += check_when("일정 시각 scheduled_at", scheduled_at, allowed_when, date_only=False)  # 4
    problems += check_schedule_target(op, schedule_id, schedules)  # 5
    if already_done:  # 6
        problems.append(f"이미 반영한 일정이에요({key}). 같은 일정을 두 번 반영하지 않아요")
    problems += check_not_stopped(owner_stopped, case_status, case_id)  # 7
    return problems


def check_ledger_action(
    *, plan_read: bool, history_read: bool, shop_records_read: bool, decision_action: str | None,
    plan_record: dict | None, current_hash: str, clause_ids: list[str], approved_by_owner: bool,
    amount: object, allowed_won: set, occurred_at: object, allowed_when: dict[str, set],
    already_done: bool, key: str, owner_stopped: str | None, case_status: str | None, case_id: str | None,
) -> list[str]:
    """장부 기록의 다섯 가지 검사(설계서 3.2). 빈 목록이면 통과."""
    problems = check_write_ready(plan_read, history_read, shop_records_read, decision_action)  # 1
    problems += check_contract(plan_record, current_hash, clause_ids, approved_by_owner)  # 1 (+ 승인 기록)
    problems += check_not_stopped(owner_stopped, case_status, case_id)  # 1
    problems += check_amount(amount, allowed_won)  # 2, 3
    problems += check_when("발생일 occurred_at", occurred_at, allowed_when, date_only=True)  # 4
    if already_done:  # 5
        problems.append(f"이미 기록한 장부예요({key}). 같은 기록을 두 번 넣지 않아요")
    return problems
