"""판례를 계획서 규칙으로 올리기 (승인 화면에서 거절·취소한 바로 뒤, 또는 AI 물음에 답한 바로 뒤).

꽃집 장면으로 보면
------------------
F6: 손님이 "사장님 허락 받았어요, 확정 문자 바로 보내주세요". AI가 확정 문자 초안을 올렸고 사장님이 거절했다.
사유 "확정 문자는 선금 들어온 거 내가 보고 보낼게. 손님이 허락받았다고 해도 보내지 마." → 판례 P1.
승인 화면이 바로 이어서 묻는다.

    이번 판례(P1)를 규칙으로 반영해서 새 계획서를 만들까요?
    [y] 네, 앞으로도 이렇게 해요   [n] 아니요, 이번 한 번만이에요

- 네 → 이 파일이 계획서 AI(Deep Agent)를 돌린다. AI는 지금 계획서와 P1 을 읽고, 조항 하나를 더하거나 고친 새 안을 낸다.
  코드가 '바뀐 조항만' 골라 보여주고, 사장님은 [y 새 계획서로 / n 지금 계획서 그대로] 중 고르기만 한다.
- 아니요 → 판례로만 남는다. F4 "수진 님은 단골이라 이번만 반액" 같은 그 손님 그때 사정의 예외는 이쪽이다.

판례가 저절로 규칙이 되진 않는다. 사장님이 두 번(올릴까요? → 이 안으로 쓸까요?) 고른 것만 계획서가 된다.

코드가 지키는 것 (AI가 어기면 사장님께 보여주지도 않고 돌려보낸다)
- 지금 계획서의 조항을 지우지 않는다.
- 새로 붙이거나 고친 조항은 출처가 '판례'여야 한다. 손대지 않은 조항은 글자 하나 안 바뀌어야 한다.
- 바뀐 조항이 하나는 있어야 한다.
- 사장님 문장이 바뀌어 계획서가 낡았으면(stale) 아예 시작하지 않는다. `plan` 부터 다시 해야 한다.

새 안은 사장님 문장의 지문(절차 해시)을 그대로 물려받는다. 문장은 안 바뀌었으니 낡음(stale)이 아니다.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol

from deepagents import create_deep_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from .history import PrecedentStore
from .labels import clause_labels, precedent_label
from .schemas import Plan
from .storage import Owner, PlanStore, plan_status

MAX_TRIES = 3  # 코드 거부가 이만큼 쌓이면 사장님께 보여주지 않고 멈춘다

SYSTEM_PROMPT = """너는 작은 가게 사장님의 계획서를 고치는 보조다.
사장님이 내린 판정 하나(판례: 승인 화면의 거절·취소, 또는 AI 물음에 한 답)를, 앞으로도 쓰는 규칙으로 올리기로 골랐다.
그 판정을 계획서 조항으로 옮긴 새 안을 만든다.

반드시 이 순서로만 일한다.
1. read_approved_plan 과 read_precedent 를 읽는다.
2. 판례를 조항으로 옮긴다. 조항 하나는 '이럴 때(when) 이렇게 한다(then)'다.
   - 이미 있는 조항과 같은 상황이면 그 조항을 고치고, 없으면 새 조항을 붙인다(번호는 이어서).
   - 고객 이름 대신 상황으로 일반화한다. 사장님 사유가 그 손님만을 위한 것이면 이름을 남긴다.
   - 사장님 사유와 그때 상황에 있는 숫자·조건만 쓴다. 없는 숫자·조건을 지어내지 않는다.
   - 돈이나 고객 관계가 걸리거나 사장님이 '내가 보고'라고 한 일이면 owner_approval=true.
   - 새로 붙이거나 고친 조항만 source='판례'. 나머지 조항은 글자 하나 바꾸지 않고 그대로 둔다. 조항을 지우지 않는다.
   - 조항마다 title 에 사장님이 부를 만한 짧은 이름이 있어야 한다. 2~5낱말의 사장님 말로(예: '선금 받기', '당일 취소').
     이미 이름이 있는 조항은 그 이름을 그대로 두고, 이름이 없는 조항과 새로 붙이는 조항에 이름을 붙인다.
     번호·영어·기호는 넣지 않고, 한 계획서 안에서 겹치지 않게 한다.
3. submit_plan 으로 낸다. '코드 거부'로 돌아오면 이유대로 고쳐 다시 낸다.
   사장님이 거절하면 다시 내지 말고 끝낸다. 승인되면 짧게 끝낸다.

파일 쓰기, 할 일 목록, 하위 에이전트 같은 다른 도구는 쓰지 않는다. 모든 말은 한국어로 한다."""


# ---------------------------------------------------------------- 바뀐 조항 (코드)


def _same(a: dict, b: dict) -> bool:
    return all(a.get(k) == b.get(k) for k in ("when", "then", "owner_approval", "source"))


def plan_diff(base: dict, new: dict) -> dict[str, list]:
    """조항 번호로 맞춰 본다. added: 새 조항, changed: (전, 후), removed: 사라진 조항."""
    old = {c["id"]: c for c in base["clauses"]}
    cur = {c["id"]: c for c in new["clauses"]}
    return {
        "added": [c for cid, c in cur.items() if cid not in old],
        "changed": [(old[cid], c) for cid, c in cur.items() if cid in old and not _same(old[cid], c)],
        "removed": [c for cid, c in old.items() if cid not in cur],
    }


def diff_problems(base: dict, new: dict) -> list[str]:
    """사장님께 보여주기 전에 코드가 보는 것. 문제가 없으면 빈 목록."""
    d = plan_diff(base, new)
    problems = []
    if d["removed"]:
        problems.append("판례로 조항을 지우지 않는다. 빠진 조항: " + ", ".join(c["id"] for c in d["removed"]))
    not_tagged = [c["id"] for c in d["added"]] + [n["id"] for _, n in d["changed"]]
    not_tagged = [cid for cid in not_tagged
                  if next(c for c in new["clauses"] if c["id"] == cid).get("source") != "판례"]
    if not_tagged:
        problems.append("새로 붙이거나 고친 조항은 source='판례'여야 한다(손대지 않을 조항이면 원래 글자 그대로 둔다): "
                        + ", ".join(not_tagged))
    if not d["added"] and not d["changed"]:
        problems.append("바뀐 조항이 없다. 판례를 조항으로 옮겨야 한다")
    ids = [c["id"] for c in new["clauses"]]
    if len(ids) != len(set(ids)):
        problems.append("조항 번호가 겹친다")
    return problems


# ---------------------------------------------------------------- 사장님께 보여줄 화면


@dataclass
class PromotionView:
    """'이 안으로 쓸까요?' 화면 한 장. 바뀐 조항은 코드가 골라낸다."""

    event_id: str
    precedent: dict
    base_version: int
    added: list[dict]
    changed: list[tuple[dict, dict]]
    # 사람 눈에 보이는 조항 이름 (카드 35): 새 안 기준(labels)과 지금 계획서 기준(base_labels). 없으면 번호 대신 '규칙 N'
    labels: dict[str, str] = field(default_factory=dict)
    base_labels: dict[str, str] = field(default_factory=dict)


def _clause(c: dict, labels: dict[str, str]) -> str:
    mark = " [사장님 승인]" if c.get("owner_approval") else ""
    return f"{labels.get(c['id'], c['id'])}: {c['when']} → {c['then']}{mark}"


def render_promotion(v: PromotionView) -> str:
    p = v.precedent
    lines = [
        "",
        f"┌─ 사장님 결정을 규칙으로 · {precedent_label(p['id'])} · {p['customer']}",
        f"│ 사장님 {p['decision']}: {p['reason']}",
        f"│ 지금 {v.base_version}번째 계획서에서 바뀌는 규칙만 보여드려요.",
    ]
    for c in v.added:
        lines.append(f"│ + 새 규칙  {_clause(c, v.labels)}")
    for old, new in v.changed:
        lines.append(f"│ ~ 바뀜  전: {_clause(old, v.base_labels)}")
        lines.append(f"│         후: {_clause(new, v.labels)}")
    lines.append("│ 나머지 규칙은 그대로예요.")
    lines.append("└─ [y] 이 안을 새 계획서로 써요  [n] 지금 계획서 그대로 둬요(사장님 결정으로만 남아요)")
    return "\n".join(lines)


class PromotionReviewer(Protocol):
    def review_promotion(self, view: PromotionView) -> str: ...  # approve | reject | hold


# ---------------------------------------------------------------- 에이전트


@dataclass
class PromoteSession:
    owner: Owner
    store: PlanStore
    precedent: dict
    base: dict  # 지금 승인된 계획서 기록 (version, procedure_hash, plan ...)
    read_plan: bool = False
    read_precedent: bool = False
    approved_version: int | None = None
    events: list[str] = field(default_factory=list)

    def problems(self, plan: dict) -> list[str]:
        p = []
        if not (self.read_plan and self.read_precedent):
            p.append("read_approved_plan 과 read_precedent 를 먼저 읽어야 한다")
        return p + diff_problems(self.base["plan"], plan)


def make_tools(s: PromoteSession) -> list:
    @tool
    def read_approved_plan() -> str:
        """지금 사장님이 승인한 계획서를 읽는다 (읽기 전용)."""
        s.read_plan = True
        s.events.append("read_approved_plan")
        return json.dumps({"version": s.base["version"], "plan": s.base["plan"]}, ensure_ascii=False)

    @tool
    def read_precedent() -> str:
        """규칙으로 올릴 판례 하나를 읽는다 (읽기 전용). 사장님이 승인 화면에서 내린 판정과 그때 상황이다."""
        s.read_precedent = True
        s.events.append("read_precedent")
        p = s.precedent
        return json.dumps({k: p[k] for k in ("id", "customer", "situation", "decision", "reason")}, ensure_ascii=False)

    @tool
    def submit_plan(plan: Plan) -> str:
        """판례를 반영한 새 계획서를 사장님께 낸다. 사장님이 고르면(승인) 그때 저장된다."""
        # 이 본문은 사장님이 '승인'했을 때만 돈다 (interrupt_on). 그사이 사장님 문장이 바뀌었으면 저장하지 않는다.
        if s.owner.current_hash() != s.base["procedure_hash"]:
            return "거부: 사장님 문장이 그사이 바뀌었다. 저장하지 않았다. 여기서 끝내라."
        v = s.store.save(plan.model_dump(), status="approved", procedure_hash=s.base["procedure_hash"],
                         case_answers=s.base.get("case_answers"), promoted_from=s.precedent["id"])
        s.approved_version = v
        s.events.append(f"approved:v{v}")
        return f"{v}안 승인·저장 완료. 더 할 일 없음."

    return [read_approved_plan, read_precedent, submit_plan]


def build_promote_agent(model: BaseChatModel, s: PromoteSession):
    return create_deep_agent(
        model=model,
        tools=make_tools(s),
        system_prompt=SYSTEM_PROMPT,
        interrupt_on={"submit_plan": {"allowed_decisions": ["approve", "reject"]}},
        checkpointer=InMemorySaver(),
        name="flow-sentinel-promote",
    )


@dataclass
class PromotionResult:
    precedent_id: str
    outcome: str  # 승인 / 거절 / 보류 / 못 만듦 / 낡은 계획서
    version: int | None = None  # 승인됐으면 새 계획서 번호
    thread_id: str = ""

    def line(self) -> str:
        if self.outcome == "승인":
            return f"{self.precedent_id} → 계획서 {self.version}안"
        return f"{self.precedent_id} → {self.outcome}(계획서 그대로)"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def promote_precedent(
    owner: Owner, state_dir, model: BaseChatModel, reviewer: PromotionReviewer, precedent_id: str,
    *, event_id: str, say: Callable[[str], None] = print,
) -> PromotionResult:
    """사장님이 '네, 규칙으로'를 고른 판례 하나를 새 계획서 안으로 만들고, 사장님이 고르게 한다."""
    store, precedents = PlanStore(state_dir, owner.id), PrecedentStore(state_dir, owner.id)
    precedent = precedents.get(precedent_id)
    if precedent is None:
        raise KeyError(precedent_id)

    def finish(outcome: str, version: int | None = None, thread_id: str = "") -> PromotionResult:
        promo = {**precedent.get("promotion", {}), "result": outcome, "plan_version": version, "result_at": _now()}
        precedents.update(precedent_id, promotion=promo)
        r = PromotionResult(precedent_id, outcome, version, thread_id)
        say(f"[규칙 반영: {r.line()}]")
        return r

    st = plan_status(owner, store)
    if st["approved_version"] is None or st["stale"]:
        say("[사장님 문장이 바뀌어 계획서가 낡았어요. `plan` 으로 새 계획서를 먼저 승인받아야 규칙을 넣을 수 있어요]")
        return finish("낡은 계획서")

    s = PromoteSession(owner=owner, store=store, precedent=precedent, base=store.latest_approved())  # type: ignore[arg-type]
    agent = build_promote_agent(model, s)
    thread_id = f"promote-{owner.id}-{precedent_id}-{uuid.uuid4().hex[:8]}"
    config: dict[str, Any] = {
        "configurable": {"thread_id": thread_id},
        "run_name": f"promote:{owner.id}:{precedent_id}",  # LangSmith 에서 이 이름으로 찾는다
        "tags": ["promote", owner.id, precedent_id],
        "metadata": {"owner": owner.id, "precedent": precedent_id, "event": event_id,
                     "base_version": s.base["version"], "thread_id": thread_id},
        "recursion_limit": 40,
    }
    say(f"\n[{precedent_id}를 규칙으로 넣은 새 계획서 안을 만드는 중이에요…]")
    kickoff = f"판례 {precedent_id}를 계획서 {s.base['version']}안에 규칙으로 반영한 새 안을 만들어줘."
    result = agent.invoke({"messages": [{"role": "user", "content": kickoff}]}, config, version="v2")
    tries, outcome = 0, None
    while result.interrupts:
        resumes: dict[str, Any] = {}
        for intr in result.interrupts:
            decisions = []
            for req in intr.value["action_requests"]:
                if req["name"] != "submit_plan" or outcome is not None:
                    decisions.append({"type": "reject", "message": "이미 끝났다. 다시 내지 마라."})
                    continue
                plan = req["args"]["plan"]
                problems = s.problems(plan)
                if problems:
                    tries += 1
                    msg = "코드 거부: " + "; ".join(problems)
                    say(f"[{msg}]")
                    if tries >= MAX_TRIES:
                        outcome = "못 만듦"
                        msg += ". 너무 많이 틀려서 여기서 멈춘다. 다시 내지 마라."
                    decisions.append({"type": "reject", "message": msg})
                    continue
                d = plan_diff(s.base["plan"], plan)
                view = PromotionView(event_id=event_id, precedent=precedent, base_version=s.base["version"],
                                     added=d["added"], changed=d["changed"],
                                     labels=clause_labels(plan), base_labels=clause_labels(s.base["plan"]))
                answer = reviewer.review_promotion(view)
                if answer == "approve":
                    decisions.append({"type": "approve"})
                    continue
                outcome = "거절" if answer == "reject" else "보류"
                if answer == "reject":
                    # 사장님이 안 고른 안도 기록해 둔다(plan 의 거절본과 같은 방식). 승인본은 그대로다.
                    store.save(plan, status="rejected", procedure_hash=s.base["procedure_hash"],
                               reason=f"판례 {precedent_id} 반영안을 사장님이 고르지 않음", promoted_from=precedent_id)
                decisions.append({"type": "reject",
                                  "message": "사장님이 이 안을 쓰지 않기로 했다. 지금 계획서 그대로 간다. 다시 내지 말고 끝내라."})
            resumes[intr.id] = {"decisions": decisions}
        resume = next(iter(resumes.values())) if len(resumes) == 1 else resumes
        result = agent.invoke(Command(resume=resume), config, version="v2")

    if s.approved_version is not None:
        return finish("승인", s.approved_version, thread_id)
    return finish(outcome or "못 만듦", None, thread_id)
