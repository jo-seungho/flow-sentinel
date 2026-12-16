"""한국어 문장에서 숫자를 뽑는다 (LLM 없이, 정규식만).

두 군데서 쓴다.
1) 계산 도구: AI가 "15만 원 넘으면 선금 30%" 같은 기준값을 넘기면, 그 값이 승인된 계획서 조항에
   정말 적혀 있는지 확인한다. 계획서에 없는 기준으로 계산하는 걸 막는다.
2) 발송 가드레일: 초안 문장 속 금액·비율·날짜·수량을 다시 뽑아 코드가 계산한 값과 대조한다.

뽑는 종류(kind)
    won       금액. "15만원", "15만 원", "150,000원", "5천원", "18만"
    percent   비율. "30%", "30프로", "30퍼센트"
    fraction  분수. "3분의1", "1/3", "절반", "반 지나면", "반액"  (빗금은 아래 '날짜' 규칙에 안 걸릴 때만 분수)
    hours     시간 길이. "24시간", "2시간"
    km        거리. "3키로", "3km"
    count     수량. "2개", "4다발", "10송이", "2명", "3마리", "2병", "3박스", "12인분", "최대 4인" 같은 일반 세는 말.
              '분'은 시간("30분")과 겹쳐서 수량으로 안 본다.
    date      날짜. "12월 15일" → "12-15". 빗금 "12/15", "1/20(수)" 도 날짜로 본다.
              빗금 a/b 는 진분수 모양(a < b ≤ 12)이고 뒤에 요일이 안 붙으면 분수("1/3", "3/8"), 아니면 날짜.
              (실제 실행에서 "12/15" 가 80%로 잘못 읽혀 정상 초안이 막혔던 것을 고침)
              "2026-12-16", "2026.12.16" 도 "12-16". 달 없이 "15일"만 쓰면 "??-15"(어느 달이든 15일).
              (G13: 막힌 "12/16"을 AI가 표기만 바꿔 다시 올려 통과한 적이 있다. 표기를 바꿔도 같은 날짜로 읽는다)
    days      기간의 일수. "7일 이내" → 7, "3일 전까지" → 3, "15일 전까지 입금" → 15.
              '일' 뒤에 간·동안·안·뒤·후·전·만·이내·째·마다·치·분이 붙으면 날짜가 아니라 며칠인지다.
    time      시각. "오후 3시" → "15:00", "오전 10시 반" → "10:30", "저녁 7시" → "19:00", "15:00" → "15:00".
              오전·오후 없이 "3시"만 쓰면 "03:00|15:00"(둘 중 하나). 대조는 guardrails 가 한다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True)
class Num:
    kind: str
    value: object  # int(원·개), Fraction(비율·분수), str(날짜 "MM-DD")


_N = r"\d[\d,]*"


def _int(s: str | None) -> int:
    return int(s.replace(",", "")) if s else 0


# "1만 5천 원", "15만원", "5천원", "150,000원", "18만" (만 뒤에 원이 없어도 금액으로 본다)
_WON = re.compile(
    rf"(?:(?P<man>{_N})\s*만\s*)?(?:(?P<cheon>{_N})\s*천\s*)?(?:(?P<one>{_N})\s*)?(?P<won>원)?"
)
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|퍼센트|프로)")
_FRAC_KO = re.compile(r"(\d+)\s*분\s*의\s*(\d+)")  # 3분의1 = 1/3
_FRAC_SLASH = re.compile(r"(?<![\d/])(\d+)\s*/\s*(\d+)(?![\d/])")
# 시각·기간·학급의 '반'은 비율이 아니다: "6시 반", "1시간 반", "두 달 반", "3반", "A반", "반 친구들".
# (12/14 30명 시험 3차 G03-M4: "6시 반 시작은 어려워요" 초안이 1/2로 읽혀 막혔다)
_HALF = re.compile(r"절반|반액|(?<![가-힣0-9A-Za-z])반(?=\s|이|을|은|도|만|지|$)(?!\s*친구)")
# 수가 앞에 붙은 시각·기간의 '반'("10시 반", "한 시간 반", "두 달 반")은 _HALF 보기 전에 지운다.
# 수가 없으면 지우지 않는다: "취소 시 반만 환불"의 '시'는 '~할 때'라 그 '반'은 비율이다.
_TIME_HALF = re.compile(r"(?:\d+|(?<![가-힣])(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉|열))\s*(?:시간|개월|시|달|년|주)\s*반")
# 홀로 쓴 '반'을 비율로 읽을지. 비율을 놓치면 검사 없이 손님에게 나가고, 잘못 읽으면 AI가 다시 쓰면 된다.
# 그래서 놓침을 막는 쪽을 먼저 둔다.
# 1) '절반'·'반액'은 늘 비율, 2) '반만'도 늘 비율("당일 취소는 반만 가능해요"),
# 3) 학급 문맥("반 배정", "반 변경", "반을 옮기면", "반을 정해")이면 비율이 아니고,
# 4) 그 밖의 '반'은 글 전체에 돈 낱말이 있으면 비율이다. 환불 안내는 돈 낱말이 앞 문장에 있을 때가 많다.
# 금지 낱말을 하나씩 늘리는 대신 이 순서로 가른다(전에 '시 + 반'을 막았다가 '취소 시 반만 환불'을 놓쳤다).
# '자료'의 '료', '안내요'의 '내요'처럼 다른 낱말 속 글자는 돈 낱말이 아니다.
_MONEY_WORDS = re.compile(r"환불|돌려|금액|값|가격|요금|비용|(?<!자)료|선금|잔금|돈|결제|할인|납부|\d\s*원|만\s*원|"
                          r"(?<!안)(?:내면|내시면|내셔|내요|낼|내야|내고)")
# '반' 바로 뒤가 학급 일을 말하는 일반 낱말이면 학급이다
_CLASS_AFTER = re.compile(r"\s*(?:배정|변경|편성|이동|수업|친구)|\s*(?:을|은|이|도)?\s*(?:옮기|옮겨|정해|정하|바꾸|바꿔)")


def _half_is_ratio(text: str) -> bool:
    money = bool(_MONEY_WORDS.search(text))
    for m in _HALF.finditer(text):
        if m.group() in ("절반", "반액"):
            return True
        after = text[m.end():m.end() + 8]
        if after.startswith("만"):
            return True
        if _CLASS_AFTER.match(after):
            continue
        if money:
            return True
    return False
_HOURS = re.compile(r"(\d+)\s*시간")
_KM = re.compile(r"(\d+(?:\.\d+)?)\s*(?:km|키로|킬로)", re.IGNORECASE)
# 업종 낱말이 아닌 일반 세는 말. 뒤에 다른 낱말이 붙어 뜻이 바뀌는 것("장미", "회원", "잔금")은 뺀다.
# '인'(사람 수, "기준 2인 / 최대 4인")은 뒤가 낱말 끝이거나 조사·"인당"·"인용"·"인실" 같은 말일 때만 센다.
# "인원", "인증"처럼 다른 낱말의 앞 글자면 세지 않는다. (30명 시험 C04: 조항 "최대 4인"과 초안 "4명"이 안 맞아 막혔다)
_COUNT_UNIT = (r"(?:개|다발|송이|켤레|인분|마리|박스|상자|명(?!함)|병|장(?!미|소)|잔(?!금|액)|"
               r"건(?!강|물)|회(?!원|의|사)|판(?!매)|벌|"
               r"인(?=$|[^가-힣]|이|은|을|의|도|만|씩|당|용|실|석|까지|부터|기준|이상|이하|초과|미만))")
_COUNT = re.compile(rf"(?<!\d)(?<!\d,)(\d{{1,3}}(?:,\d{{3}})+|\d+)\s*{_COUNT_UNIT}")
# 한글로 쓴 수량: "세 명", "두 개", "한 벌". 손님 문자에서만 읽는다(초안 검사엔 안 쓴다).
# '달'·'시'·'번'은 세는 말 목록에 없어 "두 달", "세 시", "한 번"은 안 읽는다. "두 개월"도 기간이라 뺀다.
_NATIVE = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}
_NATIVE_COUNT = re.compile(rf"(?<![가-힣])({'|'.join(_NATIVE)})\s*{_COUNT_UNIT}(?!월)")
_DATE = re.compile(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일")
_WEEKDAY_AFTER = re.compile(r"\s*\(?\s*[월화수목금토일](?:요일)?\s*\)?")
# 연도가 붙은 날짜: 2026-12-16, 2026.12.16, 2026/12/16, 2026. 12. 16
_YMD = re.compile(r"(?<!\d)\d{4}\s*[-./]\s*(\d{1,2})\s*[-./]\s*(\d{1,2})(?!\d)")
# 달 없이 날만: "15일". "3일 안에", "15일 전까지" 처럼 기간을 말하는 것은 뺀다.
_DAY_AFTER = r"\s*(?:간|동안|안|뒤|후|전|만|이내|째|마다|치|분)"
_DAY_ONLY = re.compile(rf"(?<![\d.])(\d{{1,2}})\s*일(?!{_DAY_AFTER})")
# 기간의 일수: "7일 이내", "3일 전까지", "15일 전까지 입금". 날짜가 아니라 며칠인지를 말한다(위 '날만'과 반대쪽).
_DAYS = re.compile(rf"(?<![\d.])(\d{{1,3}})\s*일(?={_DAY_AFTER})")
# 시각: "오후 3시", "3시 30분", "10시 반", "15시". '시간'(길이)은 뺀다.
_MERIDIEM_AM = ("오전", "아침", "새벽")
_MERIDIEM_PM = ("오후", "낮", "저녁", "밤")
_CLOCK = re.compile(r"(?:(?P<mer>오전|오후|아침|새벽|낮|저녁|밤)\s*)?(?<!\d)(?P<h>\d{1,2})\s*시(?!간)"
                    r"(?:\s*(?P<m>\d{1,2})\s*분|\s*(?P<half>반))?")
_HHMM = re.compile(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])")


def _clock_value(mer: str | None, h: int, m: int) -> str | None:
    """시각 하나를 "HH:MM" 로. 오전·오후가 없고 1~11시면 "HH:MM|HH:MM"(둘 중 하나)."""
    if not (0 <= h <= 24 and 0 <= m < 60):
        return None
    if mer == "밤" and h == 12:  # 밤 12시는 자정이다. 낮·오후 12시는 정오
        return f"00:{m:02d}"
    if mer in _MERIDIEM_PM and h < 12:
        return f"{h + 12:02d}:{m:02d}"
    if mer in _MERIDIEM_AM:
        return f"{h % 12:02d}:{m:02d}"
    if mer is None and 1 <= h <= 11:
        return f"{h:02d}:{m:02d}|{h + 12:02d}:{m:02d}"
    return f"{h % 24:02d}:{m:02d}"


def _slash_is_date(a: int, b: int, after: str) -> bool:
    if not (1 <= a <= 12 and 1 <= b <= 31):
        return False
    proper_small = a < b <= 12  # 1/3, 2/3, 1/2, 3/8 같은 비율 모양
    return (not proper_small) or bool(_WEEKDAY_AFTER.match(after))


# 쉼표로 천 단위를 끊은 숫자("90,000"). 원이 없어도 뒤에 다른 단위가 안 붙으면 금액으로 본다.
_THOUSANDS = re.compile(r"\d{1,3}(?:,\d{3})+")
# 숫자 바로 뒤에 오면 금액이 아닌 단위 (쉼표 숫자를 금액으로 볼지 가를 때)
_OTHER_UNIT = re.compile(r"\s*(?:%|퍼센트|프로|km|키로|킬로|시간|시|분|초|일|월|년|호|층|번|등|위|점|"
                         r"개|다발|송이|명|마리|병|박스|상자|장|잔|건|회|판|벌|켤레|인분|권|대|쌍|통|봉|팩|세트|줄)",
                         re.IGNORECASE)


def money_spans(text: str) -> list[tuple[int, int, int]]:
    """금액과 그 위치: [(값, 시작, 끝)]. 정정 전 금액이 '→ 새 금액' 바로 앞에 있는지 볼 때 쓴다."""
    out = []
    for m in _WON.finditer(text):
        man, cheon, one, won = m.group("man"), m.group("cheon"), m.group("one"), m.group("won")
        end = m.end()
        if man is None and cheon is None and one is not None and won is None:
            # 단위 없는 숫자("2개"의 2, "3시"의 3)는 금액이 아니다. 단 "90,000" 처럼 쉼표로 끊은 천 단위 숫자는
            # 뒤에 다른 단위가 없으면 금액이다 ("선금 90,000 입금해 주세요")
            digits = one.rstrip(",")
            if not _THOUSANDS.fullmatch(digits) or _OTHER_UNIT.match(text, m.start("one") + len(digits)):
                continue
            end = m.start("one") + len(digits)
        elif man is None and cheon is None and one is None:
            continue
        elif one is not None and won is None:
            # 만 뒤에 원 없이 붙은 숫자. "1만 5000", "5만 4,000" 처럼 천 단위 숫자(1000~9999)이고 뒤에 다른 단위·번호
            # 기호가 없으면 더한다. "15만 3개", "9만 3시까지" 처럼 다른 단위가 붙거나 작은 수면 만·천까지만 금액이다.
            digits = one.rstrip(",")
            after = m.start("one") + len(digits)
            thousands = (len(digits.replace(",", "")) == 4 or _THOUSANDS.fullmatch(digits)) and _int(digits) < 10000
            if man and not cheon and thousands and not _OTHER_UNIT.match(text, after) \
                    and not re.match(r"\s*[-.:\d]", text[after:after + 2]):
                end = after
            else:
                one, end = None, m.start("one")
        v = _int(man) * 10000 + _int(cheon) * 1000 + _int(one)
        if v > 0:
            out.append((v, m.start(), end))
    return out


def mask_non_money(text: str) -> str:
    """비율·수량·'N월 N일' 자리를 같은 길이의 공백으로 가린다. 위치는 그대로라 money_spans 와 같이 쓴다.
    (codex 검토 4회: "총액 99만\n30%" 에서 99만과 다음 줄 30을 한 금액 후보로 읽고 통째로 버렸다)"""
    for pat in (_DATE, _PERCENT, _COUNT):
        text = pat.sub(lambda m: " " * len(m.group()), text)
    return text


def _money(text: str) -> set[int]:
    return {v for v, _, _ in money_spans(text)}


def extract(text: str) -> set[Num]:
    """문장 속 숫자를 종류별로 전부 뽑는다."""
    nums: set[Num] = set()
    for m in _YMD.finditer(text):
        nums.add(Num("date", f"{int(m.group(1)):02d}-{int(m.group(2)):02d}"))
    for m in _HHMM.finditer(text):
        nums.add(Num("time", f"{int(m.group(1)):02d}:{m.group(2)}"))
    # 날짜·시각 숫자가 다른 종류로 잘못 잡히지 않게 지운다
    plain = _HHMM.sub(" ", _DATE.sub(" ", _YMD.sub(" ", text)))
    for m in _CLOCK.finditer(plain):
        minute = 30 if m.group("half") else int(m.group("m") or 0)
        v = _clock_value(m.group("mer"), int(m.group("h")), minute)
        if v:
            nums.add(Num("time", v))
    for m in _DAY_ONLY.finditer(plain):
        if 1 <= int(m.group(1)) <= 31:
            nums.add(Num("date", f"??-{int(m.group(1)):02d}"))
    for m in _DAYS.finditer(plain):
        nums.add(Num("days", int(m.group(1))))
    for v in _money(_COUNT.sub(" ", _PERCENT.sub(" ", plain))):
        nums.add(Num("won", v))
    for m in _PERCENT.finditer(plain):
        nums.add(Num("percent", Fraction(m.group(1)) / 100))
    for m in _FRAC_KO.finditer(plain):
        nums.add(Num("fraction", Fraction(int(m.group(2)), int(m.group(1)))))
    for m in _FRAC_SLASH.finditer(plain):
        a, b = int(m.group(1)), int(m.group(2))
        if _slash_is_date(a, b, plain[m.end():m.end() + 6]):
            nums.add(Num("date", f"{a:02d}-{b:02d}"))
        elif b:
            nums.add(Num("fraction", Fraction(a, b)))
    if _half_is_ratio(_TIME_HALF.sub(" ", plain)):
        nums.add(Num("fraction", Fraction(1, 2)))
    for m in _HOURS.finditer(plain):
        nums.add(Num("hours", int(m.group(1))))
    for m in _KM.finditer(plain):
        nums.add(Num("km", Fraction(m.group(1))))
    for m in _COUNT.finditer(plain):
        nums.add(Num("count", _int(m.group(1))))
    for m in _DATE.finditer(text):
        nums.add(Num("date", f"{int(m.group(1)):02d}-{int(m.group(2)):02d}"))
    return nums


def native_counts(text: str) -> set[int]:
    """한글로 쓴 수량("어른 세 명", "작은방 두 개")의 값. 손님 문자의 수량을 초안에서 숫자로 옮겨 쓸 수 있게 한다."""
    return {_NATIVE[m.group(1)] for m in _NATIVE_COUNT.finditer(text)}


def ratios(text: str) -> set[Fraction]:
    """비율로 쓸 수 있는 값: 퍼센트와 분수를 같은 바구니에 (30% = 3/10)."""
    return {n.value for n in extract(text) if n.kind in ("percent", "fraction")}


def of_kind(text: str, kind: str) -> set:
    return {n.value for n in extract(text) if n.kind == kind}
