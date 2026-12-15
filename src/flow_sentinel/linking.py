"""중복·정정 연결과 바뀐 점 계산 (LLM 없이).

AI(분류 도구)는 메시지가 '새 요청인지 정정인지'까지만 말한다.
어느 건과 같은지, 무엇이 바뀌었는지는 여기서 사실 비교로 정한다.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any


def _norm(s: Any) -> Any:
    if isinstance(s, str):
        return re.sub(r"\s+", "", s).lower()
    return s


def _norm_time(s: Any) -> Any:
    """'2026-12-15T15:00' 과 '2026-12-15T15:00:00+09:00' 은 같은 시각이다. 분 단위까지만 본다.
    (분류 AI가 같은 시각을 초·시간대를 붙여 쓰거나 빼고 쓸 때가 있다)"""
    if not isinstance(s, str):
        return s
    try:
        return datetime.fromisoformat(s.strip()).strftime("%Y-%m-%dT%H:%M")
    except ValueError:
        return _norm(s)


def fact_key(facts: dict) -> tuple:
    """같은 요청인지 볼 때 쓰는 열쇠. 말투·띄어쓰기·요약 문장은 안 본다."""
    items = tuple(sorted((_norm(i["name"]), int(i["qty"])) for i in facts.get("items", [])))
    dist = facts.get("distance_km")
    return (items, _norm_time(facts.get("target_at")), _norm(facts.get("person")),
            float(dist) if dist is not None else None)


def same_text_key(text: str) -> str:
    """띄어쓰기·문장부호·이모티콘을 뺀 글자만. '보강 잡아주실 수 있을까요?' 와 '보강잡아주실수있을까요' 는 같다."""
    return re.sub(r"[^0-9A-Za-z가-힣]", "", text or "").lower()


def find_duplicate(history: dict, customer: str, facts: dict, skip: str | None = None) -> str | None:
    """같은 고객이 같은 내용으로 다시 보낸 '새 요청'이면 그 건 번호. 종료된 건도 포함(종료 후 재전송은 침묵).

    1) 글자가 그대로 같은 메시지면 분류 결과와 상관없이 중복이다.
       (실제 평가 T18: 취소된 보강 요청을 똑같이 다시 보냈는데, 날짜가 비어 분류돼 새 건으로 열렸다)
    2) 아니면 분류된 사실(품목·수량·날짜·대상·거리)로 비교한다.
    skip 은 빼고 보는 이벤트 번호다. 끊긴 뒤 같은 이벤트를 다시 돌리면 1차 시도가 남긴 기록이 자기 자신의
    중복이 되지 않게 지금 이벤트 번호를 넘긴다. 그 이벤트가 연 건(건 번호 = 이벤트 번호)도, 그 이벤트가
    정정으로 다른 건에 붙인 사실도 빼고 본다.
    (정정 문자를 끊긴 뒤 다시 돌리면, 1차 시도가 원래 건에 붙여 둔 자기 글자를 '중복'으로 봤다)"""
    src = same_text_key(facts.get("source_text", ""))
    if src:
        for cid, c in history["cases"].items():
            if cid != skip and c["customer"] == customer and any(
                    same_text_key(f.get("source_text", "")) == src for f in _facts_except(c, skip)):
                return cid
    if facts.get("kind") != "새 요청":
        return None
    if not facts.get("items") and not facts.get("target_at"):
        # 품목도 날짜도 없으면 사람 이름만 남아 '같은 학생의 다른 일'(보강 vs 환불)까지 중복으로 묶인다.
        # 실제 실행에서 A4 환불 문의가 A2 보강 건의 중복으로 붙었던 것을 고침. 이럴 땐 중복이라 하지 않는다.
        return None
    key = fact_key(facts)
    for cid, c in history["cases"].items():
        if cid == skip or c["customer"] != customer:
            continue
        if any(fact_key(f) == key for f in _facts_except(c, skip)):
            return cid
    return None


def _facts_except(case: dict, event_id: str | None) -> list[dict]:
    """건의 사실 기록 중 event_id 이벤트가 남긴 것만 뺀다. facts_history 와 events 는 같은 순서로 쌓인다."""
    events = case.get("events") or []
    return [f for i, f in enumerate(case["facts_history"])
            if event_id is None or i >= len(events) or events[i] != event_id]


def case_with_event(history: dict, customer: str, event_id: str) -> tuple[str, int] | None:
    """이 이벤트가 이미 사실을 남긴 건과 그 자리. 끊기기 전 1차 시도가 정정을 붙여 둔 경우다. 없으면 None."""
    for cid, c in history["cases"].items():
        if c["customer"] == customer and event_id in (c.get("events") or []):
            return cid, c["events"].index(event_id)
    return None


def correction_target(history: dict, customer: str) -> str | None:
    """정정이 이어질 건: 같은 고객의 가장 최근 '열림' 건."""
    open_cases = [cid for cid, c in history["cases"].items() if c["customer"] == customer and c["status"] == "열림"]
    return open_cases[-1] if open_cases else None


def merge_facts(old: dict, correction: dict) -> dict:
    """정정 메시지에 나온 칸만 덮어쓴다. 품목이 나오면 품목 목록 전체를 바꾼다("A 말고 B로")."""
    new = dict(old)
    for k in ("items", "target_at", "person", "distance_km"):
        v = correction.get(k)
        if v not in (None, [], ""):
            new[k] = v
    new["kind"] = old.get("kind", "새 요청")
    new["source_text"] = correction.get("source_text", old.get("source_text", ""))
    if correction.get("notes"):
        new["notes"] = correction["notes"]
    return new


def diff_facts(old: dict, new: dict) -> list[str]:
    """바뀐 점만 사람 말로."""
    out = []
    o = {i["name"]: int(i["qty"]) for i in old.get("items", [])}
    n = {i["name"]: int(i["qty"]) for i in new.get("items", [])}
    for name in o.keys() - n.keys():
        out.append(f"{name} {o[name]}개 → 빠짐")
    for name in n.keys() - o.keys():
        out.append(f"{name} → {n[name]}개 새로")
    for name in o.keys() & n.keys():
        if o[name] != n[name]:
            out.append(f"{name} {o[name]}개 → {n[name]}개")
    for k, label in (("target_at", "날짜·시각"), ("person", "대상"), ("distance_km", "거리")):
        if old.get(k) != new.get(k):
            out.append(f"{label} {old.get(k)} → {new.get(k)}")
    return out


def find_same_text(items: dict, customer: str, text: str) -> str | None:
    """같은 고객이 글자 그대로 같은 문자를 보냈으면 그 번호. 진행 예정(사장님 답 기다림)과 맞출 때 쓴다.
    분류 사실(날짜·품목)로는 맞추지 않는다. 사장님 답을 기다리는 동안 다른 문의를 숨기지 않게."""
    key = same_text_key(text)
    if not key:
        return None
    for pid, p in items.items():
        if p["customer"] == customer and any(same_text_key(f.get("source_text", "")) == key for f in p["facts_history"]):
            return pid
    return None
