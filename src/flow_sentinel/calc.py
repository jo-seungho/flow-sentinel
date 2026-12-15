"""숫자 계산 (LLM 없이). PLAN 6절: "숫자와 사실은 코드".

AI는 어떤 계산을 할지와 기준값(계획서 조항에서 읽은 것)만 고른다. 계산 자체는 여기서 한다.
기준값이 계획서에 정말 있는지는 judge_tools.py 가 numbers.py 로 확인한다.

업종 이름이 들어간 함수는 없다. 꽃집 견적도, 학원 환불도 '단가표로 합계', '진도에 따른 환불 비율',
'두 시각 사이 시간'이라는 일반 계산으로 푼다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from fractions import Fraction


def _won(x: Fraction | int) -> int:
    """원 단위로 내림. 돈은 손님에게 불리하게 올리지 않는다."""
    return int(Fraction(x) // 1)


# ---------- 견적: 단가표 × 수량 + 배달 + 선금 ----------


@dataclass
class Quote:
    lines: list[dict]  # [{"name", "qty", "unit_price", "amount"}]
    subtotal: int
    delivery: str  # "무료" | "반경 밖" | "유료(금액은 계획서에 없음)" | "배달 안 함"
    deposit: int  # 0 이면 선금 없음
    deposit_rule: str
    problems: list[str] = field(default_factory=list)

    def numbers(self) -> dict[str, int]:
        """초안에 나와도 되는 금액들 (가드레일 1 이 이 값과 대조한다)."""
        out = {"합계": self.subtotal}
        for ln in self.lines:
            out[f"{ln['name']} 단가"] = ln["unit_price"]
            out[f"{ln['name']} 금액"] = ln["amount"]
        if self.deposit:
            out["선금"] = self.deposit
        return out


def quote(
    items: list[dict],
    price_table: list[dict],
    *,
    distance_km: float | None,
    radius_km: float | None,
    free_over: int | None,
    deposit_over: int | None,
    deposit_rate: Fraction | None,
) -> Quote:
    """items=[{"name","qty"}], price_table=[{"name","unit_price","stock"}].

    선금: 합계가 deposit_over 를 '넘으면'(초과) deposit_rate 만큼. 딱 같으면 안 받는다.
    배달: distance_km 가 없으면 배달 안 함. 반경 밖이면 "반경 밖". 반경 안이고 free_over 이상이면 무료.
    """
    prices = {p["name"]: p for p in price_table}
    lines, problems = [], []
    for it in items:
        p = prices.get(it["name"])
        if p is None:
            problems.append(f"'{it['name']}'은(는) 단가표에 없다 (있는 것: {', '.join(prices)})")
            continue
        qty = int(it["qty"])
        if qty > p.get("stock", qty):
            problems.append(f"'{it['name']}' 재고 {p['stock']}개 < 주문 {qty}개")
        lines.append({"name": it["name"], "qty": qty, "unit_price": p["unit_price"], "amount": p["unit_price"] * qty})
    subtotal = sum(ln["amount"] for ln in lines)

    if distance_km is None:
        delivery = "배달 안 함"
    elif radius_km is not None and distance_km > radius_km:
        delivery = "반경 밖"
    elif free_over is not None and subtotal >= free_over:
        delivery = "무료"
    else:
        delivery = "유료(금액은 계획서에 없음)"

    deposit, rule = 0, "선금 기준 없음"
    if deposit_over is not None and deposit_rate is not None:
        if subtotal > deposit_over:
            deposit = _won(subtotal * deposit_rate)
            rule = f"{subtotal:,}원 > {deposit_over:,}원 → 선금 {float(deposit_rate) * 100:g}%"
        else:
            rule = f"{subtotal:,}원 ≤ {deposit_over:,}원 → 선금 없음"
    return Quote(lines, subtotal, delivery, deposit, rule, problems)


def diff_quotes(old: Quote, new: Quote) -> list[str]:
    """정정 전후 견적에서 바뀐 숫자만."""
    out = []
    if old.subtotal != new.subtotal:
        out.append(f"합계 {old.subtotal:,}원 → {new.subtotal:,}원")
    if old.deposit != new.deposit:
        a = f"{old.deposit:,}원" if old.deposit else "없음"
        b = f"{new.deposit:,}원" if new.deposit else "없음"
        out.append(f"선금 {a} → {b}")
    if old.delivery != new.delivery:
        out.append(f"배달 {old.delivery} → {new.delivery}")
    return out


# ---------- 비율 금액: 이미 계산한 금액 × 조항의 비율 ----------


@dataclass
class Share:
    base: int
    rate: Fraction
    amount: int
    rule: str


def share(base: int, rate: Fraction) -> Share:
    """base 원의 rate 만큼 (원 단위 내림). 예: 선금 54,000원의 1/2 → 27,000원.
    업종과 상관없이 '선금 반액 환불', '수업료 30% 할인' 같은 계산을 다 이걸로 한다."""
    if base < 0 or not 0 <= rate <= 1:
        raise ValueError(f"금액·비율이 이상하다: {base}, {rate}")
    amt = _won(base * rate)
    return Share(base, rate, amt, f"{base:,}원 × {float(rate) * 100:g}% = {amt:,}원")


# ---------- 더하기: 견적 합계 + 배달비 같은 금액 합 ----------


@dataclass
class Sum:
    total: int
    rule: str


def add(amounts: list[int]) -> Sum:
    """금액들을 더한다. 예: 180,000원 + 5,000원 = 185,000원."""
    total = sum(amounts)
    return Sum(total, " + ".join(f"{a:,}원" for a in amounts) + f" = {total:,}원")


# ---------- 환불: 진도(지난 비율)에 따른 환불 비율 ----------


@dataclass
class Bracket:
    """진도가 [start, end) 안이면 paid × rate 를 돌려준다. 마지막 구간은 end 를 포함한다."""

    start: Fraction
    end: Fraction
    rate: Fraction


@dataclass
class Refund:
    progress: Fraction
    amount: int | None  # None 이면 계획서에 없는 구간 → 사장님께 물어야 한다
    rule: str


def refund(paid: int, done: int, total: int, brackets: list[Bracket]) -> Refund:
    if total <= 0 or not 0 <= done <= total:
        raise ValueError(f"진도 숫자가 이상하다: {done}/{total}")
    p = Fraction(done, total)
    for i, b in enumerate(sorted(brackets, key=lambda b: b.start)):
        last = i == len(brackets) - 1
        if b.start <= p < b.end or (last and p == b.end):
            amt = _won(paid * b.rate)
            return Refund(p, amt, f"진도 {done}/{total}({float(p):.0%}) → {b.start}~{b.end} 구간, 납부액의 {b.rate} = {amt:,}원")
    return Refund(p, None, f"진도 {done}/{total}({float(p):.0%})에 맞는 구간이 계획서에 없다")


# ---------- 시간: 두 시각 사이 + 다음 요일·시각 ----------

WEEKDAYS = ["월", "화", "수", "목", "금", "토", "일"]


@dataclass
class Gap:
    hours: float
    meets: bool
    rule: str


def time_gap(start: datetime, end: datetime, min_hours: float) -> Gap:
    """start 에서 end 까지가 min_hours 이상인가. 딱 같으면 충족(“24시간 전에 말한 것”)."""
    h = (end - start).total_seconds() / 3600
    ok = h >= min_hours
    return Gap(h, ok, f"{start:%m-%d %H:%M} → {end:%m-%d %H:%M} = {h:.1f}시간, 기준 {min_hours:g}시간 {'이상' if ok else '미만'}")


def shift_date(base: datetime, days: int, hhmm: str | None = None) -> datetime:
    """base 에서 days 일 앞뒤. hhmm 을 주면 그 시각으로 맞춘다. 예: 배달 12/15 15시, -1일, 18:00 → 12/14 18:00."""
    t = base + timedelta(days=days)
    if hhmm:
        h, m = map(int, hhmm.split(":"))
        t = t.replace(hour=h, minute=m, second=0, microsecond=0)
    return t


def next_weekday_time(after: datetime, weekday: str, hhmm: str) -> datetime:
    """after 이후(같은 날 포함, 지난 시각이면 다음 주) 처음 오는 '그 요일 그 시각'."""
    wd = WEEKDAYS.index(weekday)
    h, m = map(int, hhmm.split(":"))
    days = (wd - after.weekday()) % 7
    cand = (after + timedelta(days=days)).replace(hour=h, minute=m, second=0, microsecond=0)
    if cand <= after:
        cand += timedelta(days=7)
    return cand
