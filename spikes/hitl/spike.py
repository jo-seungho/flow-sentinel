# deepagents 승인 대기(HITL) 실험: 도구 호출, 멈춤, 승인/고침/거절/취소 후 재개를 확인한다
import os
import sys
import uuid
from pathlib import Path

from dotenv import load_dotenv

# 저장소 루트의 .env 를 읽는다 (키 값은 출력하지 않는다)
load_dotenv(Path(__file__).resolve().parents[2] / ".env")

from deepagents import create_deep_agent  # noqa: E402
from langchain_anthropic import ChatAnthropic  # noqa: E402
from langchain_core.tools import tool  # noqa: E402
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from langgraph.types import Command  # noqa: E402

MODEL = os.getenv("SPIKE_MODEL", "claude-sonnet-5-5")
SENT: list[dict] = []  # send_reply 가 실제로 실행됐는지 확인하는 기록


@tool
def lookup_price(item: str) -> str:
    """품목 단가를 조회한다 (읽기 전용)."""
    prices = {"장미 꽃다발": 120000, "꽃바구니": 50000}
    return f"{item}: {prices.get(item, '없음')}원"


@tool
def send_reply(customer: str, text: str) -> str:
    """고객에게 답장을 보낸다 (외부 행동, 승인 필요)."""
    SENT.append({"customer": customer, "text": text})
    return f"보냄(모의): {customer}"


def build_agent():
    return create_deep_agent(
        model=ChatAnthropic(model=MODEL),
        tools=[lookup_price, send_reply],
        system_prompt=(
            "너는 가게 보조다. 가격은 반드시 lookup_price로 조회하고, "
            "고객 답장은 send_reply로 보낸다. 답장이 거절되면 다시 보내지 말고 끝낸다."
        ),
        interrupt_on={"send_reply": {"allowed_decisions": ["approve", "edit", "reject"]}},
        checkpointer=InMemorySaver(),
    )


ASK = "고객 김민지가 장미 꽃다발 가격을 물었어. 가격 조회해서 답장 보내줘."


def tool_calls(messages):
    return [tc["name"] for m in messages for tc in (getattr(m, "tool_calls", None) or [])]


def run(scenario: str):
    agent = build_agent()
    SENT.clear()
    config = {
        "configurable": {"thread_id": f"{scenario}-{uuid.uuid4().hex[:6]}"},
        "run_name": f"hitl-spike:{scenario}",
        "tags": ["hitl-spike", scenario],
    }
    print(f"\n=== {scenario} ===")
    r = agent.invoke({"messages": [{"role": "user", "content": ASK}]}, config, version="v2")
    print("1차 호출 도구:", tool_calls(r.value["messages"]))
    if not r.interrupts:
        print("멈추지 않음! SENT =", SENT)
        return
    req = r.interrupts[0].value["action_requests"][0]
    print("멈춤:", req["name"], "| 보낸 횟수(승인 전):", len(SENT))

    if scenario == "cancel-noresume":
        # 재개하지 않는다: 그래프는 멈춘 상태로 남는다
        snap = agent.get_state(config)
        print("재개 안 함 -> 다음 노드:", snap.next, "| 남은 interrupt:", len(snap.interrupts), "| SENT:", len(SENT))
        return

    decision = {
        "approve": {"type": "approve"},
        "edit": {"type": "edit", "edited_action": {
            "name": "send_reply",
            "args": {**req["args"], "text": "[사장님 수정] 장미 꽃다발은 12만 원입니다."},
        }},
        "reject": {"type": "reject", "message": "단골이라 이번엔 다르게 할게. 보내지 마."},
        "cancel-reject": {"type": "reject", "message": "이 건은 취소됐어. 아무 행동도 하지 말고 끝내."},
    }[scenario]
    r2 = agent.invoke(Command(resume={"decisions": [decision]}), config, version="v2")
    msgs = r2.value["messages"]
    print("재개 후 남은 interrupt:", len(r2.interrupts))
    print("재개 후 도구 호출(전체):", tool_calls(msgs))
    print("SENT:", SENT)
    print("마지막 답:", str(msgs[-1].content)[:200])


if __name__ == "__main__":
    for s in sys.argv[1:] or ["approve", "edit", "reject", "cancel-reject", "cancel-noresume"]:
        run(s)
