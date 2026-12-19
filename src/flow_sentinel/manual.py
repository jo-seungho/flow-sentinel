"""가게 매뉴얼 내보내기: 승인된 계획서·판례·이력을 사장님이 알바에게 줄 수 있는 마크다운 한 장으로 옮겨 적는다.

AI 를 부르지 않는다. 저장된 기록을 코드가 그대로 옮겨 적기만 한다(요약·다듬기·새 문장 없음).
사장님 원문(procedure.md 본문, 판례의 사장님 말)은 글자 그대로 넣는다. 숫자는 저장된 기록에서 센 것만 쓴다.

판례의 lesson(배운 것)·scope(적용 범위)·clause_ids(어느 조항의 예외인지)는 나중에 생기는 선택 칸이다.
있으면 그대로 풀어 쓰고, 없으면 그 줄을 빼거나 예전 기록(규칙으로 올렸나)으로 범위를 적는다.

조항은 번호(C1) 대신 이름(계획서의 title, 없으면 '규칙 N')으로, 판례는 P1 대신 '1번 판례'로 적는다(labels.py).
AI 가 쓴 글(배운 것, AI 물음) 속 조항 번호도 이름으로 바꿔 적는다. 사장님 말은 글자 그대로 둔다.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import scope as scope_mod
from . import settings as settings_mod
from .history import HistoryStore, PrecedentStore
from .labels import GONE, clause_labels, name_clauses, plain_words, precedent_label
from .storage import Owner, PlanStore, list_new_shops, load_owner, owners_in_shop, plan_status
from .workflow import work_flow

KST = timezone(timedelta(hours=9))

# 직원이 할 수 있는 일 (owner.json 의 capabilities) → 사람 말
CAPABILITY_KO = {"send_message": "손님 문자 보내기", "record_schedule": "일정 넣기", "record_ledger": "장부 적기"}
# 조항 출처 → 사람 말. '판례'는 어느 판례에서 왔는지 따로 찾아 붙인다
SOURCE_KO = {"문장": "사장님 문장", "가게 자료": "가게 자료", "사례 답": "AI 질문에 사장님이 한 답",
             "거절 사유": "사장님이 계획서를 고쳐 달라고 한 말"}
# 판례의 사장님 결정 → 사람 말
DECISION_KO = {"취소": "이 문자 일을 끝냄", "답": "AI 질문에 답함"}
STATUS_KO = {"approved": "승인", "rejected": "거절"}
# 판례 상황 글(runner.py 가 쓰는 꼴) 안에서 AI 쪽 내용이 시작되는 표시 → 사람 말
_AI_PART = (("보내려던 초안: ", "AI가 보내려던 답장"), ("하려던 일: ", "AI가 하려던 일"), ("AI 물음: ", "AI가 물은 것"))
_OWNER_ACTIONS = ("승인", "거절", "취소", "답")


def _now() -> datetime:
    return datetime.now(KST)


def _when(iso: str | None) -> str:
    """저장된 시각(ISO)을 한국 시각 'YYYY-MM-DD HH:MM' 으로. 읽을 수 없으면 원래 글 그대로."""
    if not iso:
        return "시각 기록 없음"
    try:
        return datetime.fromisoformat(iso).astimezone(KST).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return iso


def _fence(text: str) -> str:
    """원문을 글자 그대로 보이게 코드 칸으로 감싼다. 원문에 ``` 가 있으면 더 긴 울타리를 쓴다."""
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    bar = "`" * max(3, longest + 1)
    return f"{bar}text\n{text}\n{bar}"


def _clause_key(c: dict) -> tuple[int, str]:
    m = re.search(r"\d+", str(c.get("id", "")))
    return (int(m.group()) if m else 10**9, str(c.get("id", "")))


def _promoted_clauses(versions: list[dict]) -> dict[tuple, str]:
    """판례에서 올라온 안(promoted_from)이 처음 들여온 '판례' 출처 조항 → 그 판례 번호."""
    seen: set[tuple] = set()
    found: dict[tuple, str] = {}
    for v in versions:
        if v.get("status") != "approved":
            continue
        for c in (v.get("plan") or {}).get("clauses", []):
            key = (c.get("id"), c.get("when"), c.get("then"))
            if key not in seen and c.get("source") == "판례" and v.get("promoted_from"):
                found[key] = v["promoted_from"]
            seen.add(key)
    return found


def _source(c: dict, promoted: dict[tuple, str]) -> str:
    src = c.get("source", "")
    if src == "판례":
        pid = promoted.get((c.get("id"), c.get("when"), c.get("then")))
        return f"{precedent_label(pid)}에서 올라옴" if pid else "사장님 결정에서 올라옴"
    return SOURCE_KO.get(src, src or "기록 없음")


def _split_situation(situation: str) -> tuple[str, str | None, str | None]:
    """판례 상황 글을 (손님 문자, AI 쪽 이름, AI 쪽 내용)으로 나눈다. 모르는 꼴이면 통째로 손님 문자 칸에 둔다."""
    text = situation
    if text.startswith("고객: "):
        text = text[len("고객: "):]
    for mark, label in _AI_PART:
        head, sep, tail = text.rpartition(" / " + mark)
        if sep:
            return head, label, tail
    return text, None, None


def _scope_line(p: dict, now: datetime | None = None) -> str:
    """판례의 적용 범위. scope 칸이 있으면 그대로 풀어 쓰고, 없으면 규칙으로 올렸는지로 정한다.
    now(매뉴얼을 만드는 때)를 주면 한정 판례의 기한이 그날 기준으로 지났을 때 '(기한 지남)'을 붙인다(scope.expired)."""
    line = _scope_words(p)
    if now is not None and scope_mod.expired(p, now.isoformat()):
        line += " (기한 지남)"
    return line


def _scope_words(p: dict) -> str:
    promo = p.get("promotion") or {}
    promoted = promo.get("result") == "승인" and promo.get("plan_version")
    rule = f"규칙이 됨 → {promo['plan_version']}번째 계획서" if promoted else None
    scope = p.get("scope")
    if isinstance(scope, dict) and scope.get("kind") in ("once", "limited", "rule"):
        kind = scope["kind"]
        if kind == "once":
            return "이번만"
        if kind == "rule":
            return rule or "규칙으로 올리기로 함 (아직 계획서에 들어가지 않음)"
        who = {"customer": "이 손님만", "everyone": "모든 손님"}.get(scope.get("who"), "대상 기록 없음")
        until = scope.get("until")
        return f"{who}, {until} 까지" if until else f"{who}, 기한 없음"
    return rule or "이번만"


def _precedent_block(p: dict, h: str, now: datetime | None = None, labels: dict[str, str] | None = None) -> list[str]:
    labels = labels or {}
    customer, ai_label, ai_text = _split_situation(p.get("situation", ""))
    decision = p.get("decision", "")
    if decision == "거절":
        said = "이 초안은 보내지 않음" if ai_label == "AI가 보내려던 답장" else "이 일은 하지 않음"
    else:
        said = DECISION_KO.get(decision, decision)
    lines = [f"{h} {precedent_label(p.get('id', ''))} · {p.get('customer', '')} · {_when(p.get('at'))}", "",
             f"- 상황(손님 문자): {customer}"]
    if ai_label:
        lines.append(f"- {ai_label}: {plain_words(name_clauses(ai_text, labels))}")
    # '사장님 결정'은 이 기록 전체의 이름이라, 무엇을 골랐는지는 '사장님이 고른 것'으로 적는다
    lines += [f"- 사장님이 고른 것: {said}", f"- 사장님 말: {p.get('reason', '')}"]
    if p.get("lesson"):
        lines.append(f"- 배운 것: {plain_words(name_clauses(p['lesson'], labels))}")
    lines.append(f"- 어디까지: {_scope_line(p, now)}")
    if p.get("clause_ids"):
        names = ", ".join(labels.get(c, GONE) for c in p["clause_ids"])
        # 규칙이 된 결정은 그 규칙의 '예외'가 아니다 (점검 47·M3)
        promoted = (p.get("promotion") or {}).get("result") == "승인"
        lines.append(f"- {'관련 규칙' if promoted else '이 규칙의 예외'}: {names}")
    return lines + [""]


def _version_line(v: dict) -> str:
    parts = [f"{v.get('version')}번째 계획서", _when(v.get("saved_at")), STATUS_KO.get(v.get("status"), v.get("status", ""))]
    if v.get("promoted_from"):
        parts.append(f"{precedent_label(v['promoted_from'])}에서 올라옴")
    if v.get("restored_from") is not None:
        parts.append(f"{v['restored_from']}번째 계획서에서 되돌림")
    reason = v.get("reason")
    if reason and reason != f"{v.get('restored_from')}안에서 되돌림":
        parts.append(("고쳐 달라고 한 말: " if v.get("status") == "rejected" else "사유: ") + reason)
    return "- " + " · ".join(parts)


def _flow_lines(flow: dict) -> list[str]:
    """일하는 순서(workflow.work_flow)를 글로. 화면 계획서 탭의 상자와 같은 내용이다."""
    out = ["문자 한 통을 받으면 이 순서로 일해요.", ""]
    for i, step in enumerate(flow["steps"], 1):
        out.append(f"{i}. {step}")
        if i == flow["route_step"]:
            for r in flow["routes"]:
                n = f" (이 계획서의 규칙 {r['count']}개)" if r["count"] is not None and r["key"] != "ask" else (
                    f" (아직 정하지 않은 것 {r['count']}개)" if r["count"] is not None else "")
                out.append(f"   - {r['title']}{n}: {r['note']}")
    if flow.get("note"):
        out += ["", f"주의: {flow['note']}"]
    return out + [""]


def _counts(history: dict, sends: bool = True) -> list[str]:
    """받은 문자 수와 사장님이 누른 횟수. 판단 기록(decisions)과 다 처리한 문자 목록(processed)에서 센다.
    손님 문자를 보내지 않는 직원(일정·장부)에게 오는 것은 부탁이라 '받은 일'로 적는다."""
    decisions = history.get("decisions", [])
    received = set(history.get("processed", [])) | {d["event_id"] for d in decisions if d.get("event_id")}
    lines = [f"- {'받은 문자' if sends else '받은 일'}: {len(received)}{'통' if sends else '건'}"]
    for word in _OWNER_ACTIONS:
        n = sum(1 for d in decisions if d.get("action") == f"사장님 {word}")
        lines.append(f"- 사장님이 {word}한 횟수: {n}번")
    return lines


def render_owner(owner: Owner, state_dir: Path, *, level: int = 1, now: datetime | None = None,
                 with_when: bool = True) -> str:
    """직원 한 명의 매뉴얼. level 은 맨 위 제목의 # 개수(가게 문서에 이어 붙일 때 2)."""
    h1, h2, h3 = "#" * level, "#" * (level + 1), "#" * (level + 2)
    store = PlanStore(state_dir, owner.id)
    versions = store.versions()
    latest = store.latest_approved()
    precedents = PrecedentStore(state_dir, owner.id).all()

    out = [f"{h1} {owner.shop_name} · {owner.role} 매뉴얼", "",
           f"- 가게: {owner.shop_name}",
           f"- 직원 역할: {owner.role}",
           f"- 할 수 있는 일: {', '.join(CAPABILITY_KO.get(c, c) for c in owner.capabilities)}"]
    if with_when:
        out.append(f"- 만든 때: {(now or _now()).strftime('%Y-%m-%d %H:%M')}")
    if latest is None:
        return "\n".join(out + ["", "아직 승인된 계획서가 없어요.", ""])
    out.append(f"- 기준: {latest['version']}번째 계획서, 사장님 결정 {len(precedents)}건")
    if plan_status(owner, store)["stale"]:
        out.append("- 주의: 계획서를 승인한 뒤에 사장님 문장이 바뀌었어요. 아래 규칙은 바뀌기 전 문장 기준이에요.")

    out += ["", f"{h2} 1. 사장님이 쓴 원문", "", _fence(owner.read_procedure()), ""]

    plan = latest.get("plan") or {}
    promoted = _promoted_clauses(versions)
    labels = clause_labels(plan)
    out += [f"{h2} 2. 규칙 ({latest['version']}번째 계획서)", ""]
    if plan.get("summary"):
        out += [f"요약: {plan['summary']}", ""]
    for c in sorted(plan.get("clauses", []), key=_clause_key):
        need = " **(사장님 승인 필요)**" if c.get("owner_approval") else ""
        out += [f"- **{labels.get(str(c.get('id', '')), GONE)}:** {c.get('when', '')} → {c.get('then', '')}{need}",
                f"  - 출처: {_source(c, promoted)}"]
    out.append("")

    flow = work_flow(owner.capabilities, plan, settings=settings_mod.load_settings(state_dir, owner.id),
                     stale=bool(plan_status(owner, store)["stale"]))
    out += [f"{h2} 3. 일하는 순서", ""] + _flow_lines(flow)

    out += [f"{h2} 4. 사장님 결정 ({len(precedents)}건)", ""]
    if precedents:
        for p in precedents:
            out += _precedent_block(p, h3, now or _now(), labels)
    else:
        out += ["아직 사장님 결정이 없어요.", ""]

    questions = plan.get("open_questions") or []
    out += [f"{h2} 5. 아직 정하지 않은 것", ""]
    out += [f"- {q}" for q in questions] if questions else ["없어요."]
    out.append("")

    out += [f"{h2} 6. 바뀐 기록", ""] + [_version_line(v) for v in versions] + [""]
    out += [f"{h2} 7. 숫자", ""] + _counts(HistoryStore(state_dir, owner.id).load(),
                                           "send_message" in owner.capabilities) + [""]
    return "\n".join(out)


def render_owner_manual(data_dir: Path, state_dir: Path, owner_id: str, *, now: datetime | None = None) -> str:
    return render_owner(load_owner(data_dir, owner_id, state_dir), state_dir, now=now)


def render_shop_manual(data_dir: Path, state_dir: Path, shop_id: str, *, now: datetime | None = None) -> str:
    """가게 직원 전부를 한 문서로. 맨 위에 가게 이름과 직원 목록, 그 뒤에 직원별 매뉴얼.
    준비된 직원(data/owners) 다음에 화면에서 만든 직원(state/new_shops)도 같은 가게면 모은다."""
    ids = owners_in_shop(data_dir, shop_id)
    ids += [oid for oid in list_new_shops(state_dir) if load_owner(data_dir, oid, state_dir).shop_id == shop_id]
    if not ids:
        raise SystemExit(f"'{shop_id}' 가게에 속한 직원이 없어요.")
    owners = [load_owner(data_dir, oid, state_dir) for oid in ids]
    stamp = (now or _now()).strftime("%Y-%m-%d %H:%M")
    out = [f"# {owners[0].shop_name} 운영 매뉴얼", "",
           f"- 가게: {owners[0].shop_name}",
           f"- 만든 때: {stamp}",
           f"- 직원 {len(owners)}명: {', '.join(o.role for o in owners)}", ""]
    for o in owners:
        out += ["---", "", render_owner(o, state_dir, level=2, with_when=False)]
    return "\n".join(out)
