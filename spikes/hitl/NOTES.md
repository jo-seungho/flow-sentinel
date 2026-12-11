# HITL 실험 결과 (2026-12-11)

deepagents 승인 대기가 PLAN 대로 동작하는지 장난감 도구 2개로 확인한 기록이다. 제품 코드가 아니다.

## 결론

네 가지 모두 성공했다.

| 확인 항목 | 결과 | 근거 |
|---|---|---|
| 1. Anthropic 모델로 도구 호출 | 성공 | 모든 시나리오에서 `lookup_price` → `send_reply` 순서로 호출 |
| 2. `send_reply` 전 승인 대기 | 성공 | 멈춘 시점에 `SENT` 0건, interrupt 1개 |
| 3. 승인·고침·거절·취소 후 재개/중단 | 성공 | 아래 표 |
| 4. LangSmith trace | 성공 | `flow-sentinel` 프로젝트에 `hitl-spike:*` 실행 기록 |

| 시나리오 | 사람의 답 | 결과 |
|---|---|---|
| approve | `{"type": "approve"}` | 1번 보냄, 정상 종료 |
| edit | `{"type": "edit", "edited_action": {...}}` | 사장님이 고친 문장으로 1번 보냄 |
| reject | `{"type": "reject", "message": "보내지 마"}` | 안 보냄, 다시 보내려 하지 않고 종료 |
| cancel-reject | `reject` + "이 건은 취소됐어, 끝내" | 안 보냄, 종료 |
| cancel-noresume | 재개하지 않음 | 안 보냄, 그래프는 `after_model` 에서 멈춘 채 남음 |

## 취소는 어떻게 하나

deepagents 에 "취소" 답은 없다. 두 방법 다 동작했다.

- **거절 + 취소 사유** (`cancel-reject`): 대화가 깔끔하게 끝나고 trace 에 사유가 남는다. **추천.**
- **재개 안 함** (`cancel-noresume`): 그 thread 는 영원히 멈춘 상태로 남는다. 같은 thread_id 로 다시 부르면 꼬일 수 있다.

추천 방식: 취소는 `reject` 로 재개하고, "건 종료"는 LLM 말에 맡기지 말고 코드가 `history.json` 에 직접 적는다. 같은 건이 다시 오면 그 기록을 보고 침묵한다.

## PR1 이 그대로 쓸 최소 패턴

```python
agent = create_deep_agent(
    model=ChatAnthropic(model="claude-sonnet-5-5"),  # temperature 넣지 말 것
    tools=[lookup_price, send_reply],
    interrupt_on={"send_reply": {"allowed_decisions": ["approve", "edit", "reject"]}},
    checkpointer=InMemorySaver(),
)
config = {"configurable": {"thread_id": "건-번호"}, "run_name": "...", "tags": [...]}
r = agent.invoke({"messages": [...]}, config, version="v2")
if r.interrupts:
    req = r.interrupts[0].value["action_requests"][0]   # name, args
    r = agent.invoke(Command(resume={"decisions": [{"type": "approve"}]}), config, version="v2")
```

전체 코드는 `spike.py`.

## 버전 (uv 로 설치, 2026-12-11)

Python 3.12.16, deepagents 0.7.49, langchain 1.6.0, langchain-anthropic 1.9.0, langgraph 1.3.2, langsmith 0.16.12, 모델 `claude-sonnet-5-5`.

## 막힌 곳과 우회법

- **uv 가 파이썬을 못 깖** (`Missing expected target directory for Python minor version link`). 데스크톱 앱 안에서는 `%APPDATA%` 에 만든 폴더가 앱 전용으로 갈라지는 탓으로 보인다(추정). `UV_PYTHON_INSTALL_DIR` 를 `spikes/hitl/.uv-python` 으로 바꾸니 됐다. 이 폴더는 `.gitignore` 에 넣었다. 자기 터미널에서 직접 돌리면 필요 없을 수 있다(미확인).
- **`uv init` 이 3.15 를 받으려 함**: `uv python pin 3.12` 로 고정(`.python-version`).
- **`claude-sonnet-5-5` 는 `temperature` 지정 불가**: 넣으면 ValueError. 기본값으로 둔다.
- `pyproject.toml` 의 `requires-python = ">=3.12"` 는 실험용 값이다. PLAN 은 3.11+.

## LangSmith 에서 trace 보는 곳

smith.langchain.com → Tracing Projects → `flow-sentinel`. 실행 이름 `hitl-spike:approve` 처럼 보인다. 승인 하나에 실행 기록이 **2개**(멈추기 전, 재개 후)로 나뉘어 남는다. 같은 `thread_id` 라서 프로젝트의 Threads 탭에서 한 건으로 묶어 볼 수 있다(화면은 미확인).

## 아직 안 본 것

- `InMemorySaver` 는 프로그램이 끝나면 사라진다. `run` 이 한 번 실행 안에서 `--answers` 로 바로 답하면 충분하다. 승인을 다음 실행으로 미루려면 `SqliteSaver` 가 필요하다(미시험).
- langsmith 0.16 의 `Client.list_runs()` 는 2027-02-15 에 없어진다는 경고가 나온다. PR4 평가 코드에서 `client.runs.query()` 로 쓸 것.

## 다시 돌리는 법

```powershell
cd D:\projects\flow-sentinel\spikes\hitl
$env:UV_PYTHON_INSTALL_DIR = "D:\projects\flow-sentinel\spikes\hitl\.uv-python"
$env:PYTHONIOENCODING = "utf-8"
uv run python spike.py            # 다섯 시나리오 전부
uv run python spike.py reject     # 하나만
```
