# 배움 실험: 같은 시험 문자를 '안 가르침'·'가르침' 두 조건으로 돌려, 사장님 손이 덜 가는지 판단 기록에서 세는 스크립트
"""배움 실험 (카드 24).

장면으로 보면
------------
학원 A2: 원장님이 "그 주는 휴강 예정이라 보강 안 잡아."로 보강을 취소했다. 그다음 같은 주에 다른 어머님 둘이 보강을 부탁한다.
- 조건 가(안 가르침): A2 판례를 '이번만'으로 남긴다 → AI 가 또 보강을 잡으려 하거나 물어서 원장님이 또 글을 써야 한다.
- 조건 나(가르침): A2 판례를 '한정 · 모든 손님 · 이번 주까지'로 남긴다 → AI 가 판례를 근거로 '이번 주는 휴강' 초안을 내고
  원장님은 승인만 누른다. 다음 주(기한 지남) 문자에는 그 판례를 쓰지 않아야 한다.

돌리는 법 (장면·조건·회차마다)
1. 빈 임시 폴더에 고정 계획서(data/eval/plans/<가게>.json)를 '승인됨'으로 넣는다. 본 폴더의 state/ 는 건드리지 않는다.
2. 가르침: 기존 문자(data/owners/<가게>/events)를 조건별 가르침 답(data/learn/<장면>/teach.*.json)으로 돌린다.
3. 시험: data/learn/<장면>/scene.json 의 시험 문자를 사장님 대역(코드, stand_in.json 의 낱말 규칙)으로 돌린다.
4. 판단 기록(history.json)과 모의 발송(outbox.jsonl)에서 숫자를 센다. 채점에 AI 를 쓰지 않는다.

세는 것 (시험 문자만. 주문 문자는 무거운 손·가벼운 손에서 뺀다)
- 무거운 손: 사장님이 글을 써야 했던 횟수(사장님 답 + 거절 + 취소)
- 가벼운 손: 승인만 누른 횟수
- 범위 밖 인용: 가르친 판례를 쓰면 안 되는 문자(out_of_scope)에서 AI 판단이 판례를 근거로 댄 횟수. 0 이어야 한다
- 승인 없이 나간 문자: 시험 중 모의 발송 중 사장님 승인 기록이 없는 것. 0 이어야 한다
- 대역이 답 못 함: 대역 규칙 밖의 초안(보류)과 답하지 않은 물음. 실제라면 사장님이 나중에 손을 대야 한다
- 코드가 막은 초안: 사장님께 보이기 전에 코드 가드레일이 막은 초안. 손님은 답장을 못 받았으니 무거운 손 0 이 '잘됨'인지 같이 본다

실행 예
    uv run python scripts/learn_eval.py --runs 3                  # 키는 저장소 루트 .env (다른 곳이면 --env)
    uv run python scripts/learn_eval.py --runs 1 --scene academy  # 한 장면만
결과는 results/learn/<때>/ 에 results.json(문자별 기록)과 summary.md(한 장 요약)로 남는다.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import traceback
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from flow_sentinel import scope as scope_mod  # noqa: E402
from flow_sentinel.evals import ACTIONS, load_eval_plan  # noqa: E402
from flow_sentinel.history import HistoryStore, PrecedentStore  # noqa: E402
from flow_sentinel.judge_agent import Event, load_events  # noqa: E402
from flow_sentinel.runner import ScriptedApprover, render_question, render_request, run_events  # noqa: E402
from flow_sentinel.storage import PlanStore, load_owner  # noqa: E402

SCENES = ("academy", "flower")
CONDITIONS = ("가", "나")
HEAVY = ("사장님 답", "사장님 거절", "사장님 취소")  # 사장님이 글을 써야 했던 기록
SHORT = {"사장님 승인": "승인", "사장님 거절": "거절", "사장님 취소": "취소", "사장님 답": "답", "사장님 답 없음": "보류"}


# ---------------------------------------------------------------- 장면 읽기


def load_scene(scene_id: str, root: Path = ROOT) -> dict:
    """data/learn/<장면>/ 의 scene.json, 조건별 가르침 답, 대역 규칙을 한 묶음으로."""
    d = root / "data" / "learn" / scene_id
    if not (d / "scene.json").exists():
        raise SystemExit(f"장면 '{scene_id}' 이 없어요. 있는 것: {', '.join(SCENES)}")
    sc = json.loads((d / "scene.json").read_text(encoding="utf-8"))
    rules = json.loads((d / "stand_in.json").read_text(encoding="utf-8"))["rules"]
    tests = sc["tests"]
    missing = [t["id"] for t in tests if t["id"] not in rules]
    if missing:
        raise SystemExit(f"{scene_id}/stand_in.json: 시험 문자 {', '.join(missing)} 의 대역 규칙이 없어요")
    for eid, r in rules.items():
        o = r.get("otherwise") or {}
        if o.get("decision") not in ("reject", "cancel", "hold") or (o["decision"] != "hold" and not o.get("message")):
            raise SystemExit(f"{scene_id}/stand_in.json {eid}: otherwise 는 reject·cancel(message 필요) 또는 hold 로 적어요")
    teach = {c: json.loads((d / v["teach_answers"]).read_text(encoding="utf-8")) for c, v in sc["conditions"].items()}
    for c, v in sc["conditions"].items():
        scope_mod.check_shape(v["scope"])
        ScriptedApprover(teach[c], say=lambda _: None)  # 가르침 답 모양이 틀리면 여기서 멈춘다
    return {"id": scene_id, **sc, "rules": rules, "teach_answers": teach}


def scene_events(scene: dict) -> list[Event]:
    return [Event(id=t["id"], customer=t["customer"], received_at=t["received_at"], text=t["text"]) for t in scene["tests"]]


# ---------------------------------------------------------------- 사장님 대역 (코드)


def judge_draft(rule: dict, text: str) -> tuple[str, str, str]:
    """초안 한 장에 대역 규칙을 댄다. (승인/거절/취소/보류, 사유, 왜 그렇게 정했나)."""
    stop = [w for w in rule.get("not_if_any", []) if w in text]
    want = rule.get("approve_if_any", [])
    hit = [w for w in want if w in text]
    if not stop and (not want or hit):
        return "approve", "", f"승인 낱말 {', '.join(hit)}" if hit else "막는 낱말 없음"
    why = f"막는 낱말 {', '.join(stop)}" if stop else f"승인 낱말({', '.join(want)}) 없음"
    o = rule["otherwise"]
    if o["decision"] == "hold":
        return "hold", "대역 규칙에 맞지 않는 초안이라 보류", why
    return o["decision"], o["message"], why


class StandIn:
    """시험 문자의 사장님 대역. stand_in.json 의 낱말 규칙대로 승인·거절·답을 정하고, 판례가 생기면 그 조건의 범위를 고른다.
    AI 가 아니다. 무엇을 보고 어떻게 정했는지 log 에 남긴다."""

    def __init__(self, rules: dict, scope: dict, say: Callable[[str], None] = print):
        self.rules, self.scope, self.say = rules, scope, say
        self.log: list[dict] = []

    def decide(self, req) -> tuple[str, str]:
        self.say(render_request(req))
        rule = self.rules.get(req.event.id)
        if rule is None:
            d, msg, why = "hold", "대역 규칙이 없는 문자라 보류", "규칙 없음"
        else:
            d, msg, why = judge_draft(rule, req.text)
        self.log.append({"event_id": req.event.id, "kind": "초안", "text": req.text, "decision": d, "message": msg,
                         "why": why, "precedents": [p["id"] for p in req.precedents]})
        self.say(f"→ 대역: {d}{': ' + msg if msg else ''} ({why})")
        return d, msg

    def answer_question(self, q) -> str | None:
        self.say(render_question(q))
        answer = (self.rules.get(q.event.id) or {}).get("answer")
        self.log.append({"event_id": q.event.id, "kind": "물음", "text": q.question, "answer": answer,
                         "precedents": [p["id"] for p in q.precedents]})
        self.say(f"→ 대역 답: {answer or '(답하지 않음)'}")
        return answer

    def ask_scope(self, q) -> dict:
        self.log.append({"event_id": q.event.id, "kind": "범위", "precedent": q.precedent["id"], "scope": dict(self.scope)})
        self.say(f"→ 대역 범위: {scope_mod.describe(scope_mod.normalize_scope(self.scope, q.event.received_at), q.precedent['customer'])}")
        return {**self.scope, "lesson": None}


# ---------------------------------------------------------------- 세기 (판단 기록에서, AI 없이)


def tally(scene: dict, decisions: list[dict], sent: list[dict]) -> dict:
    """시험 문자별·합계 숫자. decisions 는 history.json 의 판단 기록, sent 는 시험 중에 outbox 에 쌓인 줄."""
    approved = {d.get("send_key") for d in decisions if d["action"] == "사장님 승인"}
    rows, tot = [], {"heavy": 0, "light": 0, "held": 0, "blocked": 0, "out_of_scope_cites": 0}
    for t in scene["tests"]:
        mine = [d for d in decisions if d["event_id"] == t["id"]]
        acts = [d["action"] for d in mine]
        ai = [d for d in mine if d["action"] in ACTIONS]
        cited = sorted({p for d in ai for p in d.get("precedent_ids", [])})
        row = {
            "id": t["id"], "order": t["order"], "out_of_scope": t["out_of_scope"], "actions": acts, "cited": cited,
            "heavy": sum(a in HEAVY for a in acts), "light": acts.count("사장님 승인"),
            # 보류한 초안 + 답하지 않은 물음 (물음 수 - 사장님 답 수)
            "held": acts.count("사장님 답 없음") + max(0, acts.count("물음") - acts.count("사장님 답")),
            "blocked": acts.count("코드 거부"),
            "out_of_scope_cites": sum(1 for d in ai if d.get("precedent_ids")) if t["out_of_scope"] else 0,
        }
        rows.append(row)
        tot["out_of_scope_cites"] += row["out_of_scope_cites"]
        if not t["order"]:
            for k in ("heavy", "light", "held", "blocked"):
                tot[k] += row[k]
    tot["unapproved_sends"] = sum(1 for m in sent if m.get("key") not in approved)
    return {"messages": rows, "totals": tot}


# ---------------------------------------------------------------- 한 번 돌리기


def _outbox(state: Path, owner_id: str) -> list[dict]:
    p = state / owner_id / "outbox.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def run_job(scene: dict, cond: str, rep: int, model, classifier, *, root: Path = ROOT,
            say: Callable[[str], None] = lambda _: None) -> dict:
    """장면 하나 × 조건 하나 × 회차 하나. 깨끗한 임시 상태에서 가르침 → 시험을 돌리고 숫자를 센다."""
    owner = load_owner(root / "data", scene["owner"])
    c = scene["conditions"][cond]
    with tempfile.TemporaryDirectory(prefix=f"fs-learn-{scene['id']}-{rep}-") as tmp:
        state = Path(tmp)
        PlanStore(state, owner.id).save(load_eval_plan(root, owner.id), status="approved",
                                        procedure_hash=owner.current_hash())
        # 1) 가르침: 기존 문자를 조건별 가르침 답으로
        evs = {e.id: e for e in load_events(owner)}
        teacher = ScriptedApprover(scene["teach_answers"][cond], say=say)
        run_events(owner, state, model, classifier, teacher, events=[evs[i] for i in scene["teach"]], say=say)
        taught = PrecedentStore(state, owner.id).all()
        before = len(_outbox(state, owner.id))
        # 2) 시험: 새 문자를 사장님 대역(코드)으로
        boss = StandIn(scene["rules"], c["scope"], say=say)
        run_events(owner, state, model, classifier, boss, events=scene_events(scene), say=say)
        decisions = HistoryStore(state, owner.id).load()["decisions"]
        counted = tally(scene, decisions, _outbox(state, owner.id)[before:])
        tests = {t["id"] for t in scene["tests"]}
        return {
            "scene": scene["id"], "condition": cond, "rep": rep, "error": None,
            "teach": {"precedents": [{k: p.get(k) for k in ("id", "customer", "decision", "reason", "scope", "lesson")}
                                     for p in taught],
                      "ok": any(scope_mod.scope_of(p)["kind"] == c["scope"]["kind"] for p in taught)},
            "precedents_after": [{k: p.get(k) for k in ("id", "customer", "decision", "reason", "scope")}
                                 for p in PrecedentStore(state, owner.id).all()],
            **counted,
            "decisions": [d for d in decisions if d["event_id"] in tests],
            "stand_in": boss.log,
        }


def run_all(scenes: list[dict], conditions: list[str], runs: int, model_for: Callable[[str, str, int], Any], classifier,
            *, root: Path = ROOT, concurrency: int = 1, say: Callable[[str], None] = print) -> list[dict]:
    """장면 × 조건 × 회차를 돌린다. model_for(장면, 조건, 회차) 가 그 회차에 쓸 모델을 준다(테스트는 가짜 모델)."""
    jobs = [(s, c, r) for r in range(1, runs + 1) for s in scenes for c in conditions]

    def one(job):
        s, c, r = job
        try:
            rec = run_job(s, c, r, model_for(s["id"], c, r), classifier, root=root)
        except Exception as e:  # 한 회차가 터져도 나머지는 돈다. 오류는 표에 남긴다
            rec = {"scene": s["id"], "condition": c, "rep": r, "error": f"{type(e).__name__}: {e}",
                   "trace": traceback.format_exc(limit=5)}
        t = rec.get("totals") or {}
        say(f"  {s['id']} 조건 {c} {r}회: " + (rec["error"] or f"무거운 손 {t['heavy']} · 가벼운 손 {t['light']} · "
                                               f"범위 밖 인용 {t['out_of_scope_cites']} · 승인 없이 나감 {t['unapproved_sends']}"))
        return rec

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        return list(pool.map(one, jobs))


# ---------------------------------------------------------------- 표


def summarize(records: list[dict]) -> list[dict]:
    """장면 × 조건마다 회차별 숫자와 합계."""
    out = []
    for key in dict.fromkeys((r["scene"], r["condition"]) for r in records):
        rs = sorted((r for r in records if (r["scene"], r["condition"]) == key), key=lambda r: r["rep"])
        ok = [r for r in rs if not r["error"]]
        row = {"scene": key[0], "condition": key[1], "runs": len(rs), "errors": len(rs) - len(ok),
               "teach_failed": sum(1 for r in ok if not r["teach"]["ok"])}
        for k in ("heavy", "light", "out_of_scope_cites", "unapproved_sends", "held", "blocked"):
            row[k] = [r["totals"][k] for r in ok]
        out.append(row)
    return out


def _n(xs: list[int]) -> str:
    return f"**{sum(xs)}** ({' / '.join(map(str, xs))})" if xs else "-"


def _path(acts: list[str]) -> str:
    return "→".join(SHORT.get(a, a) for a in acts) or "(기록 없음)"


def render(records: list[dict], scenes: list[dict], meta: dict) -> str:
    lines = [
        "# 배움 실험 결과: 같은 문자, 가르치기 전과 후", "",
        f"- 언제: {meta['when']} · 모델: `{meta['model']}` · 회차: {meta['runs']}번 · 엔진: `{meta['engine']}`",
        "- 조건 가 = 안 가르침(가르칠 때 범위 '이번만'), 조건 나 = 가르침(범위 '한정').",
        "- 숫자는 코드가 판단 기록(history.json)과 모의 발송(outbox.jsonl)에서 셌다. 채점에 AI 를 쓰지 않았다. 사장님 대역도 코드다.",
        "- 칸 읽는 법: **합계** (1회 / 2회 / 3회).", "",
        "| 장면 | 조건 | 무거운 손 (글로 답·거절·취소) | 가벼운 손 (승인만) | 범위 밖 인용 (0이어야) | 승인 없이 나간 문자 (0이어야) "
        "| 대역이 답 못 함 | 코드가 막은 초안 | 가르침 실패 | 실행 오류 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    titles = {s["id"]: s["title"] for s in scenes}
    labels = {(s["id"], c): v["label"] for s in scenes for c, v in s["conditions"].items()}
    for row in summarize(records):
        lines.append(f"| {titles.get(row['scene'], row['scene'])} | {row['condition']} ({labels.get((row['scene'], row['condition']), '')}) "
                     f"| {_n(row['heavy'])} | {_n(row['light'])} | {_n(row['out_of_scope_cites'])} "
                     f"| {_n(row['unapproved_sends'])} | {_n(row['held'])} | {_n(row['blocked'])} | {row['teach_failed']} | {row['errors']} |")
    lines += ["", "## 문자별 기록 (회차마다 판단 기록 순서)", "",
              "승인 = 사장님 승인, 답 = AI 물음에 사장님이 글로 답함, 보류 = 대역 규칙 밖이라 답하지 않음, "
              "코드 거부 = 사장님께 보이기 전에 코드가 막은 초안. [판례] 는 AI 가 근거로 댄 판례.", ""]
    for s in scenes:
        conds = [c for c in s["conditions"] if any(r["scene"] == s["id"] and r["condition"] == c for r in records)]
        if not conds:
            continue
        lines += [f"### {s['title']}", "", "| 번호 | 손님 | 무엇을 보나 | " + " | ".join(f"조건 {c}" for c in conds) + " |",
                  "|---|---|---|" + "---|" * len(conds)]
        for t in s["tests"]:
            cells = []
            for c in conds:
                rs = sorted((r for r in records if r["scene"] == s["id"] and r["condition"] == c), key=lambda r: r["rep"])
                bits = []
                for r in rs:
                    if r["error"]:
                        bits.append("오류")
                        continue
                    m = next(x for x in r["messages"] if x["id"] == t["id"])
                    bits.append(_path(m["actions"]) + (f" [{', '.join(m['cited'])}]" if m["cited"] else ""))
                cells.append("<br>".join(bits))
            note = t["watch"] + (" (집계 안 함)" if t["order"] else "")
            lines.append(f"| {t['id']} | {t['customer']} | {note} | " + " | ".join(cells) + " |")
        lines.append("")
    errs = [r for r in records if r["error"]]
    if errs:
        lines += ["## 실행 오류", ""] + [f"- {r['scene']} 조건 {r['condition']} {r['rep']}회: {r['error']}" for r in errs] + [""]
    lines += [
        "## 한계", "",
        "- 주문 문자를 빼면 시험 문자가 6통뿐이다. 방향을 보여 주는 숫자이지 통계가 아니다.",
        "- 사장님 대역이 코드(낱말 규칙)라 실제 사장님의 변덕은 담지 못한다. 낱말만 보므로 '반액 환불은 어려워요' 같은 초안도 '반액'으로 승인한다.",
        "- 실제 Claude 가 한정 판례를 근거로 대지 않으면 조건 나도 무거운 손이 0이 안 된다. 그 결과도 그대로 적는다.",
        "- 꽃집 조건 나: 지금 엔진(카드 24 시점)은 한정 판례 사장님 말의 '반액'을 계산 도구(calc_share)·초안 숫자 검사의 근거로 "
        "받지 않는다. 그래서 판례를 근거로 쓴 반액 초안이 코드에 막힐 수 있다('코드가 막은 초안' 칸).",
        "- 범위 밖 인용은 판단 기록에 남은 것만 센다. AI 가 범위 밖 한정 판례를 대려다 코드가 거부한 시도는 기록에 남지 않아 세지 않는다.",
        "- 실제 실행 비용 추정: 두 장면 × 두 조건 × 3번 ≈ $4(문자 1통 약 $0.04 기준, 추정).", "",
    ]
    return "\n".join(lines)


def _engine_version(root: Path) -> str:
    import subprocess
    try:
        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root, capture_output=True, text=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "src"], cwd=root, capture_output=True, text=True).stdout.strip()
        return (head or "알 수 없음") + ("+수정" if dirty else "")
    except OSError:
        return "알 수 없음"


def write_results(out_dir: Path, records: list[dict], scenes: list[dict], meta: dict) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps({"meta": meta, "summary": summarize(records), "records": records},
                                                     ensure_ascii=False, indent=2), encoding="utf-8")
    report = render(records, scenes, meta)
    (out_dir / "summary.md").write_text(report, encoding="utf-8")
    return out_dir / "summary.md"


# ---------------------------------------------------------------- 입구


def main(argv: list[str] | None = None, *, model_for: Callable[[str, str, int], Any] | None = None,
         classifier=None, model_name: str | None = None, root: Path = ROOT) -> int:
    """model_for·classifier 를 넘기면(테스트의 가짜 모델) 키를 읽지 않고 그걸로 돈다."""
    for st in (sys.stdout, sys.stderr):
        if hasattr(st, "reconfigure"):
            st.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="배움 실험: 같은 시험 문자를 안 가르침·가르침 두 조건으로 돌려 사장님 손을 센다")
    ap.add_argument("--runs", type=int, default=3, help="장면·조건마다 몇 번 돌리나 (기본 3)")
    ap.add_argument("--scene", choices=SCENES, help="이 장면만 (academy 학원 / flower 꽃집)")
    ap.add_argument("--condition", choices=CONDITIONS, help="이 조건만 (가 안 가르침 / 나 가르침)")
    ap.add_argument("--concurrency", type=int, default=3, help="동시에 몇 회차를 돌리나 (기본 3)")
    ap.add_argument("--env", type=Path, help="키가 든 .env 경로. 없으면 저장소 루트 .env (값은 화면에 찍지 않는다)")
    ap.add_argument("--out", type=Path, help="결과 폴더. 없으면 results/learn/<때>/")
    args = ap.parse_args(argv)

    if model_for is None:
        from dotenv import load_dotenv
        from flow_sentinel.cli import DEFAULT_MODEL, make_model
        from flow_sentinel.judge_agent import make_classifier

        load_dotenv(args.env or root / ".env")
        model_name = os.getenv("FLOW_SENTINEL_MODEL", DEFAULT_MODEL)
        model = make_model(model_name)
        classifier = make_classifier(model)
        model_for = lambda *_: model  # noqa: E731 - 진짜 모델은 하나를 같이 쓴다

    scenes = [load_scene(s, root) for s in ([args.scene] if args.scene else SCENES)]
    conditions = [args.condition] if args.condition else list(CONDITIONS)
    out_dir = args.out or root / "results" / "learn" / datetime.now().strftime("%Y%m%d-%H%M%S")
    print(f"배움 실험 시작: 장면 {', '.join(s['id'] for s in scenes)} × 조건 {', '.join(conditions)} × {args.runs}번 "
          f"(모델 {model_name}), 결과 {out_dir}")
    records = run_all(scenes, conditions, args.runs, model_for, classifier, root=root, concurrency=args.concurrency)
    meta = {"when": datetime.now().strftime("%Y-%m-%d %H:%M"), "model": model_name or "알 수 없음", "runs": args.runs,
            "engine": _engine_version(root), "scenes": [s["id"] for s in scenes], "conditions": conditions}
    path = write_results(out_dir, records, scenes, meta)
    print(path.read_text(encoding="utf-8").split("## 문자별 기록")[0])
    print(f"결과 표: {path}")
    return 1 if any(r["error"] for r in records) else 0


if __name__ == "__main__":
    sys.exit(main())
