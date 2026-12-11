"""가짜 사장님: --answers 재현 실행에서 '사람' 자리를 대신하는 작은 Claude 호출.

왜 필요한가
    계획서 에이전트는 매번 다른 사례 질문을 만든다. 답을 순서대로 적어두면 질문과 답이 엇갈린다.
    그래서 파일에는 사장님 머릿속 메모만 적고, 질문이 오면 이 함수가 메모에서 맞는 답을 고른다.

지키는 것
    - 메모에 있는 것만 답한다. 없으면 "그건 정해둔 게 없어, 그런 건 나한테 물어봐"라고 답한다.
      (가짜 사장님이 규칙을 지어내면 계획서가 사람 대신 AI 생각으로 채워진다.)
    - 이건 사람 역할 대역이다. 에이전트의 판단 경로가 아니다. 영상·실사용은 대화형으로 사람이 직접 답한다.
    - LangSmith 에는 run_name "fake-owner" 로 따로 보인다.
"""

from __future__ import annotations

import json

from pydantic import BaseModel, Field

DEFAULT_OWNER_MODEL = "claude-haiku-5-5"

NO_MEMO_ANSWER = "그건 따로 정해둔 게 없어. 그런 경우는 나한테 먼저 물어봐."

OWNER_PROMPT = """너는 작은 가게 사장님 역할이다. 직원(AI)이 계획서 초안을 보여주며 사례 질문을 했다.
아래 '사장님 메모'에 적힌 내용만 근거로, 질문마다 짧게(한두 문장) 사장님 말투로 답한다.

규칙
- 메모에서 그 질문에 해당하는 내용을 찾아 답한다. 질문과 상관없는 메모는 끌어오지 않는다.
- 메모에 답이 없으면 지어내지 말고 정확히 이렇게 답한다: "{no_memo}"
- 질문 순서대로, 질문 수만큼 답한다.

사장님 메모:
{memo}

계획서 초안:
{draft}

사례 질문:
{questions}"""


class OwnerAnswers(BaseModel):
    answers: list[str] = Field(description="질문 순서대로 사장님 답 한 줄씩")


def build_prompt(memo: list[str], draft: dict, cases: list[dict]) -> str:
    return OWNER_PROMPT.format(
        no_memo=NO_MEMO_ANSWER,
        memo="\n".join(f"- {m}" for m in memo),
        draft=json.dumps(draft, ensure_ascii=False),
        questions="\n".join(f"Q{i}. {c['question']}" for i, c in enumerate(cases, 1)),
    )


def make_owner_answer_fn(model_name: str = DEFAULT_OWNER_MODEL):
    """ScriptedReviewer 에 넘길 함수를 만든다. 실제 호출은 질문이 왔을 때만 한다."""
    from langchain_anthropic import ChatAnthropic

    # with_structured_output: Claude 답을 OwnerAnswers 모양으로 받는다 (자유 글 파싱 불필요)
    llm = ChatAnthropic(model=model_name).with_structured_output(OwnerAnswers)

    def answer(memo: list[str], draft: dict, cases: list[dict]) -> list[str]:
        result = llm.invoke(
            build_prompt(memo, draft, cases),
            config={"run_name": "fake-owner", "tags": ["fake-owner"]},
        )
        return list(result.answers)

    return answer
