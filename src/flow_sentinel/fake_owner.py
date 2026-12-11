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

# 처음엔 haiku 로 했는데 메모에 있는 답을 "정해둔 게 없어"로 놓친 일이 있어(12/11 실행) 에이전트와 같은 모델을 쓴다.
DEFAULT_OWNER_MODEL = "claude-sonnet-5-5"

NO_MEMO_ANSWER = "그건 따로 정해둔 게 없어. 그런 경우는 나한테 먼저 물어봐."

OWNER_PROMPT = """너는 작은 가게 사장님 역할이다. 직원(AI)이 계획서 초안을 보여주며 사례 질문을 했다.
아래 '사장님 메모'에 적힌 내용만 근거로, 질문마다 짧게(한두 문장) 사장님 말투로 답한다.

규칙
- 질문마다 메모 번호를 하나씩 전부 훑어보고, 그 질문에 답이 되는 메모 번호를 memo_ids 에 적는다.
  질문의 표현이 메모와 달라도(예: "12일째", "40% 지난 시점") 뜻이 같으면 해당한다.
- 답은 그 메모 내용만으로 쓴다. 메모에 없는 숫자·조건을 덧붙이지 않는다.
- 질문 하나에 여러 가지를 물으면, 메모에 있는 부분은 답하고 없는 부분만 "{no_memo}"라고 답한다.
- 해당 메모가 하나도 없으면 memo_ids 를 비우고 정확히 이렇게 답한다: "{no_memo}"
- 사장님이 직원에게 하는 반말로, 질문 순서대로, 질문 수만큼 답한다.

사장님 메모:
{memo}

계획서 초안:
{draft}

사례 질문:
{questions}"""


class OwnerAnswer(BaseModel):
    memo_ids: list[int] = Field(description="이 답의 근거가 된 메모 번호. 없으면 빈 목록")
    answer: str = Field(description="사장님 답")


class OwnerAnswers(BaseModel):
    answers: list[OwnerAnswer] = Field(description="질문 순서대로 하나씩")


def finalize(result: OwnerAnswers, memo_count: int) -> list[str]:
    """근거 메모가 없는(또는 없는 번호를 댄) 답은 코드가 '정해둔 게 없어'로 바꾼다. 지어낸 답 차단."""
    out = []
    for a in result.answers:
        ids = [i for i in a.memo_ids if 1 <= i <= memo_count]
        out.append(f"{a.answer} (메모 {', '.join(map(str, ids))})" if ids else NO_MEMO_ANSWER)
    return out


def build_prompt(memo: list[str], draft: dict, cases: list[dict]) -> str:
    return OWNER_PROMPT.format(
        no_memo=NO_MEMO_ANSWER,
        memo="\n".join(f"{i}. {m}" for i, m in enumerate(memo, 1)),
        draft=json.dumps(draft, ensure_ascii=False),
        questions="\n".join(f"Q{i}. {c['question']}" for i, c in enumerate(cases, 1)),
    )


def make_owner_answer_fn(model_name: str = DEFAULT_OWNER_MODEL):
    """ScriptedReviewer 에 넘길 함수를 만든다. 실제 호출은 질문이 왔을 때만 한다."""
    from langchain_anthropic import ChatAnthropic

    # with_structured_output: Claude 답을 OwnerAnswers 모양으로 받는다 (자유 글 파싱 불필요)
    llm = ChatAnthropic(model=model_name).with_structured_output(OwnerAnswers, method="json_schema")

    def answer(memo: list[str], draft: dict, cases: list[dict]) -> list[str]:
        result = llm.invoke(
            build_prompt(memo, draft, cases),
            config={"run_name": "fake-owner", "tags": ["fake-owner"]},
        )
        return finalize(result, len(memo))

    return answer
