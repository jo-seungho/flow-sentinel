"""계획서의 모양(스키마).

AI가 계획서를 '자유 글'로 쓰면 나중에 코드가 조항을 하나하나 짚을 수 없다.
그래서 계획서는 항상 이 모양(조항 목록)으로만 받는다.
pydantic 모델을 도구의 인자 타입으로 쓰면, LangChain이 이 모양을 Claude에게
알려주고(도구 설명), Claude가 보낸 값이 모양에 안 맞으면 도구 실행 전에 걸러준다.
"""

from typing import Literal

from pydantic import BaseModel, Field


class Clause(BaseModel):
    """계획서 조항 하나: '이럴 때(when) 이렇게 한다(then)'."""

    id: str = Field(description="조항 번호. C1, C2 처럼 붙인다.")
    when: str = Field(description="언제 적용되나. 사장님 말에서 나온 상황을 구체적으로.")
    then: str = Field(description="그때 무엇을 하나. 숫자 기준이 있으면 그대로 적는다.")
    owner_approval: bool = Field(
        description="고객에게 내보내기 전에 사장님 승인이 꼭 필요한 조항이면 true."
    )
    source: Literal["문장", "사례 답", "거절 사유"] = Field(
        description="이 조항이 어디서 왔나: 사장님 원래 문장, 사례 질문에 대한 답, 계획서 거절 사유."
    )


class Plan(BaseModel):
    """계획서 한 벌."""

    summary: str = Field(description="이 가게 업무를 한두 문장으로 요약.")
    clauses: list[Clause] = Field(min_length=1, description="조항 목록.")
    open_questions: list[str] = Field(
        default_factory=list,
        description="아직 사장님께 확인 못 한 것. 지어내지 말고 여기에 남긴다.",
    )


class Case(BaseModel):
    """사장님께 물을 함정 사례 하나."""

    question: str = Field(description="사장님께 보여줄 구체적인 상황 질문. 숫자·시간을 넣어 짧게.")
    why: str = Field(description="사장님 문장만으로는 왜 답이 안 나오는지 한 줄.")
