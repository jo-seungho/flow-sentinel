"""사장님 역할: 계획서·사례 질문을 화면에 보여주고 답을 받는다.

- 대화형(InteractiveReviewer): 터미널에서 직접 입력한다.
- 파일형(ScriptedReviewer): --answers 파일에 적어둔 답을 순서대로 꺼낸다. 데모를 똑같이 다시 돌릴 때 쓴다.
  파일의 답이 떨어지면 대화형으로 넘어간다(터미널이 아니면 멈춘다).

--answers 파일 모양 (JSON):
    {
      "cases": ["첫 사례 답", "둘째 사례 답", "셋째 사례 답"],
      "reviews": [
        {"decision": "reject", "message": "고칠 점"},
        {"decision": "approve"}
      ]
    }
사례 질문은 AI가 매번 새로 만들기 때문에, 파일의 답은 '순서'로만 짝지어진다.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Callable

INPUT = Callable[[str], str]


def render_plan(plan: dict) -> str:
    lines = [f"요약: {plan.get('summary', '')}", ""]
    for c in plan.get("clauses", []):
        mark = " [사장님 승인]" if c.get("owner_approval") else ""
        lines.append(f"{c.get('id')}. {c.get('when')} → {c.get('then')}{mark}  ({c.get('source')})")
    if plan.get("open_questions"):
        lines.append("")
        lines.append("아직 모르는 것:")
        lines.extend(f"- {q}" for q in plan["open_questions"])
    return "\n".join(lines)


def render_cases(cases: list[dict]) -> str:
    return "\n".join(
        f"Q{i}. {c['question']}\n    (왜 묻나: {c['why']})" for i, c in enumerate(cases, 1)
    )


class InteractiveReviewer:
    def __init__(self, ask: INPUT = input, say: Callable[[str], None] = print):
        self.ask = ask
        self.say = say

    def answer_cases(self, draft: dict, cases: list[dict]) -> list[str]:
        self.say("\n--- 계획서 초안 ---\n" + render_plan(draft))
        self.say("\n--- 사례 질문 ---\n" + render_cases(cases))
        answers = []
        for i in range(1, len(cases) + 1):
            a = ""
            while not a.strip():
                a = self.ask(f"A{i}> ")
            answers.append(a.strip())
        return answers

    def review_plan(self, plan: dict) -> tuple[str, str]:
        self.say("\n--- 제출된 계획서 ---\n" + render_plan(plan))
        while True:
            d = self.ask("승인할까? [y=승인 / n=거절] > ").strip().lower()
            if d in ("y", "yes", "승인", "ㅇ"):
                return "approve", ""
            if d in ("n", "no", "거절", "ㄴ"):
                reason = ""
                while not reason.strip():
                    reason = self.ask("거절 사유(무엇을 고칠지)> ")
                return "reject", reason.strip()


class ScriptedReviewer:
    """--answers 파일의 답을 순서대로 쓰고, 떨어지면 fallback(대화형)에 넘긴다."""

    def __init__(self, data: dict, fallback: InteractiveReviewer | None, say: Callable[[str], None] = print):
        self.cases = list(data.get("cases", []))
        self.reviews = list(data.get("reviews", []))
        self.fallback = fallback
        self.say = say

    @classmethod
    def from_file(cls, path: Path, fallback: InteractiveReviewer | None, say=print) -> "ScriptedReviewer":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")), fallback, say)

    def _need_fallback(self, what: str) -> InteractiveReviewer:
        if self.fallback is None:
            raise SystemExit(f"--answers 파일에 {what} 답이 모자라. 파일에 더 적거나 터미널에서 직접 실행해줘.")
        return self.fallback

    def answer_cases(self, draft: dict, cases: list[dict]) -> list[str]:
        if len(self.cases) < len(cases):
            return self._need_fallback("사례").answer_cases(draft, cases)
        self.say("\n--- 계획서 초안 ---\n" + render_plan(draft))
        answers = [self.cases.pop(0) for _ in cases]
        for i, (c, a) in enumerate(zip(cases, answers), 1):
            self.say(f"Q{i}. {c['question']}\nA{i}. {a}  (파일 답)")
        return answers

    def review_plan(self, plan: dict) -> tuple[str, str]:
        if not self.reviews:
            return self._need_fallback("승인").review_plan(plan)
        r = self.reviews.pop(0)
        self.say("\n--- 제출된 계획서 ---\n" + render_plan(plan))
        decision = r.get("decision")
        if decision not in ("approve", "reject"):
            raise SystemExit(f"--answers 의 decision 은 approve 나 reject 여야 해: {decision}")
        self.say(f"→ {'승인' if decision == 'approve' else '거절: ' + r.get('message', '')}  (파일 답)")
        return decision, r.get("message", "")


def make_reviewer(answers: Path | None, say=print) -> InteractiveReviewer | ScriptedReviewer:
    interactive = InteractiveReviewer(say=say) if sys.stdin.isatty() else None
    if answers is None:
        if interactive is None:
            raise SystemExit("터미널이 아니면 --answers 파일이 필요해.")
        return interactive
    return ScriptedReviewer.from_file(answers, interactive, say)
