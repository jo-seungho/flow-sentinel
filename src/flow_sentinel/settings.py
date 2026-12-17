# 직원마다 사장님이 바꾸는 설정 두 칸(말투 메모, 감사·후기 답장)을 state/<직원>/settings.json 에 읽고 쓴다
"""직원 설정 (카드 23).

꽃집 장면으로 보면
------------------
사장님이 화면이나 `flow-sentinel settings --owner flower --tone "존댓말, 이모티콘은 ^^ 하나만" --thanks-reply on` 으로
두 칸을 바꾼다. 다음 문자부터 판단 AI 의 프롬프트 뒤에 그 칸의 블록이 붙는다(judge_agent.system_prompt_for).

| 칸 | 뜻 | 기본 |
|---|---|---|
| tone_note | 말투 메모. 손님 문자의 말투·호칭·길이·이모티콘에만 쓴다(300자 이내) | 빈 글 |
| thanks_reply | 감사·후기 문자에 짧은 답장 초안을 쓰고 승인받을지 | false |

둘 다 기본값이면 프롬프트에 아무것도 덧붙지 않아 지금까지와 글자 하나 다르지 않다.
바꾼 기록(언제, 무엇에서 무엇으로)은 같은 파일의 log 목록에 남는다. `reset` 이 state/<직원> 을 지우면 같이 지워진다.
계획서의 낡음(stale)과는 상관없다. 설정을 바꿔도 계획서를 다시 승인받지 않는다.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TONE_MAX = 300  # 말투 메모 최대 글자 수
DEFAULTS: dict[str, Any] = {"tone_note": "", "thanks_reply": False}


class SettingsError(ValueError):
    """설정 값이 모양에 안 맞는다 (화면·명령에 그대로 보여줄 한 줄)."""


def settings_path(state_dir: Path, owner_id: str) -> Path:
    return state_dir / owner_id / "settings.json"


def _read(state_dir: Path, owner_id: str) -> dict[str, Any]:
    p = settings_path(state_dir, owner_id)
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def load_settings(state_dir: Path | None, owner_id: str) -> dict[str, Any]:
    """지금 값 두 칸. 파일이 없거나 칸이 없으면 기본값이다."""
    raw = _read(state_dir, owner_id) if state_dir is not None else {}
    tone = raw.get("tone_note")
    thanks = raw.get("thanks_reply")
    return {"tone_note": tone if isinstance(tone, str) else "", "thanks_reply": thanks is True}


def load_log(state_dir: Path, owner_id: str) -> list[dict]:
    return list(_read(state_dir, owner_id).get("log", []))


def check_values(tone_note: Any = None, thanks_reply: Any = None) -> dict[str, Any]:
    """바꿀 값만 골라 모양을 확인한다. None 인 칸은 그대로 둔다는 뜻이다."""
    out: dict[str, Any] = {}
    if tone_note is not None:
        if not isinstance(tone_note, str):
            raise SettingsError("말투 메모는 글자로 적어 주세요.")
        tone = tone_note.replace("\r\n", "\n").strip()
        if len(tone) > TONE_MAX:
            raise SettingsError(f"말투 메모는 {TONE_MAX}자까지 넣을 수 있어요. (지금 {len(tone):,}자)")
        out["tone_note"] = tone
    if thanks_reply is not None:
        if not isinstance(thanks_reply, bool):
            raise SettingsError("감사·후기 답장은 켜기(true) 또는 끄기(false)로 골라 주세요.")
        out["thanks_reply"] = thanks_reply
    return out


def save_settings(state_dir: Path, owner_id: str, *, tone_note: Any = None, thanks_reply: Any = None) -> dict[str, Any]:
    """바꿀 칸만 바꾸고, 바뀐 칸마다 기록 한 줄(언제, 무엇에서 무엇으로)을 log 에 남긴다. 바뀐 뒤 값을 돌려준다."""
    changes = check_values(tone_note, thanks_reply)
    raw = _read(state_dir, owner_id)
    now = load_settings(state_dir, owner_id)
    log = list(raw.get("log", []))
    at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for k, v in changes.items():
        if now[k] != v:
            log.append({"at": at, "field": k, "before": now[k], "after": v})
            now[k] = v
    p = settings_path(state_dir, owner_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({**now, "log": log}, ensure_ascii=False, indent=2), encoding="utf-8")
    return now
