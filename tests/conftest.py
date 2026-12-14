"""테스트 공용 도구. 진짜 Claude 대신 '대본대로 도구를 부르는 가짜 모델'을 쓴다 (키·네트워크 불필요)."""

import json
from pathlib import Path

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage


class ScriptedModel(GenericFakeChatModel):
    """미리 적은 AIMessage 를 순서대로 내놓는 가짜 Claude. 도구 목록은 무시한다."""

    def bind_tools(self, tools, **kwargs):
        return self


def call(name, args, i):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call-{i}"}])


def scripted(*messages):
    return ScriptedModel(messages=iter(messages))


PLAN_V1 = {
    "summary": "꽃 주문 문의에 견적을 보낸다.",
    "clauses": [
        {"id": "C1", "when": "주문 문의", "then": "재고 보고 견적", "owner_approval": False, "source": "문장"},
        {"id": "C2", "when": "10만 원 초과", "then": "선금 50%", "owner_approval": False, "source": "문장"},
    ],
    "open_questions": [],
}
PLAN_V2 = {
    **PLAN_V1,
    "clauses": PLAN_V1["clauses"][:1]
    + [{"id": "C2", "when": "10만 원 초과", "then": "선금 50%", "owner_approval": True, "source": "거절 사유"}],
}
CASES = [{"question": f"사례 {i}?", "why": "문장에 없음"} for i in (1, 2, 3)]


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    d = tmp_path / "data" / "owners" / "flower"
    d.mkdir(parents=True)
    (d / "owner.json").write_text(json.dumps({"name": "꽃집 사장님"}), encoding="utf-8")
    (d / "procedure.md").write_text("<!-- 메모 -->\n10만 원 넘으면 선금 50%.\n", encoding="utf-8")
    return tmp_path / "data"


@pytest.fixture(autouse=True)
def _old_scripts_without_table(monkeypatch):
    """판단표(check_requests) 전에 쓴 대본 테스트는 판단표 없이 돈다. 판단표 테스트는 이걸 다시 켠다."""
    from flow_sentinel import judge_agent
    monkeypatch.setattr(judge_agent, "REQUIRE_TABLE", False)
