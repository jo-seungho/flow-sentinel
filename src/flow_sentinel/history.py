"""이력과 판례 (LLM 없이 도는 순수 코드).

    state/<가게>/history.json     건(case), 진행 예정(pending), 판단 기록, 보낸 메시지의 멱등키
    state/<가게>/precedents.json  판례: 사장님이 거절·취소하거나 AI 물음에 답하며 남긴 사유 (사람이 판정한 것만)

'건'은 고객 한 명의 일 하나다(주문 하나, 보강 하나). 정정이 오면 같은 건의 버전이 올라간다.

'진행 예정'은 AI가 사장님께 물음으로 넘긴 메시지다. 사장님이 아직 아무것도 정하지 않았으니 건(진행 중인 일)이 아니다.
같은 고객이 같은 문자를 다시 보내면 이 칸을 근거로 침묵하고(사장님께 두 번 묻지 않음), 사장님이 답하면 닫힌다.
(2026-12-14 자기 결정: "물음으로 끝난 문자는 승인 안 됐으니 진행 중인 일로 분류하면 안 된다. 임시 분류 영역이 필요하다")
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from typing import Any

_LOCKS: dict[Path, threading.RLock] = {}  # 파일 경로마다 잠금 하나 (저장소를 새로 만들어도 같은 잠금을 쓴다)
_LOCKS_GUARD = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class _JsonFile:
    def __init__(self, path: Path, empty: Any):
        self.path = path
        self.empty = empty
        with _LOCKS_GUARD:
            self.lock = _LOCKS.setdefault(path.resolve(), threading.RLock())

    def load(self) -> Any:
        with self.lock:  # 다른 스레드가 쓰는 중이면 다 쓸 때까지 기다렸다 읽는다
            if not self.path.exists():
                return json.loads(json.dumps(self.empty))
            return json.loads(self.path.read_text(encoding="utf-8"))

    def save(self, data: Any) -> None:
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _locked(method):
    """읽고-고치고-쓰는 메서드 하나를 잠금 안에서 돌린다. 그 사이 다른 스레드의 쓰기가 끼어들어 변경이 사라지지 않게."""
    @wraps(method)
    def run(self, *args, **kwargs):
        with self.file.lock:
            return method(self, *args, **kwargs)
    return run


class HistoryStore:
    def __init__(self, state_dir: Path, owner_id: str):
        self.file = _JsonFile(state_dir / owner_id / "history.json", {"cases": {}, "pending": {}, "decisions": [], "sent": [], "processed": []})

    def load(self) -> dict[str, Any]:
        return self.file.load()

    # --- 건 ---
    @_locked
    def open_case(self, case_id: str, customer: str, facts: dict, event_id: str) -> None:
        h = self.load()
        if case_id in h["cases"]:
            raise ValueError(f"건 {case_id} 가 이미 있다")
        h["cases"][case_id] = {
            "customer": customer,
            "version": 1,
            "status": "열림",
            "facts": facts,
            "facts_history": [facts],
            "events": [event_id],
        }
        self.file.save(h)

    @_locked
    def revise_case(self, case_id: str, facts: dict, event_id: str) -> int:
        """정정·취소: 사실을 바꾸고(취소면 그대로) 버전을 올린다. 새 버전 번호를 돌려준다."""
        h = self.load()
        c = h["cases"][case_id]
        c["version"] += 1
        c["facts"] = facts
        c["facts_history"].append(facts)
        c["events"].append(event_id)
        self.file.save(h)
        return c["version"]

    @_locked
    def set_status(self, case_id: str, status: str) -> None:
        h = self.load()
        h["cases"][case_id]["status"] = status
        self.file.save(h)

    def case(self, case_id: str) -> dict | None:
        return self.load()["cases"].get(case_id)

    # --- 진행 예정 (사장님 답을 기다리는 물음) ---
    WAITING = "사장님 답 기다림"

    @_locked
    def add_pending(self, pending_id: str, customer: str, facts: dict, event_id: str, question: str,
                    case_id: str | None = None) -> None:
        h = self.load()
        items = h.setdefault("pending", {})
        if pending_id not in items:  # 같은 이벤트를 다시 돌린 경우엔 있던 것을 둔다
            items[pending_id] = {"customer": customer, "status": self.WAITING, "question": question,
                                 "facts_history": [facts], "events": [event_id], "case_id": case_id, "at": _now()}
            self.file.save(h)

    def pending(self, pending_id: str) -> dict | None:
        return self.load().get("pending", {}).get(pending_id)

    @_locked
    def close_pending(self, pending_id: str, status: str, answer: str | None = None,
                      precedent_id: str | None = None) -> None:
        """진행 예정을 닫는다. 사장님이 답했으면 그 답과 판례 번호도 적는다(끊긴 뒤 다시 돌릴 때 다시 묻지 않으려고)."""
        h = self.load()
        item = h.setdefault("pending", {}).get(pending_id)
        if item is None:
            return
        item.update(status=status, answer=answer, closed_at=_now())
        if precedent_id:
            item["precedent_id"] = precedent_id
        self.file.save(h)

    @_locked
    def reopen_pending(self, pending_id: str, question: str) -> None:
        """사장님 답으로 다시 판단했는데도 사장님이 정할 게 남았다. 진행 예정을 다시 '답 기다림'으로 둔다.
        앞서 받은 답은 지우지 않고 earlier 칸으로 옮긴다."""
        h = self.load()
        item = h.setdefault("pending", {}).get(pending_id)
        if item is None:
            return
        item.setdefault("earlier", []).append(
            {k: item.get(k) for k in ("question", "answer", "precedent_id", "closed_at")})
        for k in ("answer", "precedent_id", "closed_at"):
            item.pop(k, None)
        item.update(status=self.WAITING, question=question)
        self.file.save(h)

    # --- 판단 기록 ---
    @_locked
    def add_decision(self, record: dict) -> None:
        h = self.load()
        h["decisions"].append({**record, "at": _now()})
        self.file.save(h)

    @_locked
    def retire_attempt(self, event_id: str) -> None:
        """끊긴 1차 시도의 판단 기록을 decisions 에서 retried 칸으로 옮긴다(지우지 않음). 다시 돌리기 전에 부른다.
        판단 기록을 읽는 쪽(평가·화면·trace 내보내기)이 이벤트마다 마지막 시도의 한 줄만 보게 하려는 것이다.
        표시만 붙여 decisions 에 두면 읽는 쪽마다 표시를 걸러야 해서 따로 옮긴다."""
        h = self.load()
        old = [d for d in h["decisions"] if d.get("event_id") == event_id]
        if not old:
            return
        h["decisions"] = [d for d in h["decisions"] if d.get("event_id") != event_id]
        h.setdefault("retried", []).extend({**d, "retried_at": _now()} for d in old)
        self.file.save(h)

    # --- 다 처리한 이벤트 (run 을 다시 돌리면 건너뛴다) ---
    def processed(self) -> list[str]:
        return self.load().get("processed", [])

    @_locked
    def mark_processed(self, event_id: str) -> None:
        h = self.load()
        done = h.setdefault("processed", [])
        if event_id not in done:
            done.append(event_id)
        self.file.save(h)

    # --- 보낸 메시지 (멱등키) ---
    def was_sent(self, key: str) -> bool:
        return key in self.load()["sent"]

    @_locked
    def mark_sent(self, key: str) -> None:
        h = self.load()
        h["sent"].append(key)
        self.file.save(h)


class PrecedentStore:
    def __init__(self, state_dir: Path, owner_id: str):
        self.file = _JsonFile(state_dir / owner_id / "precedents.json", [])

    def all(self) -> list[dict]:
        return self.file.load()

    @_locked
    def add(self, *, customer: str, case_id: str, situation: str, decision: str, reason: str) -> str:
        """사장님 판정 하나를 판례로 남긴다 (runner.py: 승인 화면에서 거절·취소를 누르거나, AI 물음에 답하면 부른다)."""
        items = self.all()
        pid = f"P{len(items) + 1}"
        items.append(
            {"id": pid, "customer": customer, "case_id": case_id, "situation": situation,
             "decision": decision, "reason": reason, "at": _now()}
        )
        self.file.save(items)
        return pid

    def get(self, pid: str) -> dict | None:
        return next((p for p in self.all() if p["id"] == pid), None)

    @_locked
    def update(self, pid: str, **fields: Any) -> None:
        """판례에 기록을 덧붙인다. '규칙으로 올릴까요?' 답(promotion)과 적용 범위 칸(scope, lesson, lesson_by,
        clause_ids. scope.py)이 여기로 들어온다. 판정 자체(decision·reason)는 사람이 내린 것이라 고치지 않는다."""
        if {"decision", "reason", "customer", "situation"} & set(fields):
            raise ValueError("판례의 판정 내용은 고치지 않는다")
        items = self.all()
        for p in items:
            if p["id"] == pid:
                p.update(fields)
                self.file.save(items)
                return
        raise KeyError(pid)

    def related(self, customer: str | None = None) -> list[dict]:
        """같은 고객 판례를 먼저, 나머지를 뒤에. 고르는 건 AI가, 근거로 대는 건 기록에 남는다."""
        items = self.all()
        if customer is None:
            return items
        return [p for p in items if p["customer"] == customer] + [p for p in items if p["customer"] != customer]
