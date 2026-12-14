"""PLAN 7절 가드레일 5종. AI가 어길 수 없게 '도구 안의 코드'가 검사한다 (LLM 없이).

한 줄: AI는 제안하고, 코드가 집행하고, 사장님은 승인한다.

| 우선 | 장치 | 함수 |
|---|---|---|
| 1 | 초안 숫자 대조 | check_draft_numbers |
| 1 | 초안 번호 대조(계좌·전화) | check_draft_ids |
| 1 | 승인·계약 검사 | check_contract, approval_clauses |
| 2 | 멱등키 | send_key, check_not_sent |
| 2 | 침묵 검증 | check_silence |
| 3 | 읽고 나서만 판단 | check_read_first, check_precedents_read |
| + | 판례 인용 범위 | check_precedent_ids |
| + | 끝난 건엔 안 보냄 | check_case_open |

함수는 전부 '문제 목록'(빈 목록이면 통과)을 돌려준다. 도구는 문제가 있으면 실행하지 않고
"거부: ..." 를 AI에게 돌려준다. 그 문장이 그대로 LangSmith trace 에 남는다.
"""

from __future__ import annotations

import re
from fractions import Fraction

from . import numbers

# 초안에서 대조하는 숫자 종류. 퍼센트와 분수는 같은 '비율'로 본다.
CHECKED_KINDS = ("won", "ratio", "count", "date")
# 계산 없이도 늘 쓸 수 있는 값: "1개당 4만 5천 원" 의 1개
ALWAYS_ALLOWED = {"count": {1}}


def _bucket(n: numbers.Num) -> tuple[str, object] | None:
    if n.kind in ("percent", "fraction"):
        return ("ratio", Fraction(n.value))
    if n.kind in ("won", "count", "date"):
        return (n.kind, n.value)
    return None  # 시간 길이·거리는 대조하지 않는다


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
    return str(v)


# ---------- 1. 초안 숫자 대조 ----------


def check_draft_numbers(draft: str, allowed: dict[str, set], before: dict[str, set] | None = None) -> list[str]:
    """초안 속 금액·비율·수량·날짜가 전부 allowed(코드 계산값 + 인용한 계획서 조항의 숫자)에 있어야 한다.

    before 는 정정 전 견적처럼 '지금 받을 돈이 아닌' 코드 계산값이다. 바뀐 걸 말하는 문장
    ("180,000원 → 120,000원", "앞서 안내드린 선금 54,000원은…") 안에서만 허용한다.
    (codex 검토: 옛 금액을 아무 데나 허용하면 "선금 54,000원 입금해 주세요" 같은 잘못된 청구가 통과했다)
    """
    problems = set()
    for sentence in _sentences(draft):
        ok = {k: set(v) for k, v in allowed.items()}
        if before and _CHANGE.search(sentence):
            for k, vs in before.items():
                ok.setdefault(k, set()).update(vs)
        for n in numbers.extract(sentence):
            b = _bucket(n)
            if b and b[1] not in ok.get(b[0], set()) | ALWAYS_ALLOWED.get(b[0], set()):
                problems.add(f"초안의 {_fmt(*b)} 은(는) 코드가 계산하거나 계획서에 있는 값이 아니에요")
    return sorted(problems)


# 문장 나누기: 마침표·물음표·느낌표·줄바꿈. "1.5km" 같은 소수점은 자르지 않는다.
_SPLIT = re.compile(r"(?<!\d)[.!?](?!\d)|\n")
# '바뀐 것'을 말하는 표시. 이게 있는 문장에서만 정정 전 금액을 쓸 수 있다.
_CHANGE = re.compile(r"→|->|원에서|바뀌|바꿔|바꾸|변경|대신|원래|앞서|기존|이전")


def _sentences(text: str) -> list[str]:
    return [s for s in _SPLIT.split(text) if s.strip()]


# ---------- 1. 초안 번호 대조 (계좌·전화번호) ----------

# 계좌·전화번호 후보. 하이픈·점·공백 한 칸·괄호로 끊어 써도 한 번호로 본다:
# "123-456-789012", "010-1234-5678", "01012345678", "123 456 789012", "(010) 9999-8888", "1588-9999".
# 금액("180000000원", "180,000,000원")은 번호가 아니다.
_ID = re.compile(
    r"(?<!\d)(?<!\d,)\(?\d{2,7}\)?(?:[-. ]\(?\d{2,8}\)?){1,4}(?!\d|,\d|\s*(?:원|만|천))"
    r"|(?<!\d)(?<!\d,)\d{9,}(?!\d|,\d|\s*(?:원|만|천))"
)
_SHORT_SERVICE = re.compile(r"^\d{4}-\d{4}$")  # 1588-9999 같은 대표번호(8자리)


def ids_in(text: str) -> set[str]:
    """문장 속 계좌·전화번호를 숫자만 남겨서 뽑는다(표기가 달라도 같은 번호로 본다).
    9자리 미만은 날짜("2026-12-15")·시각과 헷갈려서 빼고, 1588-9999 같은 대표번호 모양만 넣는다."""
    out = set()
    for m in _ID.finditer(text):
        raw = m.group().strip()
        digits = re.sub(r"\D", "", raw)
        if len(digits) >= 9 or _SHORT_SERVICE.match(raw):
            out.add(digits)
    return out


def check_draft_ids(draft: str, known: set[str]) -> list[str]:
    """초안의 계좌·전화번호는 가게 자료(lookup)나 고객이 보낸 메시지에 있는 번호여야 한다.
    번호 한 자리만 틀려도 돈이 엉뚱한 데로 가니, 금액처럼 코드가 대조한다."""
    bad = sorted(ids_in(draft) - known)
    return [f"초안의 번호 {b} 은(는) 가게 자료나 고객 메시지에 있는 번호가 아니에요" for b in bad]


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


def check_silence(
    reason_kind: str | None, duplicate_of: str | None, history: dict, classified_kind: str | None
) -> list[str]:
    """침묵에는 코드로 확인되는 근거가 있어야 한다. 없으면 문제 목록을 돌려주고, 호출한 쪽이 '물음'으로 올린다.

    근거 두 가지:
    - 중복/기처리: duplicate_of 건이 이력에 실제로 있어야 한다.
    - 잡담: 분류 도구가 이 메시지를 '감사·잡담'으로 분류했어야 한다.
    """
    if duplicate_of:
        if duplicate_of not in history["cases"]:
            return [f"침묵 근거로 댄 건 {duplicate_of} 이(가) 이력에 없어요"]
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


def check_precedent_ids(precedents: list[dict], cited: list[str], target_case: str | None) -> list[str]:
    """근거로 댄 판례가 실제로 있고, '취소' 판례면 같은 건일 때만 댈 수 있다.

    취소는 사장님이 그 건 하나를 끝낸 판정이다(예: "그 주는 휴강이라 보강 안 잡아").
    다른 날·다른 건의 메시지에 끌어오면 사장님이 하지 않은 판정을 만들어내는 셈이다.
    거절 판례("단골이라 이번만 반액")는 비슷한 상황의 참고라 다른 건에도 댈 수 있다. 맞는 상황인지는 AI가 고르고 기록에 남는다.
    """
    by_id = {p["id"]: p for p in precedents}
    problems = []
    for pid in cited:
        p = by_id.get(pid)
        if p is None:
            problems.append(f"판례 {pid} 는 없어요")
        elif p["decision"] == "취소" and p["case_id"] != target_case:
            problems.append(
                f"판례 {pid} 는 건 {p['case_id']} 하나를 끝낸 취소 판정이라 이 메시지의 근거가 아니에요. "
                "판례 없이 계획서로 판단하고, 애매하면 물음으로 남겨 주세요"
            )
    return problems
