"""가게 공유 기록: 같은 가게의 AI 직원들이 함께 읽고 쓰는 일정표·장부·인계 기록 (LLM 없이 도는 순수 코드).

폴더 구조 (저장소엔 안 들어가는 state/ 아래):
    state/_shops/<가게>/schedules.json   일정표. 확정·취소된 일정 (번호 S1, S2 ...)
    state/_shops/<가게>/ledger.json      장부. 매출·매입·환불 (번호 L1, L2 ...)
    state/_shops/<가게>/handoffs.jsonl   인계 기록. 한 직원이 한 일을 다른 직원이 읽는 한 줄씩 (번호 H1, H2 ...)

번호·시각·합계·겹치는 일정 세기는 전부 여기 코드가 한다. AI가 눈대중으로 세거나 더하지 않게 하려는 것이다.
예) 주문 직원이 "민지 님 15시 배달"을 승인받아 보내면 인계 기록에 한 줄이 남고,
    일정 직원은 그 줄을 읽어 15시에 이미 몇 건이 잡혀 있는지 check_schedule_conflicts 로 센 다음 일정을 넣는다.
(지금은 저장소만 있다. AI 직원이 이걸 쓰는 도구는 다음 단계에서 붙인다.)
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from typing import Any, Iterable

from .history import _JsonFile

SHOPS = "_shops"  # state/ 아래 가게 공유 기록 폴더 이름
ENTRY_TYPES = ("매출", "매입", "환불")
WEEKDAYS = "월화수목금토일"

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_DATETIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
_SHOP_ID = re.compile(r"[A-Za-z0-9_-]+")  # 폴더 이름으로 쓰므로 영문·숫자·_·- 만 (../ 같은 길이 못 들어오게)


def schedule_key(shop_id: str, op: str, customer: str, scheduled_at: str, title: str) -> str:
    """같은 일정 행동을 두 번 하지 않게 막는 열쇠(멱등키). 예) shop1|add|민지 님|2026-12-15T15:00|방문 상담"""
    return "|".join([shop_id, op, customer, scheduled_at, title])


def ledger_key(shop_id: str, entry_type: str, counterparty: str, occurred_at: str, amount: int, summary: str) -> str:
    """같은 장부 기록을 두 번 하지 않게 막는 열쇠(멱등키). 예) shop1|매출|민지 님|2026-12-15|180000|주문 매출"""
    return "|".join([shop_id, entry_type, counterparty, occurred_at, str(amount), summary])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_when(text: str, *, need_time: bool = False, date_only: bool = False) -> datetime:
    """'2026-12-15' 또는 '2026-12-15T15:00' 만 받는다. 그 밖의 모양이나 없는 날짜(13월 등)는 오류."""
    if not isinstance(text, str):
        raise ValueError(f"날짜·시각은 글자로 주세요: {text!r}")
    if _DATETIME.fullmatch(text) and not date_only:
        fmt = "%Y-%m-%dT%H:%M"
    elif _DATE.fullmatch(text) and not need_time:
        fmt = "%Y-%m-%d"
    else:
        want = "YYYY-MM-DD" if date_only else "YYYY-MM-DDTHH:MM" if need_time else "YYYY-MM-DD 또는 YYYY-MM-DDTHH:MM"
        raise ValueError(f"날짜·시각 모양이 틀렸어요: {text!r} ({want} 로 적어 주세요)")
    try:
        return datetime.strptime(text, fmt)
    except ValueError:
        raise ValueError(f"없는 날짜·시각이에요: {text!r}") from None


def _locked(name: str):
    """읽고-번호 정하고-쓰는 메서드 하나를 그 파일의 잠금 안에서 돌린다. 그 사이 다른 스레드의 쓰기가 끼어들지 않게."""
    def wrap(method):
        @wraps(method)
        def run(self, *args, **kwargs):
            with self._lock(name):
                return method(self, *args, **kwargs)
        return run
    return wrap


class ShopStore:
    """가게 하나의 공유 기록. 같은 shop_id 를 쓰는 직원들이 같은 파일을 읽고 쓴다."""

    def __init__(self, state_dir: Path, shop_id: str):
        if not isinstance(shop_id, str) or not _SHOP_ID.fullmatch(shop_id):
            raise ValueError(f"가게 번호는 영문·숫자·_·- 만 쓸 수 있어요: {shop_id!r}")
        self.shop_id = shop_id
        self.dir = state_dir / SHOPS / shop_id

    # ------------------------------------------------------------ 파일 읽고 쓰기

    def _lock(self, name: str):
        return _JsonFile(self.dir / name, None).lock  # history.py 의 파일마다 잠금 하나를 같이 쓴다

    def _load(self, name: str) -> dict[str, Any]:
        path = self.dir / name
        with self._lock(name):  # 다른 스레드가 쓰는 중이면 다 쓸 때까지 기다렸다 읽는다
            if not path.exists():
                return {"next_seq": 1, "items": []}
            return json.loads(path.read_text(encoding="utf-8"))

    def _save(self, name: str, data: dict[str, Any]) -> None:
        with self._lock(name):
            self.dir.mkdir(parents=True, exist_ok=True)
            (self.dir / name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    # ------------------------------------------------------------ 일정표 (schedules.json)

    @_locked("schedules.json")
    def add_schedule(self, *, title: str, scheduled_at: str, customer: str, detail: str = "",
                     clause_ids: Iterable[str] = (), source_employee: str = "", source_event_id: str = "") -> dict:
        """확정 일정 하나를 넣고 그 일정을 돌려준다. 번호(S1 ...)는 코드가 매긴다."""
        _parse_when(scheduled_at)
        data = self._load("schedules.json")
        now = _now()
        item = {
            "id": f"S{data['next_seq']}",
            "status": "확정",
            "title": title,
            "customer": customer,
            "scheduled_at": scheduled_at,
            "detail": detail,
            "source_employee": source_employee,
            "source_event_id": source_event_id,
            "clause_ids": list(clause_ids),
            "key": schedule_key(self.shop_id, "add", customer, scheduled_at, title),
            "created_at": now,
            "updated_at": now,
        }
        data["items"].append(item)
        data["next_seq"] += 1
        self._save("schedules.json", data)
        return item

    def _active(self, data: dict[str, Any], schedule_id: str) -> dict:
        for item in data["items"]:
            if item["id"] == schedule_id:
                if item["status"] != "확정":
                    raise ValueError(f"{schedule_id} 는 이미 취소된 일정이에요")
                return item
        raise ValueError(f"{schedule_id} 라는 일정이 없어요")

    @_locked("schedules.json")
    def update_schedule(self, schedule_id: str, *, title: str, scheduled_at: str, customer: str, detail: str = "",
                        clause_ids: Iterable[str] = (), source_employee: str = "",
                        source_event_id: str = "") -> dict:
        """확정 일정의 내용(시각·제목·손님·메모)을 새 값으로 바꾼다. 번호는 그대로다."""
        _parse_when(scheduled_at)
        data = self._load("schedules.json")
        item = self._active(data, schedule_id)
        item.update({
            "title": title,
            "customer": customer,
            "scheduled_at": scheduled_at,
            "detail": detail,
            "source_employee": source_employee,
            "source_event_id": source_event_id,
            "clause_ids": list(clause_ids),
            "key": schedule_key(self.shop_id, "update", customer, scheduled_at, title),
            "updated_at": _now(),
        })
        self._save("schedules.json", data)
        return item

    @_locked("schedules.json")
    def cancel_schedule(self, schedule_id: str, *, clause_ids: Iterable[str] = (), source_employee: str = "",
                        source_event_id: str = "") -> dict:
        """확정 일정을 '취소'로 바꾼다. 지우지 않고 남겨 두되, 겹침 세기에서는 빠진다."""
        data = self._load("schedules.json")
        item = self._active(data, schedule_id)
        item.update({
            "status": "취소",
            "source_employee": source_employee,
            "source_event_id": source_event_id,
            "clause_ids": list(clause_ids),
            "key": schedule_key(self.shop_id, "cancel", item["customer"], item["scheduled_at"], item["title"]),
            "updated_at": _now(),
        })
        self._save("schedules.json", data)
        return item

    def list_schedules(self, date_prefix: str | None = None, active_only: bool = True) -> list[dict]:
        """일정 목록(넣은 순서). date_prefix 를 주면 그 글자로 시작하는 시각만 (예: '2026-12-15')."""
        items = self._load("schedules.json")["items"]
        return [x for x in items
                if (not active_only or x["status"] == "확정")
                and (date_prefix is None or x["scheduled_at"].startswith(date_prefix))]

    def check_schedule_conflicts(self, scheduled_at: str, window_minutes: int = 60) -> dict:
        """그 시각에 이미 잡힌 확정 일정을 센다 (취소된 일정은 안 센다).
        - same_time_count: 시각이 똑같은 일정 수
        - window_count: 앞뒤 window_minutes 분 안(경계 포함)의 일정 수. 같은 시각 일정도 들어간다
        - day_count: 그날 전체 일정 수
        - overlaps: window_count 에 든 일정들
        날짜만 적힌 일정(시각 없음)은 그날 전체 수에만 들어간다."""
        when = _parse_when(scheduled_at, need_time=True)
        if isinstance(window_minutes, bool) or not isinstance(window_minutes, int) or window_minutes < 0:
            raise ValueError(f"앞뒤 범위(분)는 0 이상의 정수여야 해요: {window_minutes!r}")
        day = scheduled_at[:10]
        same_day = self.list_schedules(day)
        overlaps = [x for x in same_day
                    if "T" in x["scheduled_at"]
                    and abs((_parse_when(x["scheduled_at"]) - when).total_seconds()) <= window_minutes * 60]
        return {
            "scheduled_at": scheduled_at,
            "weekday": WEEKDAYS[when.weekday()],
            "window_minutes": window_minutes,
            "same_time_count": sum(1 for x in same_day if x["scheduled_at"] == scheduled_at),
            "window_count": len(overlaps),
            "day_count": len(same_day),
            "overlaps": overlaps,
        }

    # ------------------------------------------------------------ 장부 (ledger.json)

    @_locked("ledger.json")
    def add_ledger(self, *, entry_type: str, amount: int, counterparty: str, occurred_at: str, summary: str,
                   clause_ids: Iterable[str] = (), ref_id: str = "", source_employee: str = "",
                   source_event_id: str = "") -> dict:
        """장부에 1건을 넣고 그 기록을 돌려준다. 금액은 늘 양의 정수(원)이고, 빼는 건 합계 코드가 한다."""
        if entry_type not in ENTRY_TYPES:
            raise ValueError(f"장부 종류는 {', '.join(ENTRY_TYPES)} 중 하나예요: {entry_type!r}")
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
            raise ValueError(f"금액은 0보다 큰 정수(원)여야 해요: {amount!r}")
        _parse_when(occurred_at, date_only=True)
        data = self._load("ledger.json")
        item = {
            "id": f"L{data['next_seq']}",
            "entry_type": entry_type,
            "amount": amount,
            "counterparty": counterparty,
            "occurred_at": occurred_at,
            "summary": summary,
            "ref_id": ref_id,
            "source_employee": source_employee,
            "source_event_id": source_event_id,
            "clause_ids": list(clause_ids),
            "key": ledger_key(self.shop_id, entry_type, counterparty, occurred_at, amount, summary),
            "created_at": _now(),
        }
        data["items"].append(item)
        data["next_seq"] += 1
        self._save("ledger.json", data)
        return item

    def list_ledger(self, month_prefix: str | None = None) -> list[dict]:
        """장부 기록(넣은 순서). month_prefix 를 주면 그 글자로 시작하는 날짜만 (예: '2026-12')."""
        items = self._load("ledger.json")["items"]
        return [x for x in items if month_prefix is None or x["occurred_at"].startswith(month_prefix)]

    def ledger_summary(self, month_prefix: str | None = None) -> dict[str, int]:
        """종류별 합계와 순합계(매출 - 매입 - 환불), 건수. 전부 코드 계산이다."""
        items = self.list_ledger(month_prefix)
        sums = {t: sum(x["amount"] for x in items if x["entry_type"] == t) for t in ENTRY_TYPES}
        return {**sums, "순합계": sums["매출"] - sums["매입"] - sums["환불"], "건수": len(items)}

    # ------------------------------------------------------------ 인계 기록 (handoffs.jsonl)

    def _handoffs(self) -> list[dict]:
        path = self.dir / "handoffs.jsonl"
        with self._lock("handoffs.jsonl"):  # 덧붙이는 중인 줄을 읽지 않게
            if not path.exists():
                return []
            return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    @_locked("handoffs.jsonl")
    def add_handoff(self, record: dict[str, Any]) -> dict:
        """인계 기록 한 줄을 덧붙인다. 번호(H1 ...)와 시각은 코드가 붙이고, 나머지는 받은 그대로 적는다."""
        done = self._handoffs()
        seq = max((int(h["id"][1:]) for h in done), default=0) + 1
        line = {"id": f"H{seq}", "at": _now(), **{k: v for k, v in record.items() if k not in ("id", "at")}}
        self.dir.mkdir(parents=True, exist_ok=True)
        with (self.dir / "handoffs.jsonl").open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
        return line

    def recent_handoffs(self, n: int = 20) -> list[dict]:
        """최근 인계 기록 n 건 (오래된 것부터 순서대로)."""
        return self._handoffs()[-n:] if n > 0 else []
