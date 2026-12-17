"""사장님 데이터 읽기와 계획서 버전 저장 (LLM 없이 도는 순수 코드).

폴더 구조:
    data/owners/<가게>/owner.json       가게 이름, 대상·목표·선호 이름표 (저장소에 들어감)
    data/owners/<가게>/procedure.md     사장님이 말로 쓴 업무 절차 (저장소에 들어감)
    data/owners/<가게>/store.md         (있으면) 가게 자료 원문: 가격표·영업시간·계좌 등. 계획서 AI가 문장과 같이 읽는다
    state/<가게>/plans/v1.json, v2.json 계획서 1안, 2안 ... (실행하면 생기고, 저장소엔 안 들어감)
    state/<가게>/procedure.md           (있으면) 화면에서 고친 사장님 문장. 원문 대신 이쪽을 읽는다. reset 하면 지워져 원문으로 돌아간다
    state/new_shops/<가게>/             화면에서 새로 만든 가게 (owner.json, procedure.md, store.md, shop_info.json)
                                        reset 은 state/<가게> 만 지우므로 가게 자체는 남는다
    state/_shops/<shop_id>/             같은 가게 직원들이 함께 쓰는 일정표·장부·인계 기록 (shop_store.py)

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

from .shop_store import SHOPS, ShopStore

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


# AI 직원이 쓸 수 있는 '밖으로 나가는 행동' 이름. owner.json 의 capabilities 에는 이 셋만 적을 수 있다.
CAPABILITIES = ("send_message", "record_schedule", "record_ledger")


@dataclass
class Owner:
    """AI 직원 한 명 (폴더 하나). 예전엔 '사장님(가게) 한 명'이었고, 지금은 같은 가게(shop_id)의
    직원 여럿이 가게 공유 기록(state/_shops/<shop_id>/)을 함께 쓴다. 가게 칸이 없으면 혼자인 가게다."""

    id: str  # 폴더 이름: flower, academy
    name: str  # 화면에 보일 이름
    dir: Path
    profile: dict[str, str] = field(default_factory=dict)  # owner.json 의 대상·목표·선호 이름표 (사람용)
    edit_dir: Path | None = None  # state/<가게>. 화면에서 고친 문장(procedure.md)이 있으면 원문 대신 그걸 읽는다
    shop_id: str = ""  # 소속 가게. 비면 자기 폴더 이름(id)
    shop_name: str = ""  # 가게 이름. 비면 name
    role: str = ""  # 직원 역할 이름 (예: 주문·예약 직원). 비면 name
    capabilities: tuple[str, ...] = ("send_message",)  # 쓸 수 있는 행동 (CAPABILITIES 중에서)

    def __post_init__(self) -> None:
        self.shop_id = self.shop_id or self.id
        self.shop_name = self.shop_name or self.name
        self.role = self.role or self.name

    @property
    def edited_procedure_path(self) -> Path | None:
        return self.edit_dir / "procedure.md" if self.edit_dir else None

    @property
    def procedure_path(self) -> Path:
        edited = self.edited_procedure_path
        if edited is not None and edited.exists():
            return edited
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


def load_owner(data_dir: Path, owner_id: str, state_dir: Path | None = None) -> Owner:
    """가게 하나를 읽는다. state_dir 를 주면 화면에서 만든 가게(state/new_shops)도 찾고,
    화면에서 고친 사장님 문장(state/<가게>/procedure.md)이 있으면 그걸 읽는다."""
    d = data_dir / "owners" / owner_id
    if not (d / "procedure.md").exists() and state_dir is not None and owner_id in list_new_shops(state_dir):
        d = state_dir / NEW_SHOPS / owner_id
    if not (d / "procedure.md").exists():
        known = ", ".join(list_owners(data_dir) + (list_new_shops(state_dir) if state_dir else [])) or "(없음)"
        raise SystemExit(f"'{owner_id}' 사장님 데이터가 없어요. 있는 것: {known}")
    meta_path = d / "owner.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    profile = {k: v for k, v in meta.get("user", {}).items() if not k.startswith("_")}
    name = meta.get("name", owner_id)
    return Owner(id=owner_id, name=name, dir=d, profile=profile,
                 edit_dir=state_dir / owner_id if state_dir is not None else None,
                 shop_id=meta.get("shop_id") or owner_id,
                 shop_name=meta.get("shop_name") or meta.get("business") or name,
                 role=meta.get("role") or name,
                 capabilities=_read_capabilities(meta, meta_path))


def _read_capabilities(meta: dict[str, Any], meta_path: Path) -> tuple[str, ...]:
    """owner.json 의 capabilities 를 읽는다. 없거나 빈 목록이면 문자 보내기만 하는 직원이다.
    모르는 이름이 있으면 그 자리에서 멈춘다 (오타 난 능력이 조용히 무시되지 않게)."""
    caps = meta.get("capabilities") or ["send_message"]
    if not isinstance(caps, list) or any(c not in CAPABILITIES for c in caps):
        raise SystemExit(f"{meta_path} 의 capabilities 가 이상해요: {caps!r}. "
                         f"쓸 수 있는 값은 {', '.join(CAPABILITIES)} 뿐이에요.")
    return tuple(caps)


# ---------------------------------------------------------------- 화면에서 만든 가게, 고친 문장

NEW_SHOPS = "new_shops"  # state/ 아래 새 가게 폴더. 가게 번호(new1, new2 ...)는 코드가 만든다
SHOP_INFO = "shop_info"  # 새 가게의 '가게 자료' 칸 글을 담는 조회 자료 이름 (AI가 lookup("shop_info") 로 읽는다)


def _write(path: Path, text: str) -> None:
    """화면에서 받은 글을 줄바꿈 \\n 으로 맞춰 쓴다 (윈도우에서 \\r\\n 이 겹쳐 쓰이지 않게)."""
    path.write_text(text.replace("\r\n", "\n"), encoding="utf-8", newline="\n")


def list_new_shops(state_dir: Path) -> list[str]:
    root = state_dir / NEW_SHOPS
    if not root.is_dir():
        return []
    ids = [p.name for p in root.iterdir() if re.fullmatch(r"new\d+", p.name) and (p / "procedure.md").exists()]
    return sorted(ids, key=lambda x: int(x[3:]))


def create_shop(data_dir: Path, state_dir: Path, name: str, procedure: str, store: str = "") -> str:
    """화면의 '새 가게' 칸 세 개로 가게를 만들고 가게 번호를 돌려준다. 사용자가 넣은 글자는 폴더 이름에 쓰지 않는다.
    가게 자료는 표로 바꾸지 않고 글 그대로 두 곳에 둔다.
    - store.md: 계획서 AI가 사장님 문장과 같이 읽는다 (Owner.snapshot)
    - shop_info.json: 문자 처리 AI가 lookup 으로 읽는다 (가게 자료에 적힌 금액은 초안에 써도 된다)"""
    taken = set(list_owners(data_dir))
    n = 1
    while f"new{n}" in taken or (state_dir / NEW_SHOPS / f"new{n}").exists():
        n += 1
    oid = f"new{n}"
    d = state_dir / NEW_SHOPS / oid
    d.mkdir(parents=True)
    (d / "owner.json").write_text(json.dumps({"name": name}, ensure_ascii=False, indent=2), encoding="utf-8")
    if store.strip():
        _write(d / "store.md", store)
        (d / f"{SHOP_INFO}.json").write_text(json.dumps({"가게 자료": store}, ensure_ascii=False, indent=2),
                                             encoding="utf-8")
    _write(d / "procedure.md", procedure)  # 마지막에 쓴다: 이 파일이 있어야 가게로 보인다
    return oid


def save_edited_procedure(owner: Owner, text: str) -> None:
    """화면에서 고친 사장님 문장을 state/<가게>/procedure.md 에 저장한다.
    원문(data/owners/<가게>/procedure.md, 새 가게면 처음 적은 글)은 그대로 두고, reset 하면 원문으로 돌아간다.
    지문이 바뀌므로 승인된 계획서는 낡은 것(stale)이 되고, 다시 승인받기 전엔 처리·발송이 막힌다."""
    path = owner.edited_procedure_path
    if path is None:
        raise ValueError("state 폴더를 모르는 가게라 고친 문장을 저장할 곳이 없다")
    path.parent.mkdir(parents=True, exist_ok=True)
    _write(path, text)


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
        restored_from: int | None = None,
    ) -> int:
        """새 번호로 저장하고 그 번호(몇 안인지)를 돌려준다. status는 approved / rejected.
        promoted_from: 판례를 규칙으로 올린 안이면 그 판례 번호(P1 등). promote.py 가 넣는다.
        restored_from: 이전 안을 다시 적용한 경우 원래 버전 번호. web.py 가 넣는다."""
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
        if restored_from is not None:
            record["restored_from"] = restored_from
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
    # 새 가게들 자체(new_shops)와 모든 가게 공유 기록(_shops)은 이 길로 지우지 않는다
    if state_dir.resolve() not in target.parents or owner_id in (NEW_SHOPS, SHOPS):
        raise ValueError("state 폴더 밖은 지우지 않는다")
    if target.exists():
        shutil.rmtree(target)
        return True
    return False


def owners_in_shop(data_dir: Path, shop_id: str) -> list[str]:
    """data/owners 아래에서 그 가게(shop_id)에 속한 직원 폴더 이름들."""
    return [oid for oid in list_owners(data_dir) if load_owner(data_dir, oid).shop_id == shop_id]


def reset_shop_store(state_dir: Path, shop_id: str) -> bool:
    """가게 공유 기록(state/_shops/<가게>)을 지운다. 지운 게 있으면 True."""
    target = ShopStore(state_dir, shop_id).dir.resolve()  # 가게 번호 모양이 이상하면 여기서 멈춘다
    if (state_dir / SHOPS).resolve() not in target.parents:
        raise ValueError("state 폴더 밖은 지우지 않는다")
    if target.exists():
        shutil.rmtree(target)
        return True
    return False
