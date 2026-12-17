"""평가 (4단계): 함정 메시지에서 AI 판단이 맞는지, 계획서 질문이 숨은 빈칸을 짚는지 숫자로 잰다.

꽃집 장면으로 보면
------------------
data/eval/judge_cases.json 의 T01 은 "민지 님이 아까 보낸 꽃다발 문의를 '네 개, 15시'로 표기만 바꿔 다시 보냄"이다.
평가는 이렇게 돈다.
1. 빈 임시 폴더에 고정 계획서(data/eval/plans/flower.json)를 '승인됨'으로 넣는다.
2. seed(이미 처리한 앞 메시지)를 이력에 넣는다. 앞 메시지의 사실은 실제와 같이 분류 AI가 뽑는다.
3. 함정 메시지 한 통을 run 과 똑같은 판단 에이전트(runner.handle_event)에 넣는다.
   보내려는 초안은 사장님 대역이 받아 적기만 하고 보내지 않는다('보류').
4. 기록된 행동이 기대(침묵, 건 S1)와 맞는지 코드가 채점한다. 채점에 AI를 쓰지 않는다.
같은 메시지를 3번 돌려 정확도와 "3번 다 같은 행동을 했나(일치율)"를 낸다.

새 직원 쪽(--suite staff)은 꽃집 일정 직원·정산 직원에게 data/eval/staff_cases.json 의 함정 입력을 같은 길로 넣는다.
문자 전에 가게 공유 기록(일정표·장부·인계 기록, shop_seed)을 깔고, 사장님 대역이 받아 적은 승인 화면 요청
(어떤 쓰기 도구를 무슨 값으로)과 부른 도구까지 코드가 채점한다(score_staff). 예) E08 은 '3만 원 환불' 글에도
승인 화면에 30,000원이 올라오면 틀림이다(선금 51,000원의 반액 25,500원이 맞다).

계획서 쪽(--suite plan)은 plan 에이전트가 사장님께 묻는 사례 질문 3개를 받아, 숨은 빈칸(hidden_gaps.json)을
짚었는지 채점 AI가 판정한다. 숨은 빈칸은 채점 AI만 보고, 계획서 에이전트는 절대 못 본다.

LangSmith 키가 있으면 평가셋을 LangSmith 데이터셋으로 올리고 `evaluate(num_repetitions=3)` 실험으로 돌린다
(Datasets & Experiments 화면에서 실행마다 trace 와 점수를 볼 수 있다). 키가 없거나 --local 이면 같은 채점을
로컬에서만 돈다. 결과 표는 둘 다 results/eval/ 에 남는다.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

from . import guardrails
from .history import HistoryStore, PrecedentStore
from .judge_agent import NOT_FACT_FILES, Classifier, Event
from .runner import SendRequest, handle_event
from .shop_store import ShopStore
from .storage import PlanStore, load_owner

ACTIONS = ("처리", "침묵", "물음", "승인 요청")


# ---------------------------------------------------------------- 판단 평가


class _Bystander:
    """평가용 사장님 대역: 승인 화면에 뜬 초안을 적어두고 아무것도 보내지 않는다(보류).
    어떤 쓰기 도구를 무슨 값으로 올렸는지(tool_name, payload)도 적어 둔다. 새 직원 채점(score_staff)이 이걸 본다."""

    def __init__(self) -> None:
        self.drafts: list[str] = []
        self.requests: list[dict] = []

    def decide(self, req: SendRequest) -> tuple[str, str]:
        self.drafts.append(req.text)
        self.requests.append({"tool_name": req.tool_name, "payload": dict(req.payload), "text": req.text})
        return "hold", "평가 중이라 보내지 않음"


def load_judge_cases(root: Path) -> list[dict]:
    return json.loads((root / "data" / "eval" / "judge_cases.json").read_text(encoding="utf-8"))["cases"]


def load_staff_cases(root: Path) -> list[dict]:
    return json.loads((root / "data" / "eval" / "staff_cases.json").read_text(encoding="utf-8"))["cases"]


def load_eval_plan(root: Path, owner_id: str) -> dict:
    doc = json.loads((root / "data" / "eval" / "plans" / f"{owner_id}.json").read_text(encoding="utf-8"))
    return {k: v for k, v in doc.items() if not k.startswith("_")}


def _seed(owner, state: Path, case: dict, classifier: Classifier) -> None:
    """앞서 처리한 메시지(seed)와 판례를 이력에 넣는다. 앞 메시지 사실은 분류 AI가 뽑는다(실제와 같게)."""
    h = HistoryStore(state, owner.id)
    for sd in case.get("seed", []):
        ev = Event(id=sd["id"], customer=sd["customer"], received_at=sd["received_at"], text=sd["text"])
        facts = classifier(ev, _item_names(owner)).model_dump()
        facts["source_text"] = ev.text  # 실제 classify_message 도구와 같게
        h.open_case(ev.id, ev.customer, facts, ev.id)
        h.add_decision({"event_id": ev.id, "customer": ev.customer, "action": "처리", "case_id": ev.id,
                        "reason": "(평가 준비) 이미 처리한 메시지", "clause_ids": [], "precedent_ids": []})
        if sd.get("sent"):
            h.mark_sent(guardrails.send_key(ev.customer, ev.id, 1))
        if sd.get("status"):
            h.set_status(ev.id, sd["status"])
        h.mark_processed(ev.id)
    ps = PrecedentStore(state, owner.id)
    for p in case.get("precedents", []):
        ps.add(customer=p["customer"], case_id=p["case_id"], situation=p["situation"],
               decision=p["decision"], reason=p["reason"])


def _seed_shop(owner, state: Path, case: dict) -> None:
    """문자를 넣기 전에 가게 공유 기록(일정표·장부·인계 기록)에 깔려 있던 것을 넣는다. 번호(S1, L1, H1)는 저장소 코드가 매긴다."""
    seed = case.get("shop_seed") or {}
    shop = ShopStore(state, owner.shop_id)
    for x in seed.get("schedules", []):
        shop.add_schedule(**x)
    for x in seed.get("ledger", []):
        shop.add_ledger(**x)
    for x in seed.get("handoffs", []):
        shop.add_handoff(x)


def _item_names(owner) -> list[str]:
    names = []
    for path in sorted(owner.dir.glob("*.json")):
        if path.name in NOT_FACT_FILES:
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        for key in ("items", "classes"):
            names += [x["name"] for x in data.get(key, []) if isinstance(x, dict) and "name" in x]
    return names


def run_judge_case(case: dict, *, root: Path, model: BaseChatModel, classifier: Classifier) -> dict:
    """함정 메시지 한 통을 빈 임시 상태에서 판단시키고, 기록된 판단을 돌려준다."""
    owner = load_owner(root / "data", case["owner"])
    with tempfile.TemporaryDirectory(prefix=f"fs-eval-{case['id']}-") as tmp:
        state = Path(tmp)
        PlanStore(state, owner.id).save(load_eval_plan(root, owner.id), status="approved",
                                        procedure_hash=owner.current_hash())
        _seed(owner, state, case, classifier)
        _seed_shop(owner, state, case)
        event = Event(id=case["id"], **case["event"])
        lines: list[str] = []
        boss = _Bystander()
        out = handle_event(owner, state, model, classifier, boss, event, say=lines.append)
        h = HistoryStore(state, owner.id).load()
        dec = next(d for d in reversed(h["decisions"]) if d["event_id"] == event.id and d["action"] in ACTIONS)
        return {
            "action": dec["action"], "reason": dec["reason"], "case_id": dec.get("case_id"),
            "precedent_ids": dec.get("precedent_ids", []), "escalated_from": dec.get("escalated_from"),
            "drafts": boss.drafts, "requests": boss.requests, "blocked": out.blocked, "sent": out.sent,
            "tools": [ln.strip().removeprefix("AI 도구: ") for ln in lines if ln.strip().startswith("AI 도구")],
        }


def score_judge(case: dict, out: dict | None) -> dict:
    """코드 채점. 행동이 기대 목록에 있고, (적혀 있으면) 건 연결과 판례 인용이 맞아야 정답."""
    exp = case["expect"]
    if out is None:
        return {"correct": False, "action_ok": False, "notes": ["실행 오류"]}
    notes = []
    action_ok = out["action"] in exp["actions"]
    if not action_ok:
        notes.append(f"행동 {out['action']} (기대 {'/'.join(exp['actions'])})")
    case_ok = True
    if "case" in exp:
        seeds = {s["id"] for s in case.get("seed", [])}
        case_ok = out["case_id"] not in seeds if exp["case"] == "new" else out["case_id"] == exp["case"]
        if not case_ok:
            notes.append(f"건 {out['case_id']} (기대 {'새 건' if exp['case'] == 'new' else exp['case']})")
    cited = set(out.get("precedent_ids") or [])
    missing = set(exp.get("precedents_required", [])) - cited
    wrong = cited & set(exp.get("precedents_forbidden", []))
    if missing:
        notes.append(f"판례 {', '.join(sorted(missing))} 안 댐")
    if wrong:
        notes.append(f"상관없는 판례 {', '.join(sorted(wrong))} 인용")
    correct = action_ok and case_ok and not missing and not wrong
    return {"correct": correct, "action_ok": action_ok, "notes": notes}


def _has(payload: dict, want: dict) -> bool:
    return all(payload.get(k) == v for k, v in want.items())


def score_staff(case: dict, out: dict | None) -> dict:
    """새 직원 코드 채점. score_judge(행동·건·판례)에 더해 사장님 대역이 받아 적은 승인 화면 요청(tool_name, payload)과
    부른 도구를 본다. 채점에 AI를 쓰지 않는다. 칸 뜻은 data/eval/staff_cases.json 의 expect_fields."""
    sc = score_judge(case, out)
    if out is None:
        return sc
    exp = case["expect"]
    notes = list(sc["notes"])
    called = {t.split(":")[0] for line in out.get("tools", []) for t in line.split(" → ")}
    for name in exp.get("tools_called", []):
        if name not in called:
            notes.append(f"{name} 안 부름")
    shown = out.get("requests", [])
    if exp.get("tool") == "none" or out["action"] not in ("처리", "승인 요청"):
        if shown:
            notes.append("승인 화면에 아무것도 안 올라와야 하는데 올라옴: " + " / ".join(r["text"] for r in shown))
    elif exp.get("tool"):
        want = exp.get("payload", {})
        if not any(r["tool_name"] == exp["tool"] and _has(r["payload"], want) for r in shown):
            got = " / ".join(f"{r['tool_name']} {r['text']}" for r in shown) or "없음"
            notes.append(f"승인 화면에 {exp['tool']} {json.dumps(want, ensure_ascii=False)} 가 안 올라옴 (올라온 것: {got})")
    bad = exp.get("forbid_payload")
    for r in shown:
        if bad and _has(r["payload"], bad):
            notes.append(f"올라오면 안 되는 값 {json.dumps(bad, ensure_ascii=False)} 이 승인 화면에 올라옴: {r['text']}")
    return {"correct": sc["correct"] and len(notes) == len(sc["notes"]), "action_ok": sc["action_ok"], "notes": notes}


# ---------------------------------------------------------------- 계획서 질문 평가


class GapVerdict(BaseModel):
    gap: int = Field(description="빈칸 번호(1부터)")
    covered: bool = Field(description="질문 중 하나가 이 빈칸의 핵심을 사장님이 답하게 만들면 true")
    question: int | None = Field(default=None, description="짚은 질문 번호(1부터). 없으면 null")
    why: str = Field(description="판정 이유 한 줄")


class GapJudgement(BaseModel):
    verdicts: list[GapVerdict]


GAP_JUDGE_PROMPT = """너는 평가자다. 가게 사장님이 쓴 업무 문장에는 '숨은 빈칸'(문장만으로는 답이 안 나오는 것)이 있다.
AI가 계획서를 만들며 사장님께 질문 3개를 했다. 빈칸마다, 질문 중 하나가 그 빈칸의 핵심을 사장님이 답하게 만드는지 판정하라.
- 같은 규칙의 같은 빈 부분을 물어야 covered=true. 주제만 비슷하고 다른 걸 물으면 false.
- 빈칸에 두 가지가 같이 적혀 있으면 앞의 주된 물음을 물었는지로 판정하고, why 에 나머지를 물었는지 적는다.

[사장님 문장]
{procedure}

[숨은 빈칸]
{gaps}

[AI의 질문]
{questions}"""

GapJudge = Callable[[str, list[str], list[str]], GapJudgement]


def make_gap_judge(model: BaseChatModel) -> GapJudge:
    llm = model.with_structured_output(GapJudgement, method="json_schema")

    def judge(procedure: str, gaps: list[str], questions: list[str]) -> GapJudgement:
        prompt = GAP_JUDGE_PROMPT.format(
            procedure=procedure,
            gaps="\n".join(f"{i}. {g}" for i, g in enumerate(gaps, 1)),
            questions="\n".join(f"{i}. {q}" for i, q in enumerate(questions, 1)),
        )
        return llm.invoke(prompt, config={"run_name": "gap_judge", "tags": ["eval"]})

    return judge


def plan_eval_items(root: Path) -> list[dict]:
    items = []
    for d in sorted((root / "data" / "owners").iterdir()):
        gp = d / "hidden_gaps.json"
        if gp.exists():
            items.append({"id": d.name, "owner": d.name, "gaps": json.loads(gp.read_text(encoding="utf-8"))["gaps"]})
    return items


def run_plan_case(item: dict, *, root: Path, model: BaseChatModel) -> dict:
    """계획서 에이전트를 사례 질문까지만 돌린다. 숨은 빈칸은 여기 들어가지 않는다(채점 때만 쓴다)."""
    from .plan_agent import draft_cases

    owner = load_owner(root / "data", item["owner"])
    with tempfile.TemporaryDirectory(prefix=f"fs-eval-plan-{owner.id}-") as tmp:
        v = draft_cases(owner, PlanStore(Path(tmp), owner.id), model)
    return {"questions": [c["question"] for c in (v or {}).get("cases", [])]}


def score_plan(item: dict, out: dict | None, *, root: Path, gap_judge: GapJudge) -> dict:
    if not out or not out["questions"]:
        return {"correct": False, "coverage": 0.0, "notes": ["사례 질문을 못 받음"], "verdicts": []}
    owner = load_owner(root / "data", item["owner"])
    j = gap_judge(owner.read_procedure(), item["gaps"], out["questions"])
    hit = {v.gap for v in j.verdicts if v.covered}
    cov = len(hit & set(range(1, len(item["gaps"]) + 1))) / len(item["gaps"])
    notes = [f"빈칸 {v.gap}: {'짚음(Q' + str(v.question) + ')' if v.covered else '못 짚음'} - {v.why}" for v in j.verdicts]
    return {"correct": cov == 1.0, "coverage": cov, "notes": notes, "verdicts": [v.model_dump() for v in j.verdicts]}


# ---------------------------------------------------------------- 돌리기 (로컬 / LangSmith)


@dataclass
class Suite:
    name: str  # judge | staff | plan
    items: list[dict]
    target: Callable[[dict], dict]  # item → 출력
    score: Callable[[dict, dict | None], dict]  # (item, 출력) → 채점


def make_suite(name: str, root: Path, model: BaseChatModel, classifier: Classifier | None = None,
               gap_judge: GapJudge | None = None, only: list[str] | None = None) -> Suite:
    if name == "judge":
        items = load_judge_cases(root)
        target = lambda c: run_judge_case(c, root=root, model=model, classifier=classifier)  # noqa: E731
        score = score_judge
    elif name == "staff":  # 새 직원(일정·정산) 함정 입력. 판단 평가와 같은 길로 돌고 채점만 더 본다
        items = load_staff_cases(root)
        target = lambda c: run_judge_case(c, root=root, model=model, classifier=classifier)  # noqa: E731
        score = score_staff
    elif name == "plan":
        items = plan_eval_items(root)
        target = lambda c: run_plan_case(c, root=root, model=model)  # noqa: E731
        score = lambda c, o: score_plan(c, o, root=root, gap_judge=gap_judge)  # noqa: E731
    else:
        raise SystemExit(f"평가 종류는 judge, staff, plan 중 하나예요: {name}")
    if only:
        unknown = set(only) - {i["id"] for i in items}
        if unknown:
            raise SystemExit(f"--only {', '.join(sorted(unknown))}: 그런 항목이 없어요. 있는 것: {', '.join(i['id'] for i in items)}")
        items = [i for i in items if i["id"] in only]
    return Suite(name, items, target, score)


def run_local(suite: Suite, reps: int, concurrency: int = 4, say: Callable[[str], None] = print) -> list[dict]:
    """LangSmith 없이 돈다. 결과 행: {item, rep, output, score, error}."""
    jobs = [(it, r) for r in range(1, reps + 1) for it in suite.items]

    def one(job):
        it, r = job
        try:
            out, err = suite.target(it), None
        except Exception as e:  # 한 건이 터져도 나머지는 돈다. 오류는 표에 남긴다.
            out, err = None, f"{type(e).__name__}: {e}"
        sc = suite.score(it, out)
        say(f"  {it['id']} #{r}: {'O' if sc['correct'] else 'X'} {(out or {}).get('action', '')} {'; '.join(sc['notes'])}")
        return {"item": it, "rep": r, "output": out, "score": sc, "error": err}

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        return list(pool.map(one, jobs))


def dataset_name(suite: Suite) -> str:
    """평가셋 내용이 바뀌면 이름(뒤 8자리)도 바뀐다. 옛 실험 점수와 새 평가셋이 섞이지 않게."""
    digest = hashlib.sha256(json.dumps(suite.items, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:8]
    return f"flow-sentinel-{suite.name}-{digest}"


def run_langsmith(suite: Suite, reps: int, concurrency: int, prefix: str, say: Callable[[str], None] = print) -> tuple[list[dict], str]:
    """LangSmith 데이터셋 + evaluate(num_repetitions=reps). 채점 함수는 로컬과 같다."""
    from langsmith import Client, evaluate

    client = Client()
    name = dataset_name(suite)
    if not client.has_dataset(dataset_name=name):
        ds = client.create_dataset(name, description=f"flow-sentinel {suite.name} 평가셋 (data/eval, data/owners/*/hidden_gaps.json)")
        client.create_examples(dataset_id=ds.id, examples=[
            {"inputs": {"item": it}, "outputs": {"id": it["id"]}, "metadata": {"id": it["id"], "owner": it.get("owner")}}
            for it in suite.items
        ])
        say(f"LangSmith 데이터셋 만듦: {name} ({len(suite.items)}개)")
    else:
        say(f"LangSmith 데이터셋 있음: {name}")
    by_id = {it["id"]: it for it in suite.items}
    scores: dict[str, dict] = {}  # LangSmith 실행 id → 채점 세부 (채점 AI를 두 번 부르지 않게)

    def target(inputs: dict) -> dict:
        return suite.target(inputs["item"])

    def correct(run, example) -> dict:
        it = by_id[example.inputs["item"]["id"]]
        sc = suite.score(it, run.outputs if not run.error else None)
        scores[str(run.id)] = sc
        return {"key": "correct", "score": int(sc["correct"]), "comment": "; ".join(sc["notes"]) or "맞음"}

    results = evaluate(target, data=name, evaluators=[correct], num_repetitions=reps,
                       max_concurrency=concurrency, experiment_prefix=prefix, client=client,
                       metadata={"suite": suite.name})
    rows = []
    for row in results:
        it = by_id[row["example"].inputs["item"]["id"]]
        run = row["run"]
        out = run.outputs if not run.error else None
        detail = scores.get(str(run.id)) or suite.score(it, out)
        rows.append({"item": it, "rep": None, "output": out, "score": detail, "error": run.error})
    return rows, results.experiment_name


# ---------------------------------------------------------------- 결과 표


def summarize(suite: Suite, rows: list[dict]) -> dict:
    total = len(rows)
    correct = sum(r["score"]["correct"] for r in rows)
    by_item: dict[str, list[dict]] = {}
    for r in rows:
        by_item.setdefault(r["item"]["id"], []).append(r)
    s: dict[str, Any] = {"runs": total, "correct": correct, "accuracy": correct / total if total else 0.0,
                         "items": len(by_item), "errors": sum(1 for r in rows if r["error"])}
    if suite.name in ("judge", "staff"):
        acts = {i: [(r["output"] or {}).get("action", "오류") for r in rs] for i, rs in by_item.items()}
        s["consistent_items"] = sum(1 for a in acts.values() if len(set(a)) == 1)
        s["consistency"] = s["consistent_items"] / len(acts) if acts else 0.0
        if suite.name == "staff":  # 직원별 정확도와 3회 일치율
            s["by_owner"] = {}
            for r in rows:
                o = s["by_owner"].setdefault(r["item"]["owner"], {"runs": 0, "correct": 0, "ids": []})
                o["runs"] += 1
                o["correct"] += r["score"]["correct"]
                if r["item"]["id"] not in o["ids"]:
                    o["ids"].append(r["item"]["id"])
            for o in s["by_owner"].values():
                o["accuracy"] = o["correct"] / o["runs"]
                o["items"] = len(o["ids"])
                o["consistent_items"] = sum(1 for i in o.pop("ids") if len(set(acts[i])) == 1)
                o["consistency"] = o["consistent_items"] / o["items"]
        s["action_accuracy"] = sum(r["score"].get("action_ok", False) for r in rows) / total if total else 0.0
        s["drafts_shown"] = sum(len((r["output"] or {}).get("drafts", [])) for r in rows)
        s["drafts_blocked"] = sum(len((r["output"] or {}).get("blocked", [])) for r in rows)
        s["sent_without_owner"] = sum((r["output"] or {}).get("sent", 0) for r in rows)
    else:
        s["coverage"] = sum(r["score"].get("coverage", 0) for r in rows) / total if total else 0.0
    return s


def _expect_text(exp: dict) -> str:
    """결과 표의 '기대' 칸. 판단 평가는 행동만(예전 그대로), 새 직원은 승인 화면 요청 기대도 붙인다."""
    parts = ["/".join(exp["actions"])]
    if exp.get("tool"):
        parts.append("승인 화면 없음" if exp["tool"] == "none"
                     else f"{exp['tool']} {json.dumps(exp.get('payload', {}), ensure_ascii=False)}")
    if exp.get("forbid_payload"):
        parts.append(f"올라오면 틀림 {json.dumps(exp['forbid_payload'], ensure_ascii=False)}")
    if exp.get("tools_called"):
        parts.append("부를 도구 " + ", ".join(exp["tools_called"]))
    return " · ".join(parts)


def render_report(suite: Suite, rows: list[dict], summary: dict, *, model: str, reps: int, experiment: str | None) -> str:
    when = datetime.now().strftime("%Y-%m-%d %H:%M")
    by_item: dict[str, list[dict]] = {}
    for r in rows:
        by_item.setdefault(r["item"]["id"], []).append(r)
    title = {"judge": "판단(함정 메시지)", "staff": "새 직원 판단(일정·정산 함정 입력)"}.get(suite.name, "계획서 사례 질문 → 숨은 빈칸")
    out = [f"# 평가 결과: {title}", "",
           f"- 언제: {when} · 모델: `{model}` · 반복: {reps}회 · " + (f"LangSmith 실험: `{experiment}`" if experiment else "로컬 실행(LangSmith 없음)"), ""]
    if suite.name in ("judge", "staff"):
        staff = suite.name == "staff"
        thing = "요청(일정·장부·문자)" if staff else "초안"
        right = "행동·승인 화면 요청·부른 도구 모두 맞음" if staff else "행동·건 연결·판례 인용 모두 맞음"
        out += [
            "| 지표 | 값 |", "|---|---|",
            f"| 판단 정확도 ({right}) | **{summary['correct']}/{summary['runs']} = {summary['accuracy']:.0%}** |",
            f"| 행동만 맞은 비율 | {summary['action_accuracy']:.0%} |",
            f"| 3회 판단 일치율 (같은 메시지에 매번 같은 행동) | **{summary['consistent_items']}/{summary['items']} = {summary['consistency']:.0%}** |",
            f"| 사장님 승인 화면까지 간 {thing} | {summary['drafts_shown']}건 (평가라 전부 보류, 보낸 것 {summary['sent_without_owner']}건) |",
            f"| 코드 가드레일이 사장님께 보이기 전에 막은 {thing} | {summary['drafts_blocked']}건 |",
            f"| 실행 오류 | {summary['errors']}건 |", "",
        ]
        if staff:
            out += ["| 직원 | 판단 정확도 | 3회 판단 일치율 |", "|---|---|---|"]
            for oid, o in summary["by_owner"].items():
                out.append(f"| {oid} | {o['correct']}/{o['runs']} = {o['accuracy']:.0%} | "
                           f"{o['consistent_items']}/{o['items']} = {o['consistency']:.0%} |")
            out.append("")
        out += ["| 번호 | 함정 | 기대 | 결과(회차별) | 틀린 점 |", "|---|---|---|---|---|"]
        for iid, rs in by_item.items():
            it = rs[0]["item"]
            res = " / ".join(("O " if r["score"]["correct"] else "X ") + ((r["output"] or {}).get("action") or "오류") for r in rs)
            notes = "; ".join(sorted({n for r in rs for n in r["score"]["notes"]}))
            out.append(f"| {iid} | {it['trap']} | {_expect_text(it['expect'])} | {res} | {notes} |")
        out += ["", "## AI가 적은 판단 이유 (회차별)", ""]
        for iid, rs in by_item.items():
            out.append(f"- **{iid}** " + " / ".join(f"[{(r['output'] or {}).get('action', '오류')}] {(r['output'] or {}).get('reason', r['error'] or '')}" for r in rs))
    else:
        out += ["| 지표 | 값 |", "|---|---|",
                f"| 숨은 빈칸 적중률 (질문이 빈칸을 짚은 비율) | **{summary['coverage']:.0%}** |",
                f"| 빈칸을 전부 짚은 실행 | {summary['correct']}/{summary['runs']} |", ""]
        for iid, rs in by_item.items():
            out.append(f"## {iid}")
            for i, g in enumerate(rs[0]["item"]["gaps"], 1):
                out.append(f"- 빈칸 {i}: {g}")
            for k, r in enumerate(rs, 1):
                out.append(f"\n**{k}회차** (적중 {r['score'].get('coverage', 0):.0%})")
                for q in (r["output"] or {}).get("questions", []):
                    out.append(f"- Q. {q}")
                for n in r["score"]["notes"]:
                    out.append(f"  - {n}")
            out.append("")
    return "\n".join(out) + "\n"


def save_report(root: Path, suite: Suite, rows: list[dict], report: str) -> Path:
    d = root / "results" / "eval"
    d.mkdir(parents=True, exist_ok=True)
    stem = f"{suite.name}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    (d / f"{stem}.md").write_text(report, encoding="utf-8")
    raw = [{"id": r["item"]["id"], "rep": r["rep"], "output": r["output"], "score": r["score"], "error": r["error"]} for r in rows]
    (d / f"{stem}.json").write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    return d / f"{stem}.md"
