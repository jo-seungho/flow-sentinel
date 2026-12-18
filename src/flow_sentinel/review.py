"""사장님 역할: 계획서·사례 질문을 화면에 보여주고 답을 받는다.

- 대화형(InteractiveReviewer): 터미널에서 사람이 직접 입력한다. 영상·실사용은 이쪽.
- 파일형(ScriptedReviewer): --answers 파일로 사람 없이 끝까지 돌린다. 심사위원 재현용.

파일형의 문제와 해법
    사례 질문은 AI가 매번 새로 만든다. 그래서 답을 순서대로 적어두면 질문과 답이 엇갈린다.
    대신 파일에는 '사장님 머릿속 메모'를 적고, 질문이 오면 가짜 사장님(작은 Claude 호출)이
    메모에서 그 질문에 맞는 답만 골라 사장님 말투로 답한다. 메모에 없는 건 지어내지 않고
    "그건 정해둔 게 없어"라고 답한다.
    가짜 사장님은 '사람 역할 대역'이다. 에이전트의 판단 경로가 아니다(에이전트는 Deep Agent 하나뿐).

--answers 파일 모양 (JSON):
    {
      "owner_memo": ["사장님이 머릿속에 갖고 있는 규칙 한 줄", "..."],
      "reviews": [
        {"decision": "reject", "message": "고칠 점"},
        {"decision": "approve"}
      ]
    }
승인/거절(reviews)은 질문 내용과 상관없이 '몇 번째 제출이냐'로만 정해지므로 순서대로 꺼낸다.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Callable

from .labels import clause_labels

INPUT = Callable[[str], str]


def render_plan(plan: dict) -> str:
    lines = [f"요약: {plan.get('summary', '')}", ""]
    labels = clause_labels(plan)  # 조항 번호 대신 이름 (카드 35)
    for c in plan.get("clauses", []):
        mark = " [사장님 승인]" if c.get("owner_approval") else ""
        name = labels.get(str(c.get("id")), str(c.get("id")))
        lines.append(f"{name}: {c.get('when')} → {c.get('then')}{mark}  ({c.get('source')})")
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
            d = self.ask("승인할까요? [y 승인 / n 거절] > ").strip().lower()
            if d in ("y", "yes", "승인", "ㅇ"):
                return "approve", ""
            if d in ("n", "no", "거절", "ㄴ"):
                reason = ""
                while not reason.strip():
                    reason = self.ask("무엇을 고칠지 적어 주세요> ")
                return "reject", reason.strip()


# 가짜 사장님: (메모, 초안, 사례 목록) → 사례마다 답 한 줄
OwnerAnswerFn = Callable[[list[str], dict, list[dict]], list[str]]


class ScriptedReviewer:
    """--answers 파일로 답한다. 사례 답은 가짜 사장님이 메모를 보고, 승인/거절은 파일 순서대로."""

    def __init__(
        self,
        data: dict,
        answer_fn: OwnerAnswerFn | None,
        fallback: InteractiveReviewer | None,
        say: Callable[[str], None] = print,
    ):
        self.memo = list(data.get("owner_memo", []))
        self.reviews = list(data.get("reviews", []))
        self.answer_fn = answer_fn
        self.fallback = fallback
        self.say = say

    @classmethod
    def from_file(cls, path: Path, answer_fn, fallback, say=print) -> "ScriptedReviewer":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")), answer_fn, fallback, say)

    def _need_fallback(self, what: str) -> InteractiveReviewer:
        if self.fallback is None:
            raise SystemExit(f"--answers 파일에 {what}이(가) 없어요. 파일에 더 적거나 터미널에서 직접 실행해 주세요.")
        return self.fallback

    def answer_cases(self, draft: dict, cases: list[dict]) -> list[str]:
        if not self.memo or self.answer_fn is None:
            return self._need_fallback("owner_memo").answer_cases(draft, cases)
        self.say("\n--- 계획서 초안 ---\n" + render_plan(draft))
        answers = self.answer_fn(self.memo, draft, cases)
        if len(answers) != len(cases):
            raise RuntimeError(f"가짜 사장님 답 개수가 안 맞아: 질문 {len(cases)}개, 답 {len(answers)}개")
        for i, (c, a) in enumerate(zip(cases, answers), 1):
            self.say(f"Q{i}. {c['question']}\nA{i}. {a}  (가짜 사장님, 메모 기반)")
        return answers

    def review_plan(self, plan: dict) -> tuple[str, str]:
        if not self.reviews:
            return self._need_fallback("승인 답(reviews)").review_plan(plan)
        r = self.reviews.pop(0)
        self.say("\n--- 제출된 계획서 ---\n" + render_plan(plan))
        decision = r.get("decision")
        if decision not in ("approve", "reject"):
            raise SystemExit(f"--answers 의 decision 은 approve 나 reject 여야 해요: {decision}")
        self.say(f"→ {'승인' if decision == 'approve' else '거절: ' + r.get('message', '')}  (파일 답)")
        return decision, r.get("message", "")


def make_reviewer(
    answers: Path | None, answer_fn: OwnerAnswerFn | None = None, say=print
) -> InteractiveReviewer | ScriptedReviewer:
    interactive = InteractiveReviewer(say=say) if sys.stdin.isatty() else None
    if answers is None:
        if interactive is None:
            raise SystemExit("터미널이 아니면 --answers 파일이 필요해요.")
        return interactive
    return ScriptedReviewer.from_file(answers, answer_fn, interactive, say)
