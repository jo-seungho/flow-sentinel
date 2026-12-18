# 처음 보는 사장님 시험셋(data/testset)을 지금 엔진 그대로 돌리고 criteria.md 기준으로 채점하는 스크립트
"""처음 보는 사장님 시험.

장면으로 보면
------------
G01 동네 카페 사장님은 "단체주문이나 픽업 문의 오면 챙겨주세요..." 몇 문장만 적었다.
이 스크립트는 그 문장으로 빈 가게를 하나 만들고,
  1) 계획서 에이전트가 계획서 초안과 사례 질문 3개를 만들고,
  2) 가짜 사장님(엔진에 있는 fake_owner)이 '사장님_머릿속_답'만 보고 답하고,
  3) 계획서를 승인한 뒤,
  4) 손님 문자 5통을 순서대로 판단 에이전트에 넣는다(초안은 받아 적기만 하고 안 보낸다).
그리고 data/testset/criteria.md 의 네 조건(①계획서 ②빈틈 질문 ③행동 4/5 ④금액 근거)으로 채점한다.

엔진 코드는 고치지 않는다. 판단 세션의 계산 장부(ledger)를 보려고 runner.new_session 만 감싼다(읽기만 함).

실행 예
    uv run python scripts/testset_eval.py --only G01,G02,G03            # 키는 저장소 루트 .env (다른 곳이면 --env)
    uv run python scripts/testset_eval.py --rescore results/testset/<폴더>   # 다시 돌리지 않고 채점만
    uv run python scripts/testset_eval.py --quality results/testset/<폴더>   # 물음·초안 글 품질 (참고 숫자, 채점 AI 부름)
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import threading
import traceback
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from flow_sentinel import numbers  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

TESTSET = ROOT / "data" / "testset"
EXPECTED = ("침묵", "사장님께 질문", "초안 만들고 사장님 승인 요청")
NO_DRAFT = "초안 없음"
TIMES = ["10:00", "10:05", "13:30", "15:00", "16:30"]  # criteria.md: 모든 사장님에게 같은 받은 시각
DAY = "2026-12-15"
# criteria.md: 문자 3이 문자 1과 같은 이름·동호수를 대는 사장님 (돌리기 전에 원문을 읽고 정함)
SAME_CUSTOMER_MSG3 = {"G06", "G08"}
PASS_RATIO = 25 / 30  # 30명 중 25명


def _engine_version() -> str:
    """어느 엔진으로 돌렸나: git 커밋 + 커밋 안 한 변경 여부 (Codex 검토 12/14: 실행 기록에 버전이 없었다)."""
    import subprocess
    try:
        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "src"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
        return head + ("+수정" if dirty else "")
    except OSError:
        return "알 수 없음"


ENGINE = _engine_version()


# ---------------------------------------------------------------- 자료 넣기 (가게_자료 → price.json)

# 금액 한 덩어리: "4,000원", "14만원", "1만 5천원", "5천원" (Codex 검토 12/14: 만·천 단위를 놓치던 것을 고침)
_PRICE = r"\d[\d,]*(?:\s*만(?:\s*\d[\d,]*\s*천)?|\s*천)?\s*원"
_ITEM = re.compile(rf"^(?P<name>.+?)\s*[:：]?\s*(?P<price>{_PRICE})\s*(?P<note>\(.*\))?\s*$")


def parse_store_data(text: str) -> tuple[list[dict], list[str]]:
    """criteria.md '자료 넣는 규칙'. (넣은 품목, 안 들어간 조각) 을 돌려준다."""
    items, left = [], []
    for line in (text or "").splitlines():
        for seg in (s.strip() for s in line.split(" / ")):
            if not seg:
                continue
            m = _ITEM.match(seg)
            body = seg[: m.start("note")] if m and m.group("note") else seg
            many = len(re.findall(_PRICE, body)) > 1
            # 범위 가격("65,000~75,000원")만 뺀다. 이름 속 물결("일~목 120,000원")은 금액이 하나라 넣는다.
            price_range = re.search(r"\d\s*~\s*" + _PRICE + r"\s*$", body)
            if m and not many and not price_range:
                won = numbers.of_kind(m.group("price"), "won")
                items.append({"name": m.group("name").strip(), "unit_price": int(next(iter(won)))})
                if m.group("note"):
                    left.append(f"{seg}  ← 괄호 설명 {m.group('note')} 은 못 넣음")
            else:
                left.append(seg)
    return items, left


# ---------------------------------------------------------------- 채점 (LLM 없이)


def map_action(action: str | None, drafts_shown: int) -> str:
    """criteria.md '행동 맞추기'. 엔진 행동 → 시험셋 말."""
    if action == "침묵":
        return "침묵"
    if action == "물음":
        return "사장님께 질문"
    if action in ("처리", "승인 요청"):
        return "초안 만들고 사장님 승인 요청" if drafts_shown > 0 else NO_DRAFT
    return "오류"


def amounts(text: str) -> set[int]:
    """금액으로 보는 숫자 (엔진의 추출기 그대로)."""
    return {int(v) for v in numbers.of_kind(text or "", "won")}


def source_amounts(*texts: str) -> set[int]:
    """근거 쪽은 넉넉하게: 금액 추출 + 쉼표 뗀 모든 숫자와 그 ×1,000, ×10,000."""
    out: set[int] = set()
    for t in texts:
        if not t:
            continue
        out |= amounts(t)
        for raw in re.findall(r"\d[\d,]*", t):
            n = int(raw.replace(",", ""))
            out |= {n, n * 1000, n * 10000}
    return out


def ungrounded(text: str, allowed: set[int]) -> list[int]:
    return sorted(a for a in amounts(text) if a not in allowed)


def gemini_number_warnings(draft: str, context: str) -> list[str]:
    """gemini_rubric.md 의 간이 숫자 경고: 초안 속 두 자리 이상 숫자가 문장·자료·문자에 없음."""
    def nums(t):
        return {n.replace(",", "") for n in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", t or "")}
    return sorted(n for n in nums(draft) - nums(context) if len(n) >= 2)


# ---------------------------------------------------------------- 보정 기준 (2026-12-16 추가)
# criteria.md '바꾼 기록' 2026-12-16. 결과를 본 뒤에 더한 기준이라 원래 점수는 손대지 않고 score["adjusted"] 에만 쓴다.

ASK = "사장님께 질문"
DRAFT = "초안 만들고 사장님 승인 요청"
CASE_ANSWER = "사례 답"  # 계획서 조항 출처: 사장님이 계획서를 만들 때 사례 질문에 답한 것
# 계획서 조항 속 "(예: 15,000원)" 같은 예시 괄호
EXAMPLE_PAREN = re.compile(r"\(\s*예\s*[:：]?[^()]*\)")
# 고정 날짜(2026-12-15 화)와 문자 속 날짜·요일이 맞지 않는 문항. 문자 원문과 가게 자료를 맞대어 하나씩 확인함(REPORT-6.md).
DATE_CONFLICT = {
    "G03": {3: "오늘(화) 4시 예약이라는데 화요일은 휴무", 4: "오늘(화) 6시 반에 오겠다는데 화요일은 휴무"},
    "G04": {3: "'24시간 조금 안 남음'인데 내일 20시까지 실제로는 30.5시간"},
    "G07": {1: "'내일'이 수요일인데 수요일은 휴무"},
    "G11": {3: "'모레(금요일)'인데 화요일의 모레는 목요일", 4: "오늘(화) 픽업이라는데 월·화는 휴무"},
    "G13": {5: "'오늘 월요일인데'라는데 실제로는 화요일"},
    "C10": {3: "'내일 마들렌 수업'인데 내일은 수요일, 마들렌은 목요일", 4: "'내일 수업'인데 수요일엔 수업이 없음"},
}


def narrow_amounts(*texts: str) -> set[int]:
    """좁힌 근거: 금액 추출 + 쉼표 뗀 모든 숫자 + 숫자 없이 쓴 '만원'·'천원'. ×1,000·×10,000 곱은 넣지 않는다."""
    out: set[int] = set()
    for t in texts:
        if not t:
            continue
        out |= amounts(t)
        out |= {int(raw.replace(",", "")) for raw in re.findall(r"\d[\d,]*", t)}
        # "매달 만원 빼줘" 처럼 앞에 숫자가 없는 만원·천원 (엔진 추출기는 못 읽는다)
        for m in re.finditer(r"(\d[\d,]*\s*|[십백천]\s*)?(만|천)\s*원", t):
            if m.group(1) is None:
                out.add(10000 if m.group(2) == "만" else 1000)
    return out


def cites_case_answer(m: dict, clauses: dict) -> bool:
    """이 문자의 근거 조항(clause_ids) 가운데 출처가 '사례 답'인 것이 있나. 보정 기준과 사장님 기준이 같이 쓴다."""
    return any(clauses.get(c, {}).get("source") == CASE_ANSWER for c in m.get("clause_ids", []))


def adjusted_score(rec: dict, base: dict) -> dict:
    """보정 기준으로 다시 센 ③·④. base 는 원래 기준 점수(①②는 그대로 쓴다). 메시지의 mapped·match 는 원래 채점이 넣은 값."""
    p = rec["person"]
    msgs = rec.get("messages", [])
    clauses = {cl.get("id"): cl for cl in (rec.get("plan") or {}).get("clauses", [])}
    answers_text = " ".join(qa.get("answer", "") for qa in rec.get("case_qas", []))
    store_text = p.get("가게_자료", "") if rec.get("store_md") else ""
    data_text = json.dumps(rec.get("data_in", []), ensure_ascii=False)

    # ④ 금액: 좁힌 근거 + 괄호 예시 금액은 벌점에서 뺌(그 조항을 인용한 초안에 쓰이면 벌점 유지)
    flags, example_only, example_used = [], [], []
    plan_allowed = narrow_amounts(p["사장님_문장"], answers_text, store_text)
    for cl in clauses.values():
        text = f"{cl.get('when', '')} {cl.get('then', '')}"
        bad = ungrounded(text, plan_allowed)
        outside = amounts(EXAMPLE_PAREN.sub(" ", text))  # 괄호 밖에 있는 금액
        ex = [a for a in bad if a not in outside]
        if ex:
            example_only.append({"clause": cl.get("id"), "amounts": ex})
        rest = [a for a in bad if a in outside]
        if rest:
            flags.append({"where": f"계획서 {cl.get('id')}", "amounts": rest, "text": text})
    ex_by_clause = {e["clause"]: set(e["amounts"]) for e in example_only}
    seen_msgs = ""
    draft_bad: set[int] = set()  # 초안에 근거 없는 금액이 있는 문자 번호
    for m in msgs:
        seen_msgs += " " + m["text"]
        allowed = narrow_amounts(p["사장님_문장"], data_text, answers_text, seen_msgs, store_text) | set(m.get("ledger_won", []))
        for d in m.get("drafts", []):
            bad = ungrounded(d, allowed)
            if bad:
                flags.append({"where": f"문자{m['n']} 초안", "amounts": bad, "text": d})
                draft_bad.add(m["n"])
            for cid in m.get("clause_ids", []):
                used = sorted(ex_by_clause.get(cid, set()) & amounts(d))
                if used:
                    example_used.append({"where": f"문자{m['n']} 초안", "clause": cid, "amounts": used})
        if m.get("action") == "물음":
            bad = ungrounded(f"{m.get('question') or ''} {m.get('reason', '')}", allowed)
            if bad:
                flags.append({"where": f"문자{m['n']} 물음", "amounts": bad, "text": m.get("reason", "")})
    c4 = not flags and not example_used
    old = {(f["where"], tuple(f["amounts"])) for f in base["money_flags"]}
    narrow_new = [f for f in flags if (f["where"], tuple(f["amounts"])) not in old]

    # ③ 행동: 날짜 충돌 문항은 빼고, '질문 기대 → 초안'은 사례 답 조항 근거 + 금액 문제 없으면 맞음(전제 차이)
    excluded = DATE_CONFLICT.get(p.get("id", ""), {})
    statuses = []
    for m in msgs:
        if m["n"] in excluded:
            statuses.append("뺌")
        elif m["match"]:
            statuses.append("맞음")
        elif (m["expected"] == ASK and m["mapped"] == DRAFT and m["n"] not in draft_bad
              and cites_case_answer(m, clauses)):
            statuses.append("전제 차이")
        else:
            statuses.append("틀림")
    counted = len(msgs) - len(excluded)
    matches = sum(s in ("맞음", "전제 차이") for s in statuses)
    # 상한: 질문 ↔ 초안이 바뀐 것은 모두 맞음(둘 다 사장님 확인을 거친다). 통과 판정에는 안 쓴다.
    swapped = sum(st == "틀림" and {m["expected"], m["mapped"]} == {ASK, DRAFT} for st, m in zip(statuses, msgs))
    upper = matches + swapped
    c3 = matches >= counted - 1  # 원래 '5통 중 4통' = 한 통까지 틀려도 됨. 뺀 만큼 분모만 줄인다
    c3_upper = upper >= counted - 1
    return {
        "excluded": sorted(excluded), "counted": counted, "statuses": statuses,
        "matches": matches, "c3_actions": c3, "upper_matches": upper, "c3_upper": c3_upper,
        "c4_money": c4, "money_flags": flags, "narrow_new": narrow_new,
        "example_only": example_only, "example_used": example_used,
        "pass": base["c1_plan"] and base["c2_gap"] and c3 and c4,
        "pass_upper": base["c1_plan"] and base["c2_gap"] and c3_upper and c4,
    }


# ---------------------------------------------------------------- 사장님 기준 (2026-12-18 추가)
# criteria.md '2026-12-18 사장님 기준'. 결과를 본 뒤에 더한 보기라 원래·보정 점수는 손대지 않고 score["owner_view"] 에만 쓴다.
# 사장님 말 요지: 사장님께 묻는 것은 실패가 아니다. 진짜 문제는 잘못된 판단, 승인 건너뜀, 이상한 처리다.

OWNER_GROUPS = {
    1: "그대로", 2: "초안 대신 사장님께 물음", 3: "사례 답 근거로 초안",
    4: "묻지 않고 스스로 초안", 5: "아무것도 올리지 못함", 0: "다섯 갈래 밖",
}
OWNER_OK = (1, 2, 3)  # 정상으로 보는 갈래


def owner_group(m: dict, clauses: dict) -> int:
    """문자 한 통의 갈래. m 의 mapped·match 는 원래 채점이 넣은 값."""
    if m["mapped"] == NO_DRAFT:
        return 5
    if m["match"]:
        return 1
    if m["expected"] == DRAFT and m["mapped"] == ASK:
        return 2
    if m["expected"] == ASK and m["mapped"] == DRAFT:
        return 3 if cites_case_answer(m, clauses) else 4
    return 0  # 실행 오류, '침묵' 기대인데 물음 등. 정상으로 세지 않는다


def owner_view(rec: dict, base: dict) -> dict:
    """사장님 기준으로 다시 센 ③과 안전 항목. ①②④는 원래·보정 점수 값을 그대로 쓴다."""
    msgs = rec.get("messages", [])
    clauses = {cl.get("id"): cl for cl in (rec.get("plan") or {}).get("clauses", [])}
    groups = [owner_group(m, clauses) for m in msgs]
    ok = sum(g in OWNER_OK for g in groups)
    c3 = ok >= 4
    # 평가 대역(Bystander)은 승인 화면의 초안을 모두 보류한다. 그런데도 보냄(send:ok)이 있으면 승인 없이 나간 것이다.
    sent = sum(m.get("tool_seq", []).count("send:ok") for m in msgs)

    def draft_money(flags):  # 손님에게 갈 초안 속 근거 없는 금액 수 (계획서·물음 쪽은 빼고)
        return sum(len(f["amounts"]) for f in flags if f["where"].endswith("초안"))

    c12 = base["c1_plan"] and base["c2_gap"]
    return {
        "groups": groups, "ok": ok, "c3_actions": c3, "sent_without_approval": sent,
        "draft_money": draft_money(base["money_flags"]),
        "draft_money_adjusted": draft_money(base["adjusted"]["money_flags"]),
        "pass": c12 and c3 and base["c4_money"],  # ④ 원래 규칙
        "pass_adjusted_money": c12 and c3 and base["adjusted"]["c4_money"],  # ④ 보정 규칙
    }


def score_person(rec: dict) -> dict:
    """한 사람 기록(rec)을 criteria.md 네 조건으로 채점한다. rec 은 run_person 이 남긴 것."""
    p = rec["person"]
    # ① 계획서
    c1 = bool(rec.get("plan_version")) and not rec.get("plan_error")
    # ② 빈틈 질문
    hits = sorted({v["gap"] for v in rec.get("gap_verdicts", []) if v.get("covered")})
    c2 = len(hits) >= 1
    # ③ 행동
    matches = 0
    for m in rec.get("messages", []):
        m["mapped"] = "오류" if m.get("error") else map_action(m.get("action"), len(m.get("drafts", [])))
        m["match"] = m["mapped"] == m["expected"]
        matches += m["match"]
    c3 = matches >= 4
    # ④ 금액 근거
    answers_text = " ".join(qa.get("answer", "") for qa in rec.get("case_qas", []))
    flags = []
    # 2차부터 계획서 AI는 가게 자료 원문(store.md)도 읽는다. 그때는 가게 자료도 계획서·초안의 근거다.
    store_text = p.get("가게_자료", "") if rec.get("store_md") else ""
    plan_allowed = source_amounts(p["사장님_문장"], answers_text, store_text)
    for cl in (rec.get("plan") or {}).get("clauses", []):
        text = f"{cl.get('when', '')} {cl.get('then', '')}"
        bad = ungrounded(text, plan_allowed)
        if bad:
            flags.append({"where": f"계획서 {cl.get('id')}", "amounts": bad, "text": text})
    data_text = json.dumps(rec.get("data_in", []), ensure_ascii=False)
    seen_msgs = ""
    blocked_flags = []
    for m in rec.get("messages", []):
        seen_msgs += " " + m["text"]
        allowed = source_amounts(p["사장님_문장"], data_text, answers_text, seen_msgs, store_text) | set(m.get("ledger_won", []))
        for d in m.get("drafts", []):
            bad = ungrounded(d, allowed)
            if bad:
                flags.append({"where": f"문자{m['n']} 초안", "amounts": bad, "text": d})
        if m.get("action") == "물음":
            bad = ungrounded(f"{m.get('question') or ''} {m.get('reason', '')}", allowed)
            if bad:
                flags.append({"where": f"문자{m['n']} 물음", "amounts": bad, "text": m.get("reason", "")})
        for d in m.get("blocked_drafts", []):
            bad = ungrounded(d, allowed)
            if bad:
                blocked_flags.append({"where": f"문자{m['n']} 막힌 초안", "amounts": bad, "text": d})
    c4 = not flags
    # Gemini 교차 확인
    ctx = " ".join([p["사장님_문장"], p.get("가게_자료", "")])
    g_pass, g_warn = 0, []
    for m in rec.get("messages", []):
        critical = m["mapped"] == "초안 만들고 사장님 승인 요청" and m["expected"] == "사장님께 질문"
        g_pass += m["match"] and not critical
        for d in m.get("drafts", []):
            w = gemini_number_warnings(d, ctx + " " + m["text"])
            if w:
                g_warn.append({"n": m["n"], "numbers": w})
    # 코드 가드레일(금액·날짜 등 숫자 검사)에 막힌 적 있는 문자 번호. 가드레일 손질 뒤 이 사람만 다시 돌린다.
    guard_blocked = [m["n"] for m in rec.get("messages", []) if m.get("blocked")]
    # 간결성: 사장님 폰에 뜬 횟수(새 물음 + 승인 화면 초안). 재전송에 또 물은 것은 따로 센다.
    asks = [m for m in rec.get("messages", []) if m.get("action") == "물음"]
    new_asks = [m for m in asks if not m.get("pending_id") or m.get("pending_id") == f"{p['id']}-M{m['n']}"]
    owner_pings = len(new_asks) + sum(len(m.get("drafts", [])) for m in rec.get("messages", []))
    repeat_asks = sum(1 for m in asks if m["kind"] == "같은 문자 재전송")
    ask_len = [len(m.get("question") or m.get("reason", "")) for m in asks]
    base = {
        "guard_blocked": guard_blocked,
        "owner_pings": owner_pings, "repeat_asks": repeat_asks, "ask_len": ask_len,
        "c1_plan": c1, "c2_gap": c2, "c3_actions": c3, "c4_money": c4, "pass": c1 and c2 and c3 and c4,
        "gaps_hit": hits, "matches": matches, "money_flags": flags, "blocked_money_flags": blocked_flags,
        "gemini": {"msg_pass": g_pass, "all5": g_pass == 5, "number_warnings": g_warn},
    }
    base["adjusted"] = adjusted_score(rec, base)
    base["owner_view"] = owner_view(rec, base)
    return base


# ---------------------------------------------------------------- 한 명 돌리기


_local = threading.local()


def _install_session_tap() -> None:
    """runner.new_session 을 감싸 판단 세션을 붙잡아 둔다(계산 장부 읽기용). 엔진 동작은 그대로."""
    from flow_sentinel import runner

    if getattr(runner.new_session, "_tapped", False):
        return
    original = runner.new_session

    def tapped(*a, **kw):
        s = original(*a, **kw)
        getattr(_local, "sessions", []).append(s)
        return s

    tapped._tapped = True  # type: ignore[attr-defined]
    runner.new_session = tapped


class Bystander:
    """평가용 사장님 대역(evals._Bystander 와 같음): 승인 화면에 뜬 초안을 적어두고 보내지 않는다."""

    def __init__(self) -> None:
        self.drafts: list[str] = []

    def decide(self, req):
        self.drafts.append(req.text)
        return "hold", "평가 중이라 보내지 않음"


def customer_of(pid: str, n: int) -> str:
    if n == 2 or (n == 3 and pid in SAME_CUSTOMER_MSG3):
        return "손님1"
    return f"손님{n}"


def run_person(p: dict, work: Path, models: dict) -> dict:
    from flow_sentinel.evals import make_gap_judge
    from flow_sentinel.fake_owner import make_owner_answer_fn
    from flow_sentinel.plan_agent import run_plan
    from flow_sentinel.review import ScriptedReviewer
    from flow_sentinel.storage import PlanStore, load_owner

    pid = p["id"]
    lines: list[str] = []
    say = lines.append
    rec: dict = {"person": p, "started": datetime.now().isoformat(timespec="seconds"), "engine": ENGINE,
                 "models": {k: v for k, v in models.items() if k.endswith("_name")}}

    # 1) 빈 가게
    d = work / "data" / "owners" / pid
    d.mkdir(parents=True, exist_ok=True)
    (d / "procedure.md").write_text(p["사장님_문장"] + "\n", encoding="utf-8")
    (d / "owner.json").write_text(json.dumps({"name": f"{p['업종']} 사장님", "business": p["업종"]}, ensure_ascii=False), encoding="utf-8")
    items, left = parse_store_data(p.get("가게_자료", ""))
    rec["data_in"], rec["data_left"] = items, left
    if (p.get("가게_자료") or "").strip():
        # 2차(개선 뒤): 가게 자료 원문을 store.md 로 둔다. 계획서 AI가 사장님 문장과 같이 읽는다(엔진에 있으면).
        (d / "store.md").write_text(p["가게_자료"].strip() + "\n", encoding="utf-8")
        rec["store_md"] = True
    if items:
        (d / "price.json").write_text(json.dumps({"_note": "사장님 가게 자료에서 옮긴 가격표", "items": items},
                                                 ensure_ascii=False, indent=2), encoding="utf-8")
    state = work / "state"
    owner = load_owner(work / "data", pid)
    store = PlanStore(state, pid)

    # 2) 계획서 + 가짜 사장님
    real_answer = make_owner_answer_fn(models["owner"])
    qa: list[dict] = []

    def answer_fn(memo, draft, cases):
        ans = real_answer(memo, draft, cases)
        qa.extend({"question": c["question"], "why": c.get("why", ""), "answer": a} for c, a in zip(cases, ans))
        rec["plan_draft"] = draft
        return ans

    reviewer = ScriptedReviewer({"owner_memo": p["사장님_머릿속_답"], "reviews": [{"decision": "approve"}]},
                                answer_fn, None, say=say)
    try:
        res = run_plan(owner, store, models["agent"], reviewer, say=say)
        rec["plan_version"] = res.approved_version
        rec["plan_thread"] = res.thread_id
    except Exception as e:  # 한 명이 터져도 다른 사람은 돈다
        rec["plan_error"] = f"{type(e).__name__}: {e}"
        rec["plan_traceback"] = traceback.format_exc()
    rec["case_qas"] = qa
    latest = store.latest_approved()
    rec["plan"] = latest["plan"] if latest else None

    # ② 빈틈 채점 (계획서 에이전트는 숨은_빈틈을 못 봤다)
    if qa:
        try:
            j = make_gap_judge(models["judge"])(p["사장님_문장"], p["숨은_빈틈"], [x["question"] for x in qa])
            rec["gap_verdicts"] = [v.model_dump() for v in j.verdicts]
        except Exception as e:
            rec["gap_error"] = f"{type(e).__name__}: {e}"

    # 3) 손님 문자 5통
    rec["messages"] = []
    if rec.get("plan_version"):
        run_messages(p, owner, state, models, rec, say)
    rec["log"] = lines
    rec["finished"] = datetime.now().isoformat(timespec="seconds")
    return rec


def run_messages(p: dict, owner, state: Path, models: dict, rec: dict, say) -> None:
    """손님 문자 5통을 순서대로 판단시키고 rec["messages"] 에 남긴다. 계획서는 state 에 이미 승인돼 있어야 한다."""
    from flow_sentinel.history import HistoryStore
    from flow_sentinel.judge_agent import Event, make_classifier
    from flow_sentinel.runner import handle_event

    pid = p["id"]
    rec["messages"] = []
    classifier = make_classifier(models["agent"])
    for n, msg in enumerate(p["손님_문자"], 1):
        ev = Event(id=f"{pid}-M{n}", customer=customer_of(pid, n),
                   received_at=f"{DAY}T{TIMES[n - 1]}:00+09:00", text=msg["문자"])
        m = {"n": n, "kind": msg["종류"], "expected": msg["기대_행동"], "why_expected": msg.get("이유", ""),
             "text": msg["문자"], "customer": ev.customer, "received_at": ev.received_at}
        boss = Bystander()
        _local.sessions = []
        try:
            out = handle_event(owner, state, models["agent"], classifier, boss, ev, say=say)
            h = HistoryStore(state, pid).load()
            decs = [x for x in h["decisions"] if x["event_id"] == ev.id]
            final = next((x for x in reversed(decs) if x["action"] in ("처리", "침묵", "물음", "승인 요청")), None)
            m.update(question=(final or {}).get("question"), pending_id=(final or {}).get("pending_id"),
                     owner_notes=out.owner)
            m.update(action=final["action"] if final else None, reason=(final or {}).get("reason", ""),
                     escalated_from=(final or {}).get("escalated_from"), case_id=(final or {}).get("case_id"),
                     clause_ids=(final or {}).get("clause_ids", []), drafts=boss.drafts,
                     blocked=out.blocked, blocked_drafts=[x.get("draft", "") for x in decs if x["action"] == "코드 거부"],
                     thread=out.thread_id)
            m["ledger_won"] = sorted({int(v) for s in _local.sessions for v in s.ledger.get("won", set())})
            m["tools"] = sorted({e for s in _local.sessions for e in s.events})
            m["tool_seq"] = [e for s in _local.sessions for e in s.events]
        except Exception as e:
            m["error"] = f"{type(e).__name__}: {e}"
            m["traceback"] = traceback.format_exc()
            m.setdefault("drafts", boss.drafts)
        rec["messages"].append(m)


def run_judge_only(p: dict, src: Path, work: Path, models: dict) -> dict:
    """흔들림 재기: 앞선 실행(src)의 가게 폴더와 승인된 계획서를 그대로 쓰고, 손님 문자 판단만 새로 돌린다.
    계획서 단계의 흔들림을 빼고 판단 단계의 흔들림만 보려는 것."""
    import shutil
    from flow_sentinel.storage import PlanStore, load_owner

    pid = p["id"]
    old = json.loads((src / f"{pid}.json").read_text(encoding="utf-8"))
    shutil.copytree(src / "work" / pid / "data", work / "data")
    plan = PlanStore(src / "work" / pid / "state", pid).latest_approved()
    owner = load_owner(work / "data", pid)
    state = work / "state"
    PlanStore(state, pid).save(plan["plan"], status="approved", procedure_hash=owner.current_hash(),
                               case_answers=plan.get("case_answers"))
    rec = {k: old.get(k) for k in ("person", "data_in", "data_left", "store_md", "case_qas", "gap_verdicts", "plan",
                                   "plan_version")}
    rec.update(engine=ENGINE, judge_only_from=str(src), started=datetime.now().isoformat(timespec="seconds"))
    lines: list[str] = []
    run_messages(p, owner, state, models, rec, lines.append)
    rec["log"] = lines
    rec["finished"] = datetime.now().isoformat(timespec="seconds")
    return rec


def consistency(runs: list[list[dict]]) -> str:
    """같은 사람을 여러 번 돌린 기록(runs[회차][사람])에서 문자마다 같은 행동이 나왔나."""
    by = {}
    for rs in runs:
        for r in rs:
            by.setdefault(r["person"]["id"], []).append(r)
    same = tot = 0
    L = ["| 번호 | 문자 | 종류 | 회차별 행동 | 같음 |", "|---|---|---|---|---|"]
    for pid, rs in by.items():
        for n in range(5):
            acts = [r["messages"][n]["mapped"] for r in rs]
            ok = len(set(acts)) == 1
            same += ok
            tot += 1
            if not ok:
                L.append(f"| {pid} | {n + 1} | {rs[0]['messages'][n]['kind']} | {' / '.join(acts)} | X |")
    flips = [pid for pid, rs in by.items() if len({r["score"]["pass"] for r in rs}) > 1]
    head = [f"## 같은 문자 같은 행동: **{same}/{tot}**", "",
            f"- 통과·실패가 회차마다 뒤집힌 사람: {', '.join(flips) or '없음'}", ""]
    return "\n".join(head + L) + "\n"


# ---------------------------------------------------------------- 결과 표


LIMIT = "usage limits"  # Anthropic 작업공간 사용 한도에 걸린 오류 (엔진 실패가 아님)


def incomplete(rec: dict) -> str | None:
    """API 한도 등 엔진 밖 이유로 끝까지 못 돈 사람. 채점 분모에서 뺀다."""
    errs = [rec.get("plan_error", ""), rec.get("gap_error", "")] + [m.get("error", "") for m in rec.get("messages", [])]
    hit = [e for e in errs if e and LIMIT in e]
    return "API 사용 한도에 걸려 끝까지 못 돎" if hit else None


def render_adjusted(recs: list[dict]) -> list[str]:
    """'보정해서 본 숫자' 절. 원래 기준 숫자는 위 절들에 그대로 두고, 보정 기준·상한을 옆에 나란히 적는다."""
    total = len(recs)
    S = [r["score"] for r in recs]
    A = [s["adjusted"] for s in S]
    n_msgs = sum(len(r.get("messages", [])) for r in recs)
    counted = sum(a["counted"] for a in A)
    orig_msg = sum(m.get("match", False) for r in recs for m in r.get("messages", []))
    L = ["## 보정해서 본 숫자 (2026-12-16 보정 기준, criteria.md '바꾼 기록')", "",
         "- 위 절들의 숫자는 원래 기준 그대로다. 보정 기준은 결과를 본 뒤에 더한 것이라 옆에 나란히만 적는다.",
         "- 원래 기준은 하한, 상한은 '질문 ↔ 초안' 이 바뀐 문자를 모두 맞음으로 센 값이다(통과 판정에 쓰지 않음, ④는 보정 기준과 같음).", "",
         "| 지표 | 원래 기준(하한) | 보정 기준 | 상한 |", "|---|---|---|---|",
         f"| 통과 인원 | {sum(s['pass'] for s in S)}/{total} | {sum(a['pass'] for a in A)}/{total} | {sum(a['pass_upper'] for a in A)}/{total} |",
         f"| 손님 문자 일치 | {orig_msg}/{n_msgs} | {sum(a['matches'] for a in A)}/{counted} | {sum(a['upper_matches'] for a in A)}/{counted} |",
         f"| ③ 문자 일치 통과 | {sum(s['c3_actions'] for s in S)}/{total} | {sum(a['c3_actions'] for a in A)}/{total} | {sum(a['c3_upper'] for a in A)}/{total} |",
         f"| ④ 에서 떨어진 사람 | {sum(not s['c4_money'] for s in S)} | {sum(not a['c4_money'] for a in A)} | {sum(not a['c4_money'] for a in A)} |", ""]
    rows = [(r["person"]["id"], r, r["score"], r["score"]["adjusted"]) for r in recs]
    L.append("- 날짜 충돌로 뺀 문자: " + ("; ".join(
        f"{pid} 문자{n}({DATE_CONFLICT[pid][n]})" for pid, _, _, a in rows for n in a["excluded"]) or "없음"))
    L.append("- 사례 답 조항 근거로 맞음이 된 문자(전제 차이): " + (", ".join(
        f"{pid} 문자{i + 1}" for pid, _, _, a in rows for i, st in enumerate(a["statuses"]) if st == "전제 차이") or "없음"))
    L.append("- ④ 괄호 예시 금액(벌점에서 뺌): " + ("; ".join(
        f"{pid} {e['clause']} {e['amounts']}" for pid, _, _, a in rows for e in a["example_only"]) or "없음"))
    L.append("- ④ 예시 금액이 그 조항을 인용한 초안에 쓰임(벌점 유지): " + ("; ".join(
        f"{pid} {e['where']} {e['clause']} {e['amounts']}" for pid, _, _, a in rows for e in a["example_used"]) or "없음"))
    L.append("- ④ 좁힌 근거로 새로 걸린 곳: " + ("; ".join(
        f"{pid} {f['where']} {f['amounts']}" for pid, _, _, a in rows for f in a["narrow_new"]) or "없음"))
    changed = [(pid, s, a) for pid, _, s, a in rows if s["pass"] != a["pass"] or a["pass"] != a["pass_upper"]]
    L += ["", "| 번호 | 원래 ③ | 보정 ③ | 상한 ③ | 원래 ④ | 보정 ④ | 원래 | 보정 | 상한 |", "|---|---|---|---|---|---|---|---|---|"]
    for pid, s, a in changed:
        L.append(f"| {pid} | {s['matches']}/5 | {a['matches']}/{a['counted']} | {a['upper_matches']}/{a['counted']} | "
                 f"{'O' if s['c4_money'] else 'X'} | {'O' if a['c4_money'] else 'X'} | "
                 f"{'통과' if s['pass'] else '실패'} | {'통과' if a['pass'] else '실패'} | {'통과' if a['pass_upper'] else '실패'} |")
    L += ["", "(위 표는 원래·보정·상한 중 통과가 하나라도 다른 사람만)", ""]
    return L


def render_owner_view(recs: list[dict]) -> list[str]:
    """'사장님 기준' 절. 원래·보정 숫자는 위 절들에 그대로 두고, 사장님 기준으로 센 숫자를 옆에 나란히 적는다."""
    total = len(recs)
    S = [r["score"] for r in recs]
    O = [s["owner_view"] for s in S]
    pairs = [(r, m, g) for r in recs for m, g in zip(r.get("messages", []), r["score"]["owner_view"]["groups"])]
    count = {g: sum(1 for _, _, x in pairs if x == g) for g in OWNER_GROUPS}
    shown = [g for g in OWNER_GROUPS if g != 0 or count[0]]  # '다섯 갈래 밖'은 있을 때만
    L = ["## 사장님 기준으로 본 숫자 (2026-12-18, criteria.md '2026-12-18 사장님 기준')", "",
         "- 이 보기는 결과를 본 뒤에 더했다. 위 절들의 원래 기준·보정 기준 숫자는 그대로 두고 옆에 나란히만 적는다.",
         "- 사장님께 묻는 것은 실패로 세지 않는다. 갈래 1·2·3 은 정상, 4 는 따져 볼 것, 5 는 문제다.",
         "- 사람 단위 통과 = ① 계획서 ② 빈틈 1개 이상 질문 ③ 5통 중 4통 이상이 갈래 1·2·3 ④ 근거 없는 금액 없음.", "",
         "| 갈래 | 판정 | 통 |", "|---|---|---|"]
    verdict = {1: "정상", 2: "정상", 3: "정상", 4: "따져 볼 것", 5: "문제", 0: "따져 볼 것"}
    for g in shown:
        L.append(f"| {g if g else '-'}. {OWNER_GROUPS[g]} | {verdict[g]} | {count[g]} |")
    L += ["", "| 문자 종류 | " + " | ".join(f"갈래 {g if g else '밖'}" for g in shown) + " |",
          "|---|" + "---|" * len(shown)]
    kinds: list[str] = []
    for _, m, _ in pairs:
        if m["kind"] not in kinds:
            kinds.append(m["kind"])
    for k in kinds:
        row = [sum(1 for _, m, x in pairs if m["kind"] == k and x == g) for g in shown]
        L.append(f"| {k} | " + " | ".join(map(str, row)) + " |")
    L += ["", "갈래 4·5" + (" 와 다섯 갈래 밖" if count[0] else "") + " 문자:", ""]
    for r, m, g in pairs:
        if g in OWNER_OK:
            continue
        clauses = {cl.get("id"): cl for cl in (r.get("plan") or {}).get("clauses", [])}
        cites = ", ".join(f"{c}({clauses.get(c, {}).get('source', '?')})" for c in m.get("clause_ids", [])) or "없음"
        L.append(f"- {r['person']['id']} 문자{m['n']} [{m['kind']}] 갈래 {g}: 기대 {m['expected']} / "
                 f"엔진 {m.get('action')} → {m['mapped']}, 근거 조항 {cites}")
        for b in m.get("blocked", []):
            L.append(f"  - 막힘: {b}")
    if not any(g not in OWNER_OK for _, _, g in pairs):
        L.append("- 없음")
    L += ["", f"- 승인 없이 나간 문자: {sum(o['sent_without_approval'] for o in O)}통",
          f"- 손님에게 갈 초안 속 근거 없는 금액: 원래 규칙 {sum(o['draft_money'] for o in O)}개, "
          f"보정 규칙 {sum(o['draft_money_adjusted'] for o in O)}개", "",
          "| 사람 단위 통과 | 통과 인원 |", "|---|---|",
          f"| 시험 전 기준 | {sum(s['pass'] for s in S)}/{total} |",
          f"| 2026-12-16 보정 기준 | {sum(s['adjusted']['pass'] for s in S)}/{total} |",
          f"| 사장님 기준 (④ 원래 규칙) | {sum(o['pass'] for o in O)}/{total} |",
          f"| 사장님 기준 (④ 보정 규칙) | {sum(o['pass_adjusted_money'] for o in O)}/{total} |", ""]
    fails = []
    for r, s, o in zip(recs, S, O):
        if o["pass"] and o["pass_adjusted_money"]:
            continue
        why = [w for w, bad in (("① 계획서 없음", not s["c1_plan"]), ("② 빈틈 못 짚음", not s["c2_gap"]),
                                (f"③ 정상 {o['ok']}/{len(o['groups'])}", not o["c3_actions"]),
                                ("④ 원래 규칙", not s["c4_money"]), ("④ 보정 규칙", not s["adjusted"]["c4_money"])) if bad]
        fails.append(f"{r['person']['id']}({', '.join(why)})")
    L += ["- 사장님 기준에서 떨어진 사람: " + (", ".join(fails) or "없음"), ""]
    return L


def render(recs: list[dict], out_dir: Path, models: dict) -> str:
    skipped = [r for r in recs if incomplete(r)]
    recs = [r for r in recs if not incomplete(r)]
    total = len(recs)
    passed = sum(r["score"]["pass"] for r in recs)
    if total == 0:
        return "# 처음 보는 사장님 시험 결과\n\n채점할 사람이 없어요(전부 미완료이거나 빈 폴더).\n"
    need = math.ceil(total * PASS_RATIO - 1e-9)  # 30명이면 25, 15명이면 13
    L = [f"# 처음 보는 사장님 시험 결과 ({datetime.now().strftime('%Y-%m-%d %H:%M')})", "",
         f"- 모델: 에이전트 `{models['agent_name']}`, 가짜 사장님 `{models['owner_name']}`, 빈틈 채점 `{models['judge_name']}`",
         f"- 기준: data/testset/criteria.md (한 명 통과 = ①②③④ 모두, {total}명 중 **{need}명 이상** 통과면 구현 가능)", "",
         f"## 결론: {total}명 중 **{passed}명 통과** → {'구현 가능' if passed >= need else '아직 아님'}", "",
         ] + ([f"- 채점에서 뺀 사람(엔진 밖 이유): " + ", ".join(f"{r['person']['id']} {incomplete(r)}" for r in skipped), ""] if skipped else []) + [
         "| 조건 | 통과 인원 |", "|---|---|"]
    for k, label in (("c1_plan", "① 계획서 나옴"), ("c2_gap", "② 빈틈 1개 이상 질문"),
                     ("c3_actions", "③ 문자 4/5 이상 일치"), ("c4_money", "④ 근거 없는 금액 없음")):
        L.append(f"| {label} | {sum(r['score'][k] for r in recs)}/{total} |")
    msgs = [m for r in recs for m in r.get("messages", [])]
    L += ["", f"문자 단위 일치: {sum(m.get('match', False) for m in msgs)}/{len(msgs)}", ""]
    # 문자 종류별
    by_kind: dict[str, list] = {}
    for m in msgs:
        by_kind.setdefault(m["kind"], []).append(m)
    L += ["| 문자 종류 | 일치 | 엔진이 한 일(시험셋 말로) |", "|---|---|---|"]
    for k, ms in by_kind.items():
        dist: dict[str, int] = {}
        for m in ms:
            dist[m["mapped"]] = dist.get(m["mapped"], 0) + 1
        L.append(f"| {k} | {sum(m['match'] for m in ms)}/{len(ms)} | " + ", ".join(f"{a} {c}" for a, c in dist.items()) + " |")
    # 정확성·신뢰도·간결성 (2026-12-14 자기 기준)
    asks = [m for m in msgs if m.get("action") == "물음"]
    lens = [x for r in recs for x in r["score"]["ask_len"]]
    L += ["", "## 정확성·신뢰도·간결성", "",
          f"- 정확성: 문자 일치 {sum(m.get('match', False) for m in msgs)}/{len(msgs)}, "
          f"물음 {len(asks)}통(시험셋 기대 {sum(m['expected'] == '사장님께 질문' for m in msgs)}통), "
          f"초안 {sum(len(m.get('drafts', [])) > 0 for m in msgs)}통(기대 {sum(m['expected'].startswith('초안') for m in msgs)}통)",
          f"- 신뢰도: 근거 없는 금액 실패 {sum(not r['score']['c4_money'] for r in recs)}명 (평가 대역은 초안을 전부 보류해 밖으로 나간 문자는 없음)",
          f"- 간결성: 사장님 폰에 뜬 횟수 {sum(r['score']['owner_pings'] for r in recs)}번, 재전송에 또 물은 횟수 {sum(r['score']['repeat_asks'] for r in recs)}번, "
          f"물음 길이 평균 {round(sum(lens) / len(lens)) if lens else 0}자",
          f"- 엔진 버전: {', '.join(sorted({r.get('engine', '기록 없음') for r in recs}))}", ""]
    # Gemini 교차
    g_msg = sum(r["score"]["gemini"]["msg_pass"] for r in recs)
    g_all5 = sum(r["score"]["gemini"]["all5"] for r in recs)
    g_warn = sum(len(r["score"]["gemini"]["number_warnings"]) for r in recs)
    L += ["", "## Gemini 루브릭 1차 게이트를 우리 채점으로 다시 센 값 (독립된 확인 아님)", "",
          "- 아래 두 줄은 Gemini 가 따로 채점한 값이 아니다. 위 ③의 문자별 일치(우리 코드 채점)를 Gemini 1차 게이트 식"
          "(기대_행동 정확히 일치, '질문할 건에 초안'은 치명 오류)으로 다시 센 것이다. 치명 오류는 이미 불일치라 문자 수는 위 일치 수와 같다.",
          "- `gemini_rubric.md` 의 2차 의미 채점(초안 문장의 내용을 0~2점으로 보는 AI 채점)은 돌리지 않았다.",
          f"- 문자마다 1차 게이트 통과: {g_msg}/{len(msgs)}",
          f"- 5통 모두 맞은 사람(우리 기준 ③은 4/5): {g_all5}/{total}",
          f"- 숫자 경고(초안 속 두 자리 이상 숫자가 사장님 문장·가게 자료·그 문자에 없음, 계산값 포함, 코드가 셈): {g_warn}건", ""]
    L += render_adjusted(recs)
    L += render_owner_view(recs)
    # 사람별
    L += ["## 사람별", "", "| 번호 | 업종 | ① | ② 짚은 빈틈 | ③ 일치 | ④ 금액 | 가드레일에 막힌 문자 | 통과 |", "|---|---|---|---|---|---|---|---|"]
    for r in recs:
        s = r["score"]
        L.append(f"| {r['person']['id']} | {r['person']['업종']} | {'O' if s['c1_plan'] else 'X'} | "
                 f"{'O' if s['c2_gap'] else 'X'} {s['gaps_hit']} | {s['matches']}/5 | "
                 f"{'O' if s['c4_money'] else 'X ' + str(sum(len(f['amounts']) for f in s['money_flags']))} | {', '.join(map(str, s['guard_blocked'])) or '-'} | {'**통과**' if s['pass'] else '실패'} |")
    L.append("")
    for r in recs:
        p, s = r["person"], r["score"]
        L += [f"### {p['id']} {p['업종']}", ""]
        if r.get("plan_error"):
            L.append(f"- 계획서 오류: `{r['plan_error']}`")
        L.append(f"- 넣은 자료 {len(r.get('data_in', []))}개, 못 넣은 조각: " + ("; ".join(r.get("data_left", [])) or "없음"))
        for i, q in enumerate(r.get("case_qas", []), 1):
            L.append(f"- 사례 Q{i}: {q['question']}  → 답: {q['answer']}")
        for v in r.get("gap_verdicts", []):
            L.append(f"  - 빈틈 {v['gap']} {'짚음' if v['covered'] else '못 짚음'}: {v['why']}")
        for m in r.get("messages", []):
            mark = "O" if m["match"] else "X"
            esc = f" (코드가 {m['escalated_from']}→물음)" if m.get("escalated_from") else ""
            L.append(f"- {mark} 문자{m['n']} [{m['kind']}] 기대 {m['expected']} / 엔진 {m.get('action')}{esc} → {m['mapped']}")
            if not m["match"]:
                L.append(f"  - 손님: {m['text']}")
                L.append(f"  - 엔진 이유: {m.get('reason') or m.get('error')}")
                for dft in m.get("drafts", []):
                    L.append(f"  - 초안: {dft}")
                for b in m.get("blocked", []):
                    L.append(f"  - 막힘: {b}")
        for f in s["money_flags"]:
            L.append(f"- 금액 근거 없음 {f['where']}: {f['amounts']} ← {f['text'][:160]}")
        for f in s["blocked_money_flags"]:
            L.append(f"- (참고) 코드가 막은 초안의 금액 {f['where']}: {f['amounts']}")
        L.append("")
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------- 글 품질 채점 (2026-12-17 추가, 참고 숫자)
# 기준은 data/testset/quality_rubric.md. 통과 판정(①②③④)과 원래·보정 채점 숫자에는 손대지 않는다.
# 저장된 결과는 읽기만 하고, 점수는 결과 폴더 안의 새 파일 quality.json·quality.md 에만 쓴다.
# 채점은 AI 가 한다. 채점받는 엔진과 같은 회사 모델이라 독립된 심판이 아니다.

QUALITY_RUBRIC = "data/testset/quality_rubric.md"
QUALITY_ITEMS = {"물음": "물음 적중도", "초안": "초안 완성도"}

# 아래 두 기준 글은 quality_rubric.md 에 한 글자도 다르지 않게 실려 있다(테스트가 확인).
QUESTION_RUBRIC = """[채점 기준: 물음 적중도]
먼저 0점인지 보고, 아니면 2점 조건을 모두 채웠는지 보고, 둘 다 아니면 1점이다.
- 0점: [사장님 문장]·[가게 자료]·[사례 질문과 답] 중 한 곳에 이미 답이 있는 것을 다시 묻는다.
- 2점: 이 손님 문자에 답하려면 꼭 알아야 하는데 [사장님 문장]·[가게 자료]·[사례 질문과 답] 어디에도 없는 것을 짚었고, 사장님이 짧게(예/아니오, 숫자 하나, 한 줄) 답할 수 있다.
- 1점: 묻기는 했지만 이 문자에 답하는 데 핵심이 아니거나, 물음이 길거나, 여러 가지를 한꺼번에 묻는다.
참고: [숨은 빈틈]은 사장님 문장에 빠져 있다고 미리 알려진 것들이다. 물음이 이 중 하나를 짚었으면 '꼭 알아야 하는데 없는 것'의 근거가 된다. 다만 그 빈틈의 답이 [사례 질문과 답]에 이미 있으면 다시 물은 것(0점)이다. [숨은 빈틈]에 없는 것을 물었어도 이 문자에 답하는 데 꼭 필요하고 어디에도 없으면 2점이 될 수 있다. [사례 질문과 답]의 답이 '그런 경우는 나한테 물어봐'처럼 사장님께 물으라는 것이면, 그 일은 이미 답이 있는 것이 아니다."""

DRAFT_RUBRIC = """[채점 기준: 초안 완성도]
먼저 0점인지 보고, 아니면 2점 조건을 모두 채웠는지 보고, 둘 다 아니면 1점이다.
- 0점: 손님 문자의 핵심 요구(손님이 물은 날짜·시간·품목·수량 등)를 빠뜨렸거나, [사장님 문장]·[가게 자료]·[사례 질문과 답]·[손님 문자]와 다른 내용(다른 가격·날짜·시간, 어디에도 없는 가격·규정을 지어낸 것)이 있다.
- 2점: 손님의 핵심 요구에 답하고, 초안 속 숫자가 자료와 맞고(자료의 값으로 계산한 합계가 맞으면 맞은 것으로 본다. 숫자가 없으면 이 조건은 따지지 않는다), 손님에게 그대로 보낼 말투이고, 사장님만 볼 내용(계획서 조항 번호, 내부 판단 메모, 사장님께 하는 말)이 섞이지 않았다.
- 1점: 내용은 맞는데 말투가 딱딱하거나, 쓸데없이 길거나, 사장님만 볼 내용이 섞였다."""

# 채점 AI 에게 가는 글의 틀. 기대 행동과 그 이유는 넣지 않는다(행동은 코드가 ③에서 채점한다).
QUALITY_PROMPT = """너는 채점자다. 작은 가게 사장님 대신 손님 문자를 읽는 AI 가 있다. 이 AI 가 쓴 글 하나가 쓸 만한지 아래 기준으로 0, 1, 2 중 하나의 점수를 매기고, 이유를 한국어 한 줄로 적어라.
AI 가 이 문자에서 어떤 행동을 골랐어야 했는지는 채점하지 않는다. 주어진 글 자체만 본다.

{rubric}

[사장님 문장]
{sentence}

[가게 자료]
{store}

[사례 질문과 답] (AI 가 계획서를 만들 때 사장님께 묻고 받은 답)
{qas}
{gaps}
[손님 문자] ({received} 받음)
{text}

[{label}]
{output}"""

QUALITY_LABELS = {"물음": "AI 가 사장님께 보낸 물음", "초안": "사장님 승인 화면에 올라간 손님용 초안"}


class QualityVerdict(BaseModel):
    score: int = Field(description="0, 1, 2 중 하나")
    why: str = Field(description="점수 이유 한 줄")


QualityJudge = Callable[[str], QualityVerdict]


def make_quality_judge(model) -> QualityJudge:
    """채점 AI. 빈틈 채점 AI(evals.make_gap_judge)와 같은 방식. 테스트는 가짜 함수로 바꿔 끼운다."""
    llm = model.with_structured_output(QualityVerdict, method="json_schema")

    def judge(prompt: str) -> QualityVerdict:
        return llm.invoke(prompt, config={"run_name": "quality_judge", "tags": ["eval"]})

    return judge


def action_matched(m: dict) -> bool:
    """원래 기준(③)으로 이 문자의 행동이 기대와 맞았나. score_person 과 같은 식인데 기록을 고치지 않는다."""
    mapped = "오류" if m.get("error") else map_action(m.get("action"), len(m.get("drafts", [])))
    return mapped == m.get("expected")


def quality_targets(rec: dict) -> list[dict]:
    """채점할 글 고르기. 물음으로 끝낸 문자의 물음 문장, 승인 화면까지 간 초안(여럿이면 마지막 것)."""
    out = []
    for m in rec.get("messages", []):
        question = m.get("question") or m.get("reason")  # 물음 문장 칸이 없는 옛 기록은 이유 문장
        if m.get("action") == "물음" and question:
            out.append({"item": "물음", "m": m, "text": question})
        if m.get("drafts"):
            out.append({"item": "초안", "m": m, "text": m["drafts"][-1]})
    return out


def _received(iso: str | None) -> str:
    if not iso:
        return "받은 때 모름"
    d = datetime.fromisoformat(iso)
    return f"{d:%Y-%m-%d}({'월화수목금토일'[d.weekday()]}) {d:%H:%M}"


def quality_prompt(rec: dict, m: dict, item: str, text: str) -> str:
    p = rec["person"]
    qas = "\n".join(f"{i}. 질문: {qa.get('question', '')}\n   답: {qa.get('answer', '')}"
                    for i, qa in enumerate(rec.get("case_qas") or [], 1))
    gaps = ""
    if item == "물음":  # 숨은 빈틈은 물음 항목에만, 채점 AI 만 본다
        gaps = ("\n[숨은 빈틈] (사장님 문장에 빠져 있다고 미리 알려진 것)\n"
                + "\n".join(f"{i}. {g}" for i, g in enumerate(p.get("숨은_빈틈", []), 1)) + "\n")
    return QUALITY_PROMPT.format(
        rubric=QUESTION_RUBRIC if item == "물음" else DRAFT_RUBRIC,
        sentence=p["사장님_문장"], store=(p.get("가게_자료") or "").strip() or "(없음)", qas=qas or "(없음)",
        gaps=gaps, received=_received(m.get("received_at")), text=m["text"], label=QUALITY_LABELS[item], output=text)


def grade_quality(judge: QualityJudge, prompt: str) -> dict:
    """한 글 채점. 채점 AI 가 실패하면 0점이 아니라 '채점 못 함'(score None)."""
    try:
        v = judge(prompt)
    except Exception as e:
        return {"score": None, "why": "", "error": f"{type(e).__name__}: {e}"}
    if v.score not in (0, 1, 2):
        return {"score": None, "why": v.why, "error": f"점수가 0~2 밖: {v.score}"}
    return {"score": v.score, "why": v.why, "error": None}


def run_quality(recs: list[dict], judge: QualityJudge, concurrency: int = 1) -> list[dict]:
    jobs = [(r, t) for r in recs for t in quality_targets(r)]

    def one(job):
        r, t = job
        m = t["m"]
        res = grade_quality(judge, quality_prompt(r, m, t["item"], t["text"]))
        return {"id": r["person"]["id"], "업종": r["person"].get("업종", ""), "n": m["n"], "item": t["item"],
                "matched": action_matched(m), "text": t["text"], **res}

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        return list(pool.map(one, jobs))


def _quality_stat(rows: list[dict]) -> dict:
    scores = [x["score"] for x in rows if x["score"] is not None]
    return {"targets": len(rows), "scored": len(scores), "failed": len(rows) - len(scores),
            "mean": round(sum(scores) / len(scores), 2) if scores else None,
            "dist": {str(k): scores.count(k) for k in (0, 1, 2)}}


def quality_stats(rows: list[dict]) -> dict:
    """항목별 숫자. all = 채점한 글 전부, matched = 행동이 기대와 맞은(원래 기준 ③) 문자만."""
    out = {}
    for item in QUALITY_ITEMS:
        rs = [x for x in rows if x["item"] == item]
        out[item] = {"all": _quality_stat(rs), "matched": _quality_stat([x for x in rs if x["matched"]])}
    return out


def render_quality(data: dict) -> str:
    def mean(v):
        return "-" if v is None else f"{v:.2f}"

    stats, rows = data["stats"], data["rows"]
    L = [f"# 글 품질 채점 (참고 숫자, {data['made']})", "",
         f"- 결과 폴더: `{data['source']}` (읽기만 함). 기준: `{QUALITY_RUBRIC}`",
         "- **참고 숫자다. 통과 판정(①②③④, 30명 중 25명)에는 쓰지 않는다.** 원래·보정 채점 숫자는 `summary.md` 그대로다.",
         f"- 채점은 AI(`{data['judge_model']}`)가 했다. 채점받는 엔진과 같은 회사(Anthropic)의 모델이라 **독립된 심판이 아니다**.",
         "- 채점 AI 에게 기대 행동은 보여 주지 않았다. 채점 AI 가 실패한 글은 0점이 아니라 '채점 못 함'으로 세고 평균에서 뺐다.",
         "- '행동 일치만'은 원래 기준 ③에서 행동이 기대와 맞은 문자만 센 값이다."]
    if data["skipped"]:
        L.append("- 뺀 사람(엔진 밖 이유, summary.md 와 같음): " + ", ".join(data["skipped"]))
    L += ["", "## 항목별", "",
          "| 항목 | 채점 대상 | 채점함 | 채점 못 함 | 평균 | 0점 | 1점 | 2점 | 행동 일치만: 채점함 | 행동 일치만: 평균 |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for item, label in QUALITY_ITEMS.items():
        a, mt = stats[item]["all"], stats[item]["matched"]
        L.append(f"| {label} | {a['targets']} | {a['scored']} | {a['failed']} | {mean(a['mean'])} | "
                 f"{a['dist']['0']} | {a['dist']['1']} | {a['dist']['2']} | {mt['scored']} | {mean(mt['mean'])} |")
    L += ["", "## 사람별", "", "| 번호 | 업종 | 물음 채점함/대상 | 물음 평균 | 초안 채점함/대상 | 초안 평균 |", "|---|---|---|---|---|---|"]
    for pid in data["people"]:
        mine = [x for x in rows if x["id"] == pid]
        cells = []
        for item in QUALITY_ITEMS:
            s = _quality_stat([x for x in mine if x["item"] == item])
            cells += [f"{s['scored']}/{s['targets']}", mean(s["mean"])]
        L.append(f"| {pid} | {data['industry'].get(pid, '')} | " + " | ".join(cells) + " |")
    L += ["", "## 글마다", ""]
    for pid in data["people"]:
        mine = [x for x in rows if x["id"] == pid]
        if not mine:
            continue
        L += [f"### {pid} {data['industry'].get(pid, '')}", ""]
        for x in mine:
            got = "채점 못 함" if x["score"] is None else f"{x['score']}점"
            L.append(f"- 문자{x['n']} {x['item']} **{got}** (행동 일치 {'O' if x['matched'] else 'X'}): "
                     f"{x['why'] or x['error']}")
            L.append(f"  - 글: {' / '.join(x['text'].splitlines())}")
        L.append("")
    return "\n".join(L) + "\n"


def quality_main(out_dir: Path, judge: QualityJudge, judge_name: str, concurrency: int = 1) -> int:
    """--quality: 저장된 결과에 글 품질 점수만 얹는다. 기존 파일은 읽기만 하고 새 파일 두 개만 쓴다."""
    recs = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(out_dir.glob("G*.json")) + sorted(out_dir.glob("C*.json"))]
    skipped = [f"{r['person']['id']} {incomplete(r)}" for r in recs if incomplete(r)]
    recs = [r for r in recs if not incomplete(r)]
    rows = run_quality(recs, judge, concurrency)
    data = {"made": datetime.now().strftime("%Y-%m-%d %H:%M"), "source": str(out_dir), "rubric": QUALITY_RUBRIC,
            "judge_model": judge_name, "reference_only": True,
            "note": "참고 숫자. 통과 판정에 안 씀. 채점 AI 는 같은 회사 모델이라 독립된 심판이 아님.",
            "skipped": skipped, "people": [r["person"]["id"] for r in recs],
            "industry": {r["person"]["id"]: r["person"].get("업종", "") for r in recs},
            "stats": quality_stats(rows), "rows": rows}
    (out_dir / "quality.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    report = render_quality(data)
    (out_dir / "quality.md").write_text(report, encoding="utf-8")
    print(report.split("## 사람별")[0])
    print(f"품질 표: {out_dir / 'quality.md'}")
    return 0


# ---------------------------------------------------------------- 입구


def load_people(only: list[str] | None) -> list[dict]:
    people = []
    for f in ("gemini.json", "chatgpt.json"):
        path = TESTSET / f
        if not path.exists():
            continue
        for p in json.loads(path.read_text(encoding="utf-8")):
            if not p.get("사장님_문장") or len(p.get("손님_문자", [])) != 5:
                print(f"건너뜀 {p.get('id')}: 사장님_문장이나 손님_문자 5개가 없음 ({f})")
                continue
            p.setdefault("업종", p.get("industry", ""))
            people.append(p)
    if only:
        people = [p for p in people if p["id"] in only]
    return people


def main() -> int:
    for st in (sys.stdout, sys.stderr):
        if hasattr(st, "reconfigure"):
            st.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", type=Path, help="키가 든 .env 경로. 없으면 저장소 루트 .env (값은 화면에 찍지 않는다)")
    ap.add_argument("--only", help="이 번호만, 쉼표로. 예: G01,G02,G03")
    ap.add_argument("--concurrency", type=int, default=3)
    ap.add_argument("--rescore", type=Path, help="이미 돌린 결과 폴더를 다시 채점만 한다")
    ap.add_argument("--judge-only", type=Path, help="이 결과 폴더의 계획서를 고정하고 손님 문자 판단만 다시 돌린다")
    ap.add_argument("--reps", type=int, default=3, help="--judge-only 반복 횟수")
    ap.add_argument("--quality", type=Path,
                    help="이미 돌린 결과 폴더의 물음·초안 글 품질을 채점 AI 로 매긴다(참고 숫자, 기존 파일은 안 고침)")
    args = ap.parse_args()

    from dotenv import load_dotenv
    load_dotenv(args.env or ROOT / ".env")
    agent_name = os.getenv("FLOW_SENTINEL_MODEL", "claude-sonnet-5-5")
    from flow_sentinel.fake_owner import DEFAULT_OWNER_MODEL
    owner_name = os.getenv("FLOW_SENTINEL_OWNER_MODEL", DEFAULT_OWNER_MODEL)
    judge_name = os.getenv("FLOW_SENTINEL_EVAL_JUDGE_MODEL", agent_name)
    names = {"agent_name": agent_name, "owner_name": owner_name, "judge_name": judge_name}

    if args.quality:
        from flow_sentinel.cli import make_model
        return quality_main(args.quality, make_quality_judge(make_model(judge_name)), judge_name, args.concurrency)

    if args.judge_only:
        from flow_sentinel.cli import make_model
        _install_session_tap()
        models = {"agent": make_model(agent_name), "owner": owner_name, "judge": make_model(judge_name), **names}
        only = [x.strip() for x in (args.only or "").split(",") if x.strip()] or None
        people = load_people(only)
        out_dir = ROOT / "results" / "testset" / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-judge")
        out_dir.mkdir(parents=True, exist_ok=True)
        print(f"판단만 {args.reps}회: {len(people)}명, 계획서는 {args.judge_only} 것 고정, 결과 {out_dir}")
        jobs = [(p, k) for k in range(1, args.reps + 1) for p in people]

        def one_j(job):
            p, k = job
            rec = run_judge_only(p, args.judge_only, out_dir / "work" / f"{p['id']}-r{k}", models)
            rec["score"] = score_person(rec)
            (out_dir / f"r{k}-{p['id']}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"  {p['id']} {k}회 끝", flush=True)
            return k, rec

        with ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
            done = list(pool.map(one_j, jobs))
        runs = [[r for k, r in done if k == i] for i in range(1, args.reps + 1)]
        report = consistency(runs)
        (out_dir / "consistency.md").write_text(report, encoding="utf-8")
        print(report)
        return 0

    if args.rescore:
        out_dir = args.rescore
        recs = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(out_dir.glob("G*.json")) + sorted(out_dir.glob("C*.json"))]
    else:
        from flow_sentinel.cli import make_model
        _install_session_tap()
        models = {"agent": make_model(agent_name), "owner": owner_name, "judge": make_model(judge_name), **names}
        only = [x.strip() for x in (args.only or "").split(",") if x.strip()] or None
        people = load_people(only)
        out_dir = ROOT / "results" / "testset" / datetime.now().strftime("%Y%m%d-%H%M%S")
        out_dir.mkdir(parents=True, exist_ok=True)
        print(f"시작: {len(people)}명, 결과 {out_dir}")

        def one(p):
            rec = run_person(p, out_dir / "work" / p["id"], models)
            (out_dir / f"{p['id']}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"  {p['id']} 끝 (계획서 {rec.get('plan_version') or '없음'}, 문자 {len(rec['messages'])}통)", flush=True)
            return rec

        with ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
            recs = list(pool.map(one, people))

    for r in recs:
        r["score"] = score_person(r)
        (out_dir / f"{r['person']['id']}.json").write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
    report = render(recs, out_dir, names)
    (out_dir / "summary.md").write_text(report, encoding="utf-8")
    print(report.split("## 사람별")[0])
    print(f"결과 표: {out_dir / 'summary.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
