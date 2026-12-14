"""사장님 데이터 읽기와 계획서 버전 저장 (LLM 없이 도는 순수 코드).

폴더 구조:
    data/owners/<가게>/owner.json       가게 이름, 대상·목표·선호 이름표 (저장소에 들어감)
    data/owners/<가게>/procedure.md     사장님이 말로 쓴 업무 절차 (저장소에 들어감)
    data/owners/<가게>/store.md         (있으면) 가게 자료 원문: 가격표·영업시간·계좌 등. 계획서 AI가 문장과 같이 읽는다
    state/<가게>/plans/v1.json, v2.json 계획서 1안, 2안 ... (실행하면 생기고, 저장소엔 안 들어감)

'절차 해시'는 procedure.md 내용의 지문이다. 계획서를 승인할 때 지문을 같이 저장해 두고,
나중에 지문이 달라졌으면 "사장님 문장이 바뀌었는데 계획서는 옛날 것"(stale)이라고 판단한다.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# <!-- ... --> 주석은 사람에게만 보이는 메모다. AI에게 보내지 않고 지문에도 넣지 않는다.
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)


def clean_procedure(raw: str) -> str:
    """주석을 지우고, 줄 끝 공백과 빈 줄 여러 개를 정리한다."""
    text = _COMMENT.sub("", raw)
    lines = [line.rstrip() for line in text.splitlines()]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def procedure_hash(text: str) -> str:
    """정리된 절차 문장의 지문(앞 12자리). 공백·주석만 바뀌면 지문은 그대로다."""
    return hashlib.sha256(clean_procedure(text).encode("utf-8")).hexdigest()[:12]


@dataclass
class Owner:
    """사장님(가게) 한 명."""

    id: str  # 폴더 이름: flower, academy
    name: str  # 화면에 보일 이름
    dir: Path
    profile: dict[str, str] = field(default_factory=dict)  # owner.json 의 대상·목표·선호 이름표 (사람용)

    @property
    def procedure_path(self) -> Path:
        return self.dir / "procedure.md"

    @property
    def store_path(self) -> Path:
        return self.dir / "store.md"

    def read_procedure(self) -> str:
        return clean_procedure(self.procedure_path.read_text(encoding="utf-8"))

    def snapshot(self) -> tuple[str, str, str]:
        """(정리된 사장님 문장, 정리된 가게 자료, 지문)을 파일을 한 번만 읽어서 만든다.
        가게 자료는 형식에 억지로 맞추지 않고 사장님이 준 글 그대로 둔다(없으면 빈 글).
        (2026-12-14 30명 시험: 형식에 맞춰 넣으면 '4만원부터', 옵션 추가금, '1호 / 2호' 같은 맥락이 빠졌다)
        AI가 읽은 글과 승인 때 저장할 지문이 어긋나지 않게 (codex 검토 12/14)."""
        proc = self.procedure_path.read_text(encoding="utf-8")
        store = self.store_path.read_text(encoding="utf-8") if self.store_path.exists() else None
        raw = proc if store is None else proc + "\n\n[가게 자료]\n" + store
        return clean_procedure(proc), clean_procedure(store) if store else "", procedure_hash(raw)

    def current_hash(self) -> str:
        """사장님 문장 + 가게 자료의 지문. 둘 중 하나만 바뀌어도 계획서가 낡은 것(stale)으로 보인다.
        가게 자료가 없는 가게(꽃집·학원)는 예전과 같은 지문이다."""
        return self.snapshot()[2]


def list_owners(data_dir: Path) -> list[str]:
    owners = data_dir / "owners"
    return sorted(p.name for p in owners.iterdir() if (p / "procedure.md").exists())


def load_owner(data_dir: Path, owner_id: str) -> Owner:
    d = data_dir / "owners" / owner_id
    if not (d / "procedure.md").exists():
        known = ", ".join(list_owners(data_dir)) or "(없음)"
        raise SystemExit(f"'{owner_id}' 사장님 데이터가 없어요. 있는 것: {known}")
    meta_path = d / "owner.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    profile = {k: v for k, v in meta.get("user", {}).items() if not k.startswith("_")}
    return Owner(id=owner_id, name=meta.get("name", owner_id), dir=d, profile=profile)


class PlanStore:
    """한 사장님의 계획서 버전들 (1안, 2안 ...). 승인본과 거절본 모두 남긴다."""

    def __init__(self, state_dir: Path, owner_id: str):
        self.dir = state_dir / owner_id / "plans"

    def _paths(self) -> list[Path]:
        if not self.dir.exists():
            return []
        return sorted(self.dir.glob("v*.json"), key=lambda p: int(p.stem[1:]))

    def versions(self) -> list[dict[str, Any]]:
        return [json.loads(p.read_text(encoding="utf-8")) for p in self._paths()]

    def save(
        self,
        plan: dict[str, Any],
        *,
        status: str,
        procedure_hash: str,
        case_answers: list[dict[str, str]] | None = None,
        reason: str | None = None,
        promoted_from: str | None = None,
    ) -> int:
        """새 번호로 저장하고 그 번호(몇 안인지)를 돌려준다. status는 approved / rejected.
        promoted_from: 판례를 규칙으로 올린 안이면 그 판례 번호(P1 등). promote.py 가 넣는다."""
        if status not in ("approved", "rejected"):
            raise ValueError(f"status가 이상해: {status}")
        self.dir.mkdir(parents=True, exist_ok=True)
        paths = self._paths()
        version = int(paths[-1].stem[1:]) + 1 if paths else 1
        record = {
            "version": version,
            "status": status,
            "procedure_hash": procedure_hash,
            "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "reason": reason,
            "case_answers": case_answers or [],
            "plan": plan,
        }
        if promoted_from:
            record["promoted_from"] = promoted_from
        (self.dir / f"v{version}.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return version

    def latest_approved(self) -> dict[str, Any] | None:
        approved = [v for v in self.versions() if v["status"] == "approved"]
        return approved[-1] if approved else None


def plan_status(owner: Owner, store: PlanStore) -> dict[str, Any]:
    """지금 쓸 수 있는 계획서가 있나, 절차 문장이 바뀌어 낡았나(stale)."""
    latest = store.latest_approved()
    now = owner.current_hash()
    if latest is None:
        return {"approved_version": None, "stale": None, "procedure_hash": now}
    return {
        "approved_version": latest["version"],
        "stale": latest["procedure_hash"] != now,
        "procedure_hash": now,
        "plan_procedure_hash": latest["procedure_hash"],
    }


def reset_owner(state_dir: Path, owner_id: str) -> bool:
    """실행 기록(state/<가게>)을 지운다. 예제 데이터(data/)는 건드리지 않는다."""
    target = (state_dir / owner_id).resolve()
    if state_dir.resolve() not in target.parents:
        raise ValueError("state 폴더 밖은 지우지 않는다")
    if target.exists():
        shutil.rmtree(target)
        return True
    return False
