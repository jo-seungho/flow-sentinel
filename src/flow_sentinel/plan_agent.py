"""`plan` 명령의 두뇌: 사장님 문장(+가게 자료) → 계획서 초안 → 사례 질문 3~6개 → 답 반영 → 승인/거절 → 버전 저장.

큰 그림 (LangChain 처음 보는 사람용)
-----------------------------------
- `create_deep_agent`(deepagents)는 "Claude + 도구 + 반복"을 묶은 에이전트를 만든다.
  Claude가 도구를 부르겠다고 하면 에이전트가 그 도구(파이썬 함수)를 실행하고,
  결과를 다시 Claude에게 보여준다. Claude가 더 부를 도구가 없을 때까지 반복한다.
- 에이전트는 LangGraph '그래프'로 돌아간다. 그래프는 중간에 멈출 수 있다(interrupt).
  멈춘 지점은 checkpointer(여기선 메모리)에 저장되고, `Command(resume=...)`로 이어서 돈다.
- 이 파일은 두 군데서 멈춘다.
  1) 사례 질문: `ask_owner_cases` 도구 안에서 `interrupt()`를 직접 불러 사장님 답을 기다린다.
  2) 계획서 승인: `submit_plan` 도구에 `interrupt_on`을 걸어, 도구가 실행되기 *전에*
     deepagents가 멈추고 사장님의 승인(approve)/거절(reject)을 받는다.
     거절되면 도구는 실행되지 않고, 거절 사유가 Claude에게 전달돼 수정본을 다시 낸다.
- LangSmith: 환경변수(LANGSMITH_TRACING=true, LANGSMITH_API_KEY)가 있으면 위 과정이 전부
  자동으로 trace에 남는다. 코드에서 따로 할 일은 config에 이름·태그를 붙이는 것뿐이다.

"AI는 제안하고, 코드가 집행하고, 사장님은 승인한다."
저장·번호 매기기·지문 비교·순서 검사는 전부 코드가 한다. Claude는 계획서 내용과 질문만 쓴다.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from deepagents import create_deep_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command, interrupt

from .schemas import Case, Plan
from .storage import Owner, PlanStore

# PLAN 3절: 사례 질문은 3~6개. 공통 빈칸(취소·환불, 예약 확정, 가격 안내) 중 답이 없는 것 + 가게별 함정 3개.
# (2026-12-14 30명 시험: 3개로는 사장님 머릿속 규칙을 3분의 1만 뽑아서, 손님 문자마다 사장님께 다시 물었다)
CASE_MIN, CASE_MAX = 3, 6
MAX_REVIEWS = 4  # 거절이 계속되면 무한 반복하지 않고 멈춘다

SYSTEM_PROMPT = """너는 작은 가게 사장님의 업무 절차를 '계획서'로 정리하는 보조다.
사장님은 직원도 개발자도 없다. 사장님이 말로 쓴 몇 문장이 유일한 근거다.

반드시 이 순서로만 일한다.
1. read_procedure 로 사장님 문장과 (있으면) 가게 자료를 읽는다. 이전 승인본이 있다고 들었으면 read_approved_plan 도 읽는다.
   이전 승인본의 source='판례' 조항은 사장님이 직접 고른 규칙이다. 바뀐 문장과 부딪히지 않으면 그대로 둔다. 새 조항에 '판례' 출처를 붙이지 않는다.
2. 머릿속으로 계획서 초안을 만든다. 조항 하나는 '이럴 때(when) 이렇게 한다(then)'다.
   - 사장님 문장에 있는 숫자·조건은 그대로 옮긴다. 문장에 없는 규칙을 지어내지 않는다.
   - 가게 자료의 가격·영업시간·휴무·계좌·지역은 글자와 숫자 그대로 조항으로 옮기고 source='가게 자료'로 한다.
     '1호 32,000원 / 2호 42,000원'처럼 이름이 짧으면 같은 줄의 품목 이름을 붙여 '생크림 케이크 2호'처럼 적는다.
   - 모르는 것은 조항으로 만들지 말고 open_questions 에 남긴다.
   - 돈(환불·선금·할인)이나 고객 관계가 걸린 회신, 사장님이 "내가 보고"라고 한 일은 owner_approval=true.
   - 조항마다 title 에 사장님이 부를 만한 짧은 이름을 붙인다. 2~5낱말의 사장님 말로(예: '선금 받기', '당일 취소', '배달 안내').
     번호·영어·기호는 넣지 않고, 한 계획서 안에서 겹치지 않게 한다. 조항을 고치거나 더할 때도 이름을 붙인다.
3. ask_owner_cases 를 딱 한 번 부른다. 초안(draft)과 함께, 문장·가게 자료만으로는 답이 안 나오는 사례를 3~6개 묻는다.
   숫자와 시간을 넣어 구체적으로, 질문 하나에 한 가지만 짧게 묻는다.
   먼저 어느 가게든 빠지기 쉬운 공통 빈칸 세 가지 중 문장·가게 자료에 답이 없는 것을 하나씩 묻는다.
   ㄱ) 손님이 취소·변경하면 환불이나 위약 기준(며칠 전까지, 몇 %).
   ㄴ) 예약·주문을 누가 확정하나(직원이 접수 답장까지만 쓰고 확정은 사장님인지).
   ㄷ) 가격을 손님에게 어디까지 안내하나(가격표대로 바로 안내해도 되는지, 사장님이 보고 정하는 것은 무엇인지).
   그다음 이 가게만의 함정 사례를 3개 묻는다. 아래 순서로 찾는다(위가 더 중요).
   가) 조건의 반대쪽이 빈 규칙: 'A면 B'만 있고 A가 아닐 때(기준 미달, 범위 밖, 구간 사이)는 어떻게 할지 없는 것.
   나) 기한이나 안 지켰을 때 처리가 없는 의무: '먼저 받아야/해야 한다'인데 언제까지인지, 안 하면 어떻게 하는지.
   다) 딱 잘라 막은 규칙('안 된다')에 피할 수 없는 사정(아픔, 사고 등)이 오면 예외인지.
   라) 경계값(기준 바로 근처), 뜻이 모호한 단어, 두 조항이 부딪히는 경우.
   함정 사례는 서로 다른 규칙에서 고른다. 문장·가게 자료만 읽어도 답이 나오는 건 묻지 않는다. 합쳐 6개를 넘지 않는다.
4. 사장님 답을 조항에 반영해 submit_plan 으로 제출한다. 답에서 나온 조항은 source='사례 답'.
5. submit_plan 이 거절되면 거절 사유를 반영해(source='거절 사유') 고친 계획서를 다시 submit_plan 한다.
   사례 질문은 다시 하지 않는다. 승인되면 짧게 끝낸다.

파일 쓰기, 할 일 목록, 하위 에이전트 같은 다른 도구는 쓰지 않는다. 모든 말은 한국어로 한다."""

# 일정·장부를 맡는 직원은 '공통 빈칸 세 가지'(위 ㄱ)ㄴ)ㄷ) 세 줄)만 그 일에 맞는 것으로 바꾼다(설계서 4절).
# 문자만 보내는 직원은 위 글 그대로다(30명 시험이 이 글의 결과라 글자 하나 안 바꾼다).
SCHEDULE_GAPS = """   ㄱ) 같은 시간대 최대 수용 건수 또는 일정 간격 기준.
   ㄴ) 휴무일·마감 시각 예외를 허용하는지.
   ㄷ) 일정 변경·취소 때 사장님 승인이 필요한 기준."""
LEDGER_GAPS = """   ㄱ) 사장님 승인이 꼭 필요한 매입·환불 금액 기준.
   ㄴ) 매출 기록 시점(선금 입금 때인지, 전액 입금·제공 완료 때인지).
   ㄷ) 영수증·항목이 불분명하거나 중복일 때 처리 기준."""
_GAPS_START = SYSTEM_PROMPT.index("   ㄱ)")
_GAPS_END = SYSTEM_PROMPT.index("\n", SYSTEM_PROMPT.index("   ㄷ)"))


def system_prompt_for(owner: Owner) -> str:
    """이 직원의 계획서 프롬프트. 일정 직원이면 일정 빈칸, 장부 직원이면 장부 빈칸. 둘 다 가졌으면 일정 빈칸을 쓴다."""
    caps = owner.capabilities
    gaps = SCHEDULE_GAPS if "record_schedule" in caps else LEDGER_GAPS if "record_ledger" in caps else None
    if gaps is None:
        return SYSTEM_PROMPT
    return SYSTEM_PROMPT[:_GAPS_START] + gaps + SYSTEM_PROMPT[_GAPS_END:]


@dataclass
class PlanSession:
    """한 번의 `plan` 실행 동안 코드가 들고 있는 사실들. 도구들이 이걸 보고 순서를 검사한다."""

    owner: Owner
    store: PlanStore
    procedure_hash: str = ""  # read_procedure 때 읽은 문장의 지문
    procedure_read: bool = False
    case_answers: list[dict[str, str]] = field(default_factory=list)
    approved_version: int | None = None
    events: list[str] = field(default_factory=list)  # 화면/테스트용 기록

    def readiness_problems(self) -> list[str]:
        """계획서를 사장님께 보여주기 전에 지켜졌어야 할 순서. 어기면 코드가 돌려보낸다."""
        problems = []
        if not self.procedure_read:
            problems.append("read_procedure 로 사장님 문장을 먼저 읽어야 한다")
        if not self.case_answers:
            problems.append(f"ask_owner_cases 로 사례 {CASE_MIN}~{CASE_MAX}개를 먼저 물어야 한다")
        return problems


def make_tools(session: PlanSession) -> list:
    """도구 4개를 만든다. session을 붙잡아 두려고 함수 안에서 정의한다(클로저)."""

    @tool
    def read_procedure() -> str:
        """사장님이 말로 쓴 업무 절차 원문을 읽는다 (읽기 전용). 가장 먼저 부른다."""
        text, store, session.procedure_hash = session.owner.snapshot()  # 읽은 글과 지문을 한 번에
        session.procedure_read = True
        session.events.append("read_procedure")
        out = f"[{session.owner.name}의 업무 절차]\n{text}"
        if store:
            out += f"\n\n[가게 자료 (사장님이 준 원문)]\n{store}"
        return out

    @tool
    def read_approved_plan() -> str:
        """이전에 사장님이 승인한 계획서를 읽는다 (읽기 전용). 없으면 '없음'."""
        latest = session.store.latest_approved()
        session.events.append("read_approved_plan")
        if latest is None:
            return "없음"
        return json.dumps(
            {"version": latest["version"], "plan": latest["plan"]}, ensure_ascii=False
        )

    @tool
    def ask_owner_cases(draft: Plan, cases: list[Case]) -> str:
        """계획서 초안을 보여주고, 문장·가게 자료만으론 답이 안 나오는 사례 3~6개를 사장님께 묻는다.
        사장님이 답할 때까지 멈춘다. 답을 받아 돌려준다."""
        if not session.procedure_read:
            return "거부: read_procedure 를 먼저 불러라."
        if session.case_answers:
            return "거부: 사례 질문은 이미 했다. 받은 답을 반영해 submit_plan 하라."
        if not CASE_MIN <= len(cases) <= CASE_MAX:
            return f"거부: 사례는 {CASE_MIN}~{CASE_MAX}개여야 한다(지금 {len(cases)}개). 다시 불러라."
        # 여기서 그래프가 멈춘다. CLI가 사장님 답(문자열 목록)을 넣어 resume 하면 그 값이 돌아온다.
        answers = interrupt(
            {
                "kind": "cases",
                "draft": draft.model_dump(),
                "cases": [c.model_dump() for c in cases],
            }
        )
        session.case_answers = [
            {"question": c.question, "answer": str(a)} for c, a in zip(cases, answers)
        ]
        session.events.append("ask_owner_cases")
        lines = [f"Q{i}. {qa['question']}\nA{i}. {qa['answer']}" for i, qa in enumerate(session.case_answers, 1)]
        return "사장님 답:\n" + "\n".join(lines)

    @tool
    def submit_plan(plan: Plan) -> str:
        """완성한 계획서를 사장님께 제출한다. 사장님이 승인해야만 실행(저장)된다."""
        # 이 함수 본문은 사장님이 '승인'했을 때만 실행된다 (interrupt_on 덕분).
        # 승인하는 사이 절차 문장이 바뀌었으면, 옛 문장 기준 계획서이므로 저장하지 않는다.
        now = session.owner.current_hash()
        if now != session.procedure_hash:
            return "거부: 사장님 문장이 그사이 바뀌었다. read_procedure 부터 다시 하라."
        version = session.store.save(
            plan.model_dump(),
            status="approved",
            procedure_hash=now,
            case_answers=session.case_answers,
        )
        session.approved_version = version
        session.events.append(f"approved:v{version}")
        return f"{version}안 승인·저장 완료. 더 할 일 없음."

    return [read_procedure, read_approved_plan, ask_owner_cases, submit_plan]


def build_plan_agent(model: BaseChatModel, session: PlanSession):
    """deepagents 에이전트를 만든다. submit_plan 은 승인/거절 두 답만 허용한다."""
    return create_deep_agent(
        model=model,
        tools=make_tools(session),
        system_prompt=system_prompt_for(session.owner),
        interrupt_on={"submit_plan": {"allowed_decisions": ["approve", "reject"]}},
        checkpointer=InMemorySaver(),
        name="flow-sentinel-plan",
    )


CANCEL_LINE = "사장님이 계획서 만들기를 취소했어요"


class PlanCancelled(Exception):
    """사장님이 계획서 만들기를 그만뒀다는 신호. 사장님 역할(화면)이 사례 질문·계획서 승인 자리에서 올린다.
    run_plan 이 받아서 만들던 안을 승인본으로 만들지 않고 끝낸다."""


class Reviewer(Protocol):
    """사장님 역할. 화면에서 직접 답하거나(대화형), --answers 파일에서 꺼내 답한다.
    그만두려면 둘 중 어디서든 PlanCancelled 를 올린다(지금은 화면만 쓴다)."""

    def answer_cases(self, draft: dict, cases: list[dict]) -> list[str]: ...

    def review_plan(self, plan: dict) -> tuple[str, str]: ...  # ("approve"|"reject", 사유)


@dataclass
class PlanResult:
    approved_version: int | None
    rejected_versions: list[int]
    thread_id: str
    cancelled: bool = False  # 사장님이 중간에 취소했나


def run_plan(
    owner: Owner,
    store: PlanStore,
    model: BaseChatModel,
    reviewer: Reviewer,
    *,
    say: Callable[[str], None] = print,
) -> PlanResult:
    """에이전트를 돌리고, 멈출 때마다 사장님(reviewer)에게 물어 이어서 돌린다."""
    session = PlanSession(owner=owner, store=store)
    agent = build_plan_agent(model, session)
    thread_id = f"plan-{owner.id}-{uuid.uuid4().hex[:8]}"
    # LangSmith 에서 이 이름·태그로 찾는다. thread_id 가 같으면 멈추기 전·후 기록이 한 건으로 묶인다.
    config: dict[str, Any] = {
        "configurable": {"thread_id": thread_id},
        "run_name": f"plan:{owner.id}",
        "tags": ["plan", owner.id],
        "metadata": {"owner": owner.id, "procedure_hash": owner.current_hash()},
        "recursion_limit": 80,
    }

    previous = store.latest_approved()
    kickoff = f"'{owner.name}'의 업무 절차로 계획서를 만들어줘."
    if previous:
        kickoff += f" 이전 승인본({previous['version']}안)이 있으니 read_approved_plan 으로 보고, 바뀐 문장을 반영해."

    rejected: list[int] = []
    try:
        _review_loop(agent, config, kickoff, session, store, reviewer, rejected, say)
    except PlanCancelled:
        # 멈춰 있던 그래프는 이어 돌리지 않고 버린다. submit_plan 이 안 돌았으니 승인본은 생기지 않는다.
        say(f"\n[{CANCEL_LINE}]")
        return PlanResult(approved_version=None, rejected_versions=rejected, thread_id=thread_id, cancelled=True)

    return PlanResult(
        approved_version=session.approved_version,
        rejected_versions=rejected,
        thread_id=thread_id,
    )


def _review_loop(agent, config: dict[str, Any], kickoff: str, session: PlanSession, store: PlanStore,
                 reviewer: Reviewer, rejected: list[int], say: Callable[[str], None]) -> None:
    """에이전트가 멈출 때마다 사장님께 묻고 이어 돌린다. 사장님이 취소하면 PlanCancelled 가 그대로 올라간다."""
    reviews = 0
    result = agent.invoke({"messages": [{"role": "user", "content": kickoff}]}, config, version="v2")

    while result.interrupts:
        resumes: dict[str, Any] = {}
        for intr in result.interrupts:
            value = intr.value
            if isinstance(value, dict) and value.get("kind") == "cases":
                say("\n[사례 질문] 계획서 초안을 보시고 아래 사례에 답해 주세요.")
                resumes[intr.id] = reviewer.answer_cases(value["draft"], value["cases"])
                continue

            # deepagents 승인 대기: action_requests 마다 decisions 를 하나씩, 같은 순서로 낸다.
            decisions = []
            for req in value["action_requests"]:
                if req["name"] != "submit_plan":
                    decisions.append({"type": "reject", "message": "이 도구는 쓰지 않는다."})
                    continue
                problems = session.readiness_problems()
                if problems:
                    # 순서를 어긴 제출은 사장님께 보여주지도 않고 코드가 돌려보낸다(버전도 안 매김).
                    msg = "코드 거부: " + "; ".join(problems)
                    say(f"\n[{msg}]")
                    decisions.append({"type": "reject", "message": msg})
                    continue
                reviews += 1
                if reviews > MAX_REVIEWS:
                    decisions.append({"type": "reject", "message": "검토 횟수 초과. 여기서 멈춘다."})
                    continue
                plan = req["args"]["plan"]
                try:
                    decision, reason = reviewer.review_plan(plan)
                except PlanCancelled:
                    # 보여준 안은 '거절'로 남긴다(사유 칸에 취소). 승인본은 절대 안 된다.
                    v = store.save(plan, status="rejected", procedure_hash=session.procedure_hash,
                                   case_answers=session.case_answers, reason=CANCEL_LINE)
                    rejected.append(v)
                    raise
                if decision == "approve":
                    decisions.append({"type": "approve"})
                else:
                    reason = reason or "사유 없음"
                    v = store.save(
                        plan,
                        status="rejected",
                        procedure_hash=session.procedure_hash,
                        case_answers=session.case_answers,
                        reason=reason,
                    )
                    rejected.append(v)
                    say(f"\n[{v}안 거절, 사유 저장: {reason}]")
                    decisions.append({"type": "reject", "message": f"사장님 거절 사유: {reason}"})
            resumes[intr.id] = {"decisions": decisions}

        if reviews > MAX_REVIEWS:
            say("\n[거절이 너무 많아 멈췄어요. 문장을 고치고 다시 실행해 주세요.]")
            break
        # 멈춘 곳이 하나면 값만, 여러 개면 {interrupt id: 값} 으로 넘긴다.
        resume = next(iter(resumes.values())) if len(resumes) == 1 else resumes
        result = agent.invoke(Command(resume=resume), config, version="v2")


def draft_cases(owner: Owner, store: PlanStore, model: BaseChatModel, *, max_turns: int = 4) -> dict | None:
    """평가용: 계획서 에이전트가 사장님께 묻는 사례 질문(초안 포함)까지만 돌리고 멈춘다.
    사장님 답·승인은 하지 않는다. 질문을 못 만들고 끝나면 None."""
    session = PlanSession(owner=owner, store=store)
    agent = build_plan_agent(model, session)
    config: dict[str, Any] = {
        "configurable": {"thread_id": f"plan-cases-{owner.id}-{uuid.uuid4().hex[:8]}"},
        "run_name": f"plan-cases:{owner.id}",
        "tags": ["eval", "plan", owner.id],
        "metadata": {"owner": owner.id, "procedure_hash": owner.current_hash()},
        "recursion_limit": 40,
    }
    kickoff = f"'{owner.name}'의 업무 절차로 계획서를 만들어줘."
    result = agent.invoke({"messages": [{"role": "user", "content": kickoff}]}, config, version="v2")
    for _ in range(max_turns):
        if not result.interrupts:
            return None
        resumes: dict[str, Any] = {}
        for intr in result.interrupts:
            if isinstance(intr.value, dict) and intr.value.get("kind") == "cases":
                return intr.value
            # 사례 질문 전에 계획서부터 내면 run_plan 과 똑같이 코드가 돌려보낸다
            msg = "코드 거부: " + "; ".join(session.readiness_problems() or ["사례 질문을 먼저 해야 한다"])
            resumes[intr.id] = {"decisions": [{"type": "reject", "message": msg} for _ in intr.value["action_requests"]]}
        resume = next(iter(resumes.values())) if len(resumes) == 1 else resumes
        result = agent.invoke(Command(resume=resume), config, version="v2")
    return None
