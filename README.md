# flow-sentinel

**팀 내말대로** · 2026 LangChain Personal Agent Hackathon 출품작

직원 없는 사장님에게, 말로 만드는 부서. 사장님이 자기 일을 몇 문장으로 적으면 AI가 계획서를 만들고,
사장님이 승인한 계획서대로만 움직인다. 목표는 [`plan/GOAL.md`](plan/GOAL.md), 구현 계획은 [`plan/PLAN.md`](plan/PLAN.md).

> 지금 단계: PR2 (이벤트 판단 도구 + 가드레일). 명령은 아직 `plan`·`status`·`reset` 뿐이고, 이벤트를 순서대로 재생하는 `run` 은 PR3에서 붙는다. PR2 기능은 지금 테스트(`uv run pytest`)로만 돌아간다.

## 설치

1. [uv](https://docs.astral.sh/uv/getting-started/installation/) 를 설치한다. (파이썬 버전·가상환경을 알아서 맞춰준다)
2. 저장소 루트에서 의존성을 설치한다.
   ```bash
   uv sync
   ```
   Python 3.12 를 받아 `.venv/` 에 설치한다. 윈도우 Claude 데스크톱 앱 안에서 `uv` 가 파이썬 설치에 실패하면,
   먼저 `$env:UV_PYTHON_INSTALL_DIR = "$PWD\.uv-python"` 를 실행하고 다시 한다.
3. 키를 넣는다. `.env.example` 을 `.env` 로 복사하고 값을 채운다. `.env` 는 git 에 올라가지 않는다.
   - `ANTHROPIC_API_KEY`: 꼭 필요.
   - `LANGSMITH_API_KEY`: 있으면 실행 과정이 LangSmith 에 trace 로 남는다. 없으면 trace 만 빠지고 그대로 돈다.

## 실행

```bash
# 꽃집 사장님 계획서 만들기 (터미널에서 직접 답한다)
uv run flow-sentinel plan --owner flower

# 사람 없이 끝까지 돌리기 (재현용, 가짜 사장님이 답함)
uv run flow-sentinel plan --owner academy --answers data/owners/academy/answers.plan.json

# 계획서 버전과 낡음(stale) 여부 보기
uv run flow-sentinel status

# 실행 기록(state/) 지우고 처음부터
uv run flow-sentinel reset
```

**`--answers` 는 어떻게 답하나.** AI는 사례 질문을 매번 새로 만든다. 그래서 답 파일에는 질문별 답이 아니라
사장님 머릿속 메모(`owner_memo`)를 적는다. 질문이 오면 가짜 사장님(Claude 호출 한 번, 기본 `claude-sonnet-5-5`,
`FLOW_SENTINEL_OWNER_MODEL` 로 변경)이 메모에서 맞는 답을 근거 메모 번호와 함께 답하고, 근거 번호가 없으면 코드가 "정해둔 게 없어"로 바꾼다.
가짜 사장님은 사람 역할 대역일 뿐 에이전트가 아니다. 승인/거절(`reviews`)은 파일 순서대로 쓴다.

윈도우 터미널에서 한글이 깨지면 `$env:PYTHONIOENCODING = "utf-8"` 를 먼저 실행한다.

### `plan` 이 하는 일

1. AI(Deep Agent)가 `data/owners/<가게>/procedure.md` 의 사장님 문장을 읽는다.
2. 계획서 초안을 만들고, 문장만으로는 답이 안 나오는 **함정 사례 3개**를 묻는다. 사장님이 답한다.
3. 답을 반영한 계획서를 제출한다. 사장님이 **승인**하면 저장, **거절**하면 사유를 반영해 고친 안을 다시 낸다.
4. 계획서는 `state/<가게>/plans/v1.json`, `v2.json` … 으로 남는다(거절본 포함). 승인본에는 사장님 문장의 지문(절차 해시)이 같이 저장된다.
5. 나중에 `procedure.md` 문장을 고치면 지문이 달라져 `status` 에 "stale"로 뜬다. `plan` 을 다시 돌리면 된다.

순서는 코드가 지킨다. 사례 질문 없이 제출하거나 사례가 3개가 아니면 사장님께 보여주지도 않고 돌려보낸다.
승인하는 사이 사장님 문장이 바뀌면 저장하지 않는다.

### LangSmith 에서 보기

smith.langchain.com → Tracing Projects → `flow-sentinel` → 실행 이름 `plan:flower` / `plan:academy`.
사람 답을 기다릴 때마다 기록이 나뉘어 남고, 같은 thread 로 묶인다.

## 테스트

Claude 를 부르지 않는다(키·네트워크 불필요). 대본대로 도구를 부르는 가짜 모델로 진짜 deepagents 흐름(멈춤·재개)을 돌린다.

```bash
uv run pytest
```

## 폴더

| 위치 | 내용 |
|---|---|
| `src/flow_sentinel/` | 코드. `plan_agent.py`(계획서 에이전트), `storage.py`(버전·해시), `review.py`(사장님 답 받기), `cli.py` |
| | PR2: `judge_agent.py`(이벤트 판단 에이전트와 도구), `calc.py`(금액·환불액·시간 계산), `numbers.py`(한국어 숫자 뽑기), `linking.py`(중복·정정 연결), `guardrails.py`(가드레일 5종), `history.py`(이력·판례) |
| `data/owners/` | 두 사장님 예제 데이터 ([설명](data/README.md)) |
| `tests/` | LLM 없이 도는 테스트 |
| `spikes/hitl/` | 승인 대기 동작을 확인한 실험 (제품 코드 아님) |
| `plan/` | 목표·계획 문서 |
