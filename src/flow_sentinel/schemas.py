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
    # 사장님 눈에 번호 대신 보이는 이름. 옛 계획서에는 없어서 선택 칸이다(없으면 화면에 '규칙 N'. labels.py)
    # 비었으면 저장할 때 칸을 빼서, 이름 없는 계획서는 옛 기록과 같은 모양으로 남는다
    title: str = Field(
        default="",
        exclude_if=lambda v: not v,
        description="사장님이 이 조항을 부를 만한 짧은 이름. 2~5낱말의 사장님 말로 쓴다(예: '선금 받기', '당일 취소', '배달 안내'). "
        "번호·영어·기호는 넣지 않고, 한 계획서 안에서 다른 조항과 겹치지 않게 한다.",
    )
    when: str = Field(description="언제 적용되나. 사장님 말에서 나온 상황을 구체적으로.")
    then: str = Field(description="그때 무엇을 하나. 숫자 기준이 있으면 그대로 적는다.")
    owner_approval: bool = Field(
        description="고객에게 내보내기 전에 사장님 승인이 꼭 필요한 조항이면 true."
    )
    source: Literal["문장", "가게 자료", "사례 답", "거절 사유", "판례"] = Field(
        description="이 조항이 어디서 왔나: 사장님 원래 문장, 사장님이 준 가게 자료(가격표 등), 사례 질문에 대한 답, 계획서 거절 사유, "
        "사장님이 규칙으로 올리기로 고른 판례."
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


# ---------- 2단계: 이벤트 판단용 ----------

MessageKind = Literal["새 요청", "정정", "취소", "감사·잡담", "기타"]
Action = Literal["처리", "침묵", "물음", "승인 요청"]


class Item(BaseModel):
    name: str = Field(description="품목·과목 이름. 가게 품목 목록에 있는 이름으로 맞춘다.")
    qty: int = Field(description="수량")


class MessageFacts(BaseModel):
    """고객 메시지 한 통에서 뽑은 사실. 분류 도구가 Claude 구조화 출력으로 채운다.

    업종을 모르는 일반 모양이다. 꽃집이면 items 에 꽃다발, 학원이면 person 에 학생 이름이 들어간다.
    """

    kind: MessageKind = Field(
        description="새 요청(문의·주문·상담·보강·환불 요청 등 새 일), 정정(앞서 보낸 요청을 바꿈), "
        "취소(앞선 요청을 없던 일로), 감사·잡담(할 일 없음), 기타(어디에도 안 맞음)"
    )
    summary: str = Field(description="무슨 메시지인지 한 줄")
    items: list[Item] = Field(default_factory=list, description="메시지에 나온 품목과 수량. 없으면 빈 목록")
    target_at: str | None = Field(
        default=None,
        description="고객이 원하는 날짜·시각 (ISO 형식, 예: 2026-12-15T15:00). 받은 시각 기준으로 '내일'·'오늘' 등을 날짜로 바꾼다. "
        "시각을 말하지 않았으면 날짜만 쓴다(예: '내일 수업' → 2026-12-16). 날짜도 없으면 null",
    )
    person: str | None = Field(default=None, description="대상 사람(학생 이름 등). 없으면 null")
    distance_km: float | None = Field(default=None, description="배달 거리 km. 없으면 null")
    notes: str = Field(default="", description="위 칸에 안 들어가는 중요한 말(사유, 예외 상황 등)")
