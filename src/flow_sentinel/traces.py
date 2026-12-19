"""제출용 trace 내보내기: `run` 이 LangSmith 에 남긴 기록을 공개 링크로 만들고 traces/ 에 JSON 으로 저장한다.

꽃집 장면으로 보면
------------------
`run --owner flower` 를 돌리면 LangSmith 에 `run:flower:F4` 같은 이름으로 기록이 남는다. 사장님 승인을 기다리느라
멈췄다 이어진 기록은 두 덩어리(멈추기 전·후)로 나뉘지만 같은 thread 다.
`traces --owner flower --events F4` 는
1. 그 이름의 가장 최근 thread 기록을 찾아,
2. 덩어리마다 공개 링크(로그인 없이 볼 수 있는 주소)를 만들고,
3. AI가 부른 도구 순서와 결과를 traces/flower-F4.json 에 저장하고,
4. traces/README.md 표(이벤트 · 판단 · 링크)를 고친다.
판단(정상·침묵·물음·거절·취소)은 AI 말이 아니라 state/<가게>/history.json 기록에서 읽는다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .history import HistoryStore

MAX_CHARS = 1500  # JSON 에 남길 도구 입력·출력 길이 (너무 길면 자른다)
KIND_ORDER = ["정상", "처리", "침묵", "물음", "승인 요청", "거절", "취소"]


def _short(v: Any) -> Any:
    text = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS] + " …(잘림)"


def event_kind(history: dict, event_id: str) -> tuple[str, str]:
    """history.json 에서 이 이벤트가 결국 어떻게 됐나: (종류, 이유). 사장님 거절·취소가 AI 판단보다 앞선다."""
    decs = [d for d in history.get("decisions", []) if d.get("event_id") == event_id]
    for word in ("취소", "거절"):
        d = next((d for d in decs if d["action"] == f"사장님 {word}"), None)
        if d:
            return word, d.get("reason", "")
    d = next((d for d in reversed(decs) if d["action"] in ("처리", "침묵", "물음", "승인 요청")), None)
    if d is None:
        return "기록 없음", ""
    # 처리·승인 요청 뒤 사장님이 승인해 실제로 보냈으면 '정상'(계획서대로 끝까지 간 흐름)
    if d["action"] in ("처리", "승인 요청") and d.get("case_id"):
        prefix = f"{d['customer']}|{d['case_id']}|"
        if any(k.startswith(prefix) for k in history.get("sent", [])):
            return "정상", d.get("reason", "")
    return d["action"], d.get("reason", "")


def _thread_runs(client, project: str, name: str) -> list:
    runs = list(client.list_runs(project_name=project, filter=f'eq(name, "{name}")', is_root=True, limit=50))
    if not runs:
        return []
    runs.sort(key=lambda r: r.start_time, reverse=True)

    def tid(r):
        return ((r.extra or {}).get("metadata") or {}).get("thread_id")

    newest = tid(runs[0])
    same = [r for r in runs if newest and tid(r) == newest] or runs[:1]
    return sorted(same, key=lambda r: r.start_time)


def _steps(client, project: str, run) -> list[dict]:
    tools = list(client.list_runs(project_name=project, trace_id=run.trace_id, run_type="tool"))
    tools.sort(key=lambda r: r.start_time)
    return [{"tool": t.name, "input": _short(t.inputs), "output": _short(t.outputs), "error": t.error} for t in tools]


def export_traces(root: Path, project: str, owner_id: str, events: list[str], *, share: bool = True,
                  client=None, say=print) -> list[dict]:
    if client is None:
        from langsmith import Client

        client = Client()
    history = HistoryStore(root / "state", owner_id).load()
    out_dir = root / "traces"
    out_dir.mkdir(exist_ok=True)
    index_path = out_dir / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {}
    events_dir = root / "data" / "owners" / owner_id / "events"
    texts = {}
    for p in sorted(events_dir.glob("*.json")):
        e = json.loads(p.read_text(encoding="utf-8"))
        texts[e["id"]] = e["text"]

    done = []
    for ev in events:
        name = f"run:{owner_id}:{ev}"
        runs = _thread_runs(client, project, name)
        if not runs:
            say(f"{name}: LangSmith 프로젝트 '{project}' 에서 못 찾았어요. 먼저 run 을 trace 켜고 돌려 주세요.")
            continue
        kind, reason = event_kind(history, ev)
        links = [client.share_run(r.id) if share else client.get_run_url(run=r, project_name=project) for r in runs]
        record = {
            "owner": owner_id, "event": ev, "run_name": name, "kind": kind, "reason": reason,
            "customer_message": texts.get(ev, ""),
            "thread_id": ((runs[0].extra or {}).get("metadata") or {}).get("thread_id"),
            "public": share, "links": links,
            "parts": [{"run_id": str(r.id), "start": r.start_time.isoformat(), "steps": _steps(client, project, r)} for r in runs],
        }
        (out_dir / f"{owner_id}-{ev}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        index[f"{owner_id}-{ev}"] = {k: record[k] for k in ("owner", "event", "kind", "reason", "customer_message", "links", "public")}
        say(f"{name}: {kind} · 링크 {len(links)}개 → traces/{owner_id}-{ev}.json")
        done.append(record)

    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "README.md").write_text(render_index(index), encoding="utf-8")
    return done


def render_index(index: dict) -> str:
    rows = sorted(index.values(), key=lambda r: (KIND_ORDER.index(r["kind"]) if r["kind"] in KIND_ORDER else 99, r["owner"], r["event"]))
    kinds = {r["kind"] for r in rows}
    need = ["정상", "침묵", "물음", "거절", "취소"]
    label = {"침묵": "답 안 함"}  # 기록의 kind 값은 그대로 두고, 목록에 보여 줄 때만 독자 말로 바꾼다
    lines = [
        "# 제출용 LangSmith trace",
        "",
        "`uv run flow-sentinel traces` 가 만든 목록이다. 링크는 로그인 없이 볼 수 있는 공개 링크이고,",
        "사장님 승인을 기다리느라 멈췄다 이어진 기록은 링크가 두 개(멈추기 전·후)다. 각 JSON 에는 AI가 부른 도구 순서와 결과가 있다.",
        "판단 종류는 AI 말이 아니라 실행 기록(`state/<가게>/history.json`)에서 읽었다.",
        "",
        "필수 다섯 가지: " + " · ".join(f"{label.get(k, k)} {'✓' if k in kinds else '✗'}" for k in need),
        "",
        "| 판단 | 가게 · 이벤트 | 손님 문자 | 이유 | 링크 |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        links = " ".join(f"[{i}]({u})" for i, u in enumerate(r["links"], 1))
        msg = r["customer_message"].replace("|", "/")
        reason = (r["reason"] or "").replace("|", "/").replace("\n", " ")
        lines.append(f"| {label.get(r['kind'], r['kind'])} | {r['owner']} {r['event']} ([JSON]({r['owner']}-{r['event']}.json)) | {msg} | {reason} | {links} |")
    return "\n".join(lines) + "\n"
