"""사람 눈에 보이는 조항 이름과 판례 이름을 정하는 곳 (화면·매뉴얼·터미널이 모두 여기를 쓴다).

꽃집 장면으로 보면
------------------
계획서 조항의 내부 번호는 C1, C2 다. 판단 기록·근거 검사·판례의 clause_ids 는 계속 이 번호로 주고받는다.
사장님 눈에는 번호 대신 AI 가 계획서를 만들 때 붙인 짧은 이름("선금 받기", "당일 취소")이 보인다.
이름이 없는 옛 계획서는 "규칙 3"처럼 보인다. 판례 P3 은 "3번 판례"로 보인다.

- 이름은 코드가 정한다. title 이 있으면 그것, 없으면 "규칙 N"(조항 번호 순서로 센 차례).
- 한 계획서 안에서 이름이 겹치면 뒤에 숫자를 붙여 가른다("당일 취소 2"). AI 를 다시 부르지 않는다.
- AI 가 쓴 글(판단 이유 등) 속의 "C7" 은 보여 줄 때만 이름으로 바꾼다. 저장된 기록은 고치지 않는다.
"""

from __future__ import annotations

import re

GONE = "지금 계획서에 없는 규칙"  # 사장님 결정·판단이 댄 번호가 지금 계획서에 없을 때


def _number(cid: str) -> int | None:
    m = re.fullmatch(r"[A-Za-z]*(\d+)", cid or "")
    return int(m.group(1)) if m else None


def clause_labels(plan: dict | None) -> dict[str, str]:
    """계획서 한 벌의 {조항 번호: 사람이 읽는 이름}.

    "규칙 N" 의 N 은 조항 번호(C1, C2 …)의 숫자 순서로 센 차례다. 보통은 계획서 안 순서와 같고,
    AI 가 조항 순서를 바꿔 내도 같은 조항은 같은 "규칙 N" 으로 남는다. 번호에 숫자가 없으면 계획서 안 순서."""
    clauses = [c for c in (plan or {}).get("clauses", []) if isinstance(c, dict) and c.get("id")]
    order = sorted(range(len(clauses)), key=lambda i: (_number(str(clauses[i]["id"])) is None,
                                                        _number(str(clauses[i]["id"])) or 0, i))
    rank = {i: n for n, i in enumerate(order, 1)}
    labels: dict[str, str] = {}
    used: set[str] = set()
    for i, c in enumerate(clauses):
        base = " ".join(str(c.get("title") or "").split()) or f"규칙 {rank[i]}"
        name, n = base, 2
        while name in used:  # 겹치면 뒤에 숫자를 붙인다 (당일 취소 → 당일 취소 2)
            name, n = f"{base} {n}", n + 1
        used.add(name)
        labels.setdefault(str(c["id"]), name)
    return labels


def clause_label(plan: dict | None, clause_id: str) -> str:
    """조항 번호 하나의 이름. 그 계획서에 없는 번호면 '지금 계획서에 없는 조항'."""
    return clause_labels(plan).get(clause_id, GONE)


def precedent_label(pid: str) -> str:
    """판례 번호를 사람 말로: P3 → '3번 결정'(화면 이름 '사장님 결정'). 꼴이 다르면 그대로."""
    return f"{pid[1:]}번 결정" if re.fullmatch(r"P\d+", pid or "") else pid


# ---------------------------------------------------------------- 글 속 번호를 이름으로

# 받침이 있는 꼴 → 받침이 없는 꼴. 이름 끝 글자에 맞춰 둘 중 하나로 맞춘다.
_PAIRS = {"이에요": "예요", "으로": "로", "이라": "라", "이고": "고", "이랑": "랑",
          "은": "는", "을": "를", "과": "와", "이": "가"}
_BACK = {v: k for k, v in _PAIRS.items()}
# 숫자로 끝나는 이름("규칙 3")은 읽는 소리로 받침을 본다: 영 일 이 삼 사 오 육 칠 팔 구
_DIGIT_BATCHIM = {"0": True, "1": True, "2": False, "3": True, "4": False, "5": False,
                  "6": True, "7": True, "8": True, "9": False}
_DIGIT_RIEUL = {"1", "7", "8"}
_PARTICLE = (r"(이에요|예요|으로|로|이라|이고|이랑| ?이\(가\)| ?은\(는\)| ?을\(를\)"
             r"|(?:은|는|을|를|과|와|이|가|라|고|랑)(?![가-힣]))?")


def _final(name: str) -> tuple[bool, bool]:
    """(받침이 있나, 그 받침이 ㄹ 인가)."""
    ch = name.rstrip("’'\" ")[-1:] if name else ""
    if ch.isdigit():
        return _DIGIT_BATCHIM[ch], ch in _DIGIT_RIEUL
    if "가" <= ch <= "힣":
        jong = (ord(ch) - 0xAC00) % 28
        return jong != 0, jong == 8
    return False, False


def _particle(name: str, p: str) -> str:
    if not p:
        return ""
    batchim, rieul = _final(name)
    p = p.strip()
    if p in ("이(가)", "은(는)", "을(를)"):
        p = p[0]  # 받침 있는 꼴로 놓고 아래에서 맞춘다
    full = _BACK.get(p, p)  # 받침 있는 꼴
    if full == "으로":
        return "으로" if batchim and not rieul else "로"
    return full if batchim else _PAIRS.get(full, full)


def name_clauses(text: str | None, labels: dict[str, str]) -> str | None:
    """글 속 조항 번호를 ‘이름’으로: '조항 C4에 따라' → '조항 ‘당일 취소’에 따라', 'C2는' → '‘규칙 2’는'.
    labels 에 없는 C 번호도 사람 눈에 번호가 남지 않게 '지금 계획서에 없는 조항'으로 바꾼다."""
    if not text:
        return text
    pat = re.compile(r"(?<![A-Za-z0-9])(C\d+)(?![A-Za-z0-9])" + _PARTICLE)

    def sub(m: re.Match) -> str:
        name = labels.get(m.group(1), GONE)
        return f"‘{name}’" + _particle(name, m.group(2) or "")

    return pat.sub(sub, text)


# ---------------------------------------------------------------- 글 속 낱말을 사장님 말로 (카드 35 후속)

# 엔진·AI 가 쓴 글에 남는 만든 사람의 말 → 화면 낱말. 저장된 기록과 AI 에게 가는 글은 그대로 두고 보여 줄 때만 바꾼다.
WORDS = {"판례": "사장님 결정", "조항": "규칙", "고객": "손님", "코드": "프로그램"}
_WORD_RE = re.compile(r"(?<![가-힣])(" + "|".join(WORDS) + r")" + _PARTICLE)
_PLAN_N = re.compile(r"(?:계획서 )?(?<![0-9])(\d+)안(?![가-힣])" + _PARTICLE)


def particle(name: str, p: str) -> str:
    """이름 끝 받침에 맞춘 조사 (은/는, 이/가, 을/를, 과/와, 으로/로 …)."""
    return _particle(name, p or "")


def plain_words(text: str | None) -> str | None:
    """'판례 P1은'·'조항'·'고객'·'코드'·'계획서 2안' 같은 말을 보여 줄 때만 사장님 말로 바꾼다.
    번호(F1·P1·C1)는 먼저 다른 함수가 바꾼 뒤에 부른다. '조항 ‘당일 취소’' 처럼 이름 앞에 붙은 '조항'은 뺀다."""
    if not text:
        return text
    text = re.sub(r"(?<![가-힣])(?:조항|규칙) (?=‘)", "", text)

    def word(m: re.Match) -> str:
        new = WORDS[m.group(1)]
        return new + _particle(new, m.group(2) or "")

    def plan(m: re.Match) -> str:
        new = f"{m.group(1)}번째 계획서"
        return new + _particle(new, m.group(2) or "")

    return _PLAN_N.sub(plan, _WORD_RE.sub(word, text))
