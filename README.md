# flow-sentinel

**팀 내말대로** · 2026 LangChain Personal Agent Hackathon 출품작

직원 없는 사장님에게, 말로 만드는 부서. 사장님이 자기 일을 몇 문장으로 적으면 AI가 계획서를 만들고,
사장님이 승인한 계획서대로만 움직인다. 목표는 [`plan/GOAL.md`](plan/GOAL.md), 구현 계획은 [`plan/PLAN.md`](plan/PLAN.md).

> 지금 단계: 3단계 (이벤트 재생 `run` + 사장님 승인 화면). 명령은 `plan`·`run`·`status`·`reset`.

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

# 고객 메시지 재생: 보낼 문자마다 승인 화면이 뜨고 터미널에서 답한다 (plan 으로 계획서 승인이 먼저)
uv run flow-sentinel run --owner flower

# 사람 없이 끝까지 재생 (재현용, 사장님 답은 파일대로)
uv run flow-sentinel run --owner flower --answers data/owners/flower/answers.run.json

# 영상용: 다른 건 파일대로, F4 만 직접 누른다
uv run flow-sentinel run --owner flower --answers data/owners/flower/answers.run.json --ask F4

# 계획서 버전과 낡음(stale) 여부, 처리한 이벤트·판례 수 보기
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

### `run` 이 하는 일

1. `data/owners/<가게>/events/` 의 고객 메시지를 파일 이름 순서대로 하나씩 넣는다. 메시지마다 판단 AI(Deep Agent)가
   계획서·이력·판례를 읽고 **처리 / 침묵 / 물음 / 승인 요청** 중 하나를 기록한다.
2. AI가 고객에게 문자를 보내려 하면 거기서 멈춘다. 코드 가드레일(숫자 대조, 계약 지문, 중복 발송, 취소된 건)에
   걸리는 초안은 사장님께 보여주지도 않고 돌려보낸다. 통과한 초안만 **승인 화면**에 뜬다.
3. 승인 화면에서 사장님이 고른다.

   | 키 | 답 | 무슨 일이 생기나 |
   |---|---|---|
   | `y` | 승인 | 보낸다(모의 발송, `state/<가게>/outbox.jsonl`) |
   | `n` | 거절 | 안 보낸다. 사유가 판례(`state/<가게>/precedents.json`)로 남고, 그 메시지에선 다시 보내지 못한다 |
   | `c` | 취소 | 안 보낸다. 건을 '취소'로 닫고(코드가 기록) 사유를 판례로 남긴다. 같은 요청이 다시 오면 침묵 |

4. 다음 메시지부터 AI는 판례를 읽는다. 같은 고객 판례가 있는데 안 읽고 판단하면 코드가 거부한다.
   판례가 계획서와 다르면 AI는 스스로 고르지 않고 '물음'으로 남긴다.
5. '물음'은 화면에 "사장님께 물음: …" 으로 보이고 기록만 된다. 그 자리에서 답을 받지는 않는다.

이미 처리한 메시지는 다시 돌려도 건너뛴다. `--until F4` 를 주면 F4 까지만 돌고 멈추고, 다시 `run` 하면 이어서 돈다.
처음부터 다시 하려면 `reset` 후 `plan` 부터.

**`answers.run.json`** 은 이벤트 번호별 사장님 답이다. `approve` / `reject` / `cancel`, 거절·취소엔 `message`(사유).
파일에 답이 없는 발송은 보내지 않고 '보류'로 기록한다(사람이 판정한 게 아니라 판례는 안 남긴다). AI는 이 파일을 못 본다.

### LangSmith 에서 보기

smith.langchain.com → Tracing Projects → `flow-sentinel` → 실행 이름 `plan:flower` / `plan:academy`,
이벤트 재생은 `run:flower:F4` 처럼 `run:<가게>:<이벤트 번호>`.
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
| | 2단계: `judge_agent.py`(이벤트 판단 에이전트와 도구), `calc.py`(금액·환불액·시간 계산), `numbers.py`(한국어 숫자 뽑기), `linking.py`(중복·정정 연결), `guardrails.py`(가드레일), `history.py`(이력·판례) |
| | 3단계: `runner.py`(이벤트 재생, 승인 화면, 거절·취소 기록) |
| `data/owners/` | 두 사장님 예제 데이터 ([설명](data/README.md)) |
| `tests/` | LLM 없이 도는 테스트 |
| `spikes/hitl/` | 승인 대기 동작을 확인한 실험 (제품 코드 아님) |
| `plan/` | 목표·계획 문서 |
