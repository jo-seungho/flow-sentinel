# flow-sentinel

**팀 내말대로** · 2026 LangChain Personal Agent Hackathon 출품작

직원 없는 사장님에게, 말로 만드는 부서. 사장님이 자기 일을 몇 문장으로 적으면 AI가 계획서를 만들고,
사장님이 승인한 계획서대로만 움직인다. 목표는 [`plan/GOAL.md`](plan/GOAL.md), 구현 계획은 [`plan/PLAN.md`](plan/PLAN.md).

> 지금 단계: 4단계 (평가셋 `eval`, 제출용 trace `traces`, 재현 절차) + 판례를 규칙으로 올리기 + 시연용 웹 화면(`web`). 명령은 `plan`·`run`·`eval`·`traces`·`web`·`status`·`reset`.
> 공식 실행·재현 경로는 명령줄(`plan`·`run`)이다. 웹 화면은 같은 엔진 위에서 사장님 답을 버튼으로 받는 보기 화면이다.

## 처음부터 재현하기 (깨끗한 clone 기준)

```bash
git clone https://github.com/jo-seungho/flow-sentinel.git
cd flow-sentinel
uv sync                       # 파이썬 3.12 와 의존성 설치
uv run pytest                 # 키 없이 도는 테스트. 전부 통과해야 한다
cp .env.example .env          # ANTHROPIC_API_KEY 를 채운다 (LangSmith 키는 선택)
uv run flow-sentinel plan --owner flower  --answers data/owners/flower/answers.plan.json
uv run flow-sentinel run  --owner flower  --answers data/owners/flower/answers.run.json
# 꽃집 새 직원 둘은 주문 직원 다음에 이 순서로 (앞 직원이 남긴 인계 기록을 뒤 직원이 읽는다)
uv run flow-sentinel plan --owner flower_schedule --answers data/owners/flower_schedule/answers.plan.json
uv run flow-sentinel run  --owner flower_schedule --answers data/owners/flower_schedule/answers.run.json
uv run flow-sentinel plan --owner flower_ledger   --answers data/owners/flower_ledger/answers.plan.json
uv run flow-sentinel run  --owner flower_ledger   --answers data/owners/flower_ledger/answers.run.json
uv run flow-sentinel plan --owner academy --answers data/owners/academy/answers.plan.json
uv run flow-sentinel run  --owner academy --answers data/owners/academy/answers.run.json
uv run flow-sentinel eval     # 함정 메시지 19개 × 3회 판단 정확도
uv run flow-sentinel web      # (선택) 같은 과정을 브라우저 화면에서 버튼으로
```

윈도우 PowerShell 에서는 `cp` 대신 `Copy-Item .env.example .env`. 각 명령이 하는 일은 아래에 있다.
AI 답은 매번 조금씩 다르다. 그래서 문장·판단 이유는 실행마다 달라질 수 있고, 판단이 얼마나 일정한지는 `eval` 의 3회 일치율로 잰다.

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

# 평가: 함정 메시지 19개를 3번씩 판단시켜 정확도·일치율 재기 (LangSmith 키가 있으면 실험으로 올라감)
uv run flow-sentinel eval
uv run flow-sentinel eval --only T13,T14 --reps 1   # 몇 개만 빨리
uv run flow-sentinel eval --suite plan              # 계획서 사례 질문이 숨은 빈칸을 짚는지
uv run flow-sentinel eval --suite staff             # 꽃집 새 직원(일정·정산) 함정 입력 10개 (data/eval/staff_cases.json)

# 제출용: run 의 LangSmith 기록을 공개 링크로 만들고 traces/ 에 저장 (LangSmith 키 필요)
uv run flow-sentinel traces --owner flower --events F1,F2,F4,F5

# 계획서 버전과 낡음(stale) 여부, 처리한 이벤트·판례 수, 대상·목표·선호 보기
uv run flow-sentinel status

# 가게 매뉴얼: 승인된 계획서·판례·바뀐 기록을 알바에게 줄 문서 한 장(마크다운)으로 (AI 안 부름, 기록을 그대로 옮겨 적음)
uv run flow-sentinel manual --owner flower                      # 직원 한 명, 화면에 낸다
uv run flow-sentinel manual --shop flower --out 꽃집-매뉴얼.md    # 가게 직원 전부를 파일 하나로

# 직원 설정: 말투 메모(300자 이내)와 감사·후기 답장 켜기/끄기. 옵션 없이 부르면 지금 값만 보여 준다 (아래 "직원 설정")
uv run flow-sentinel settings --owner flower
uv run flow-sentinel settings --owner flower --tone "존댓말, 이모티콘은 ^^ 하나만, 짧게" --thanks-reply on

# 시연용 웹 화면: 계획서 만들기·메시지 받기·승인 카드를 브라우저에서 버튼으로 (아래 "웹 화면" 참고)
uv run flow-sentinel web
uv run flow-sentinel web --owner flower --port 8765 --no-open

# 실행 기록(state/) 지우고 처음부터
uv run flow-sentinel reset
# 가게 하나만: 그 가게 공유 기록(state/_shops/<가게>/)과 그 가게 직원 기록을 지운다. --owner <직원> 은 직원 기록만 지운다
uv run flow-sentinel reset --shop flower
```

**`--answers` 는 어떻게 답하나.** AI는 사례 질문을 매번 새로 만든다. 그래서 답 파일에는 질문별 답이 아니라
사장님 머릿속 메모(`owner_memo`)를 적는다. 질문이 오면 가짜 사장님(Claude 호출 한 번, 기본 `claude-sonnet-5-5`,
`FLOW_SENTINEL_OWNER_MODEL` 로 변경)이 메모에서 맞는 답을 근거 메모 번호와 함께 답하고, 근거 번호가 없으면 코드가 "정해둔 게 없어"로 바꾼다.
가짜 사장님은 사람 역할 대역일 뿐 에이전트가 아니다. 승인/거절(`reviews`)은 파일 순서대로 쓴다.

윈도우 터미널에서 한글이 깨지면 `$env:PYTHONIOENCODING = "utf-8"` 를 먼저 실행한다.

### `plan` 이 하는 일

1. AI(Deep Agent)가 `data/owners/<가게>/procedure.md` 의 사장님 문장과, 있으면 `store.md` 의 가게 자료(가격표·영업시간 원문)를 읽는다.
2. 계획서 초안을 만들고, 문장·가게 자료만으로는 답이 안 나오는 **사례 3~6개**를 묻는다. 취소·환불 기준, 예약을 누가 확정하나, 가격을 어디까지 안내하나 중 답이 없는 것을 먼저 묻고, 가게별 함정 사례 3개를 더한다. 사장님이 답한다.
3. 답을 반영한 계획서를 제출한다. 사장님이 **승인**하면 저장, **거절**하면 사유를 반영해 고친 안을 다시 낸다.
4. 계획서는 `state/<가게>/plans/v1.json`, `v2.json` … 으로 남는다(거절본 포함). 승인본에는 사장님 문장의 지문(절차 해시)이 같이 저장된다.
5. 나중에 `procedure.md` 문장이나 `store.md` 가게 자료를 고치면 지문이 달라져 `status` 에 "stale"로 뜬다. `plan` 을 다시 돌리면 된다.

순서는 코드가 지킨다. 사례 질문 없이 제출하거나 사례가 3~6개가 아니면 사장님께 보여주지도 않고 돌려보낸다.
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

   거절·취소를 누르면 바로 이어서 **"이번 판례를 규칙으로 반영해서 새 계획서를 만들까요?"** 를 묻는다. 아래 "판례를 규칙으로" 참고.
4. 다음 메시지부터 AI는 판례를 읽는다. 같은 고객 판례가 있는데 안 읽고 판단하면 코드가 거부한다.
   판례가 계획서와 다르면 AI는 스스로 고르지 않고 '물음'으로 남긴다.
5. '물음'은 "AI가 여쭤봐요" 화면으로 뜬다(AI 물음, 근거 조항·판례). 사장님이 어떻게 할지 적으면 그 답이 판례(decision `답`)로 남아
   다음 메시지부터 근거가 되고, 거절·취소처럼 바로 "규칙으로 넣을까요?"로 이어진다. 그냥 Enter 면 기록만 남는다.
   답하면 AI가 그 답을 근거로 같은 문자를 한 번 더 판단해 답장 초안을 쓰고, 그 초안도 승인 화면을 거친다
   (답이 "답장하지 마"라는 뜻이면 침묵). 다시 판단해도 물음이면 더 묻지 않고 진행 예정에 남는다.

이미 처리한 메시지는 다시 돌려도 건너뛴다. `--until F4` 를 주면 F4 까지만 돌고 멈추고, 다시 `run` 하면 이어서 돈다.
처음부터 다시 하려면 `reset` 후 `plan` 부터.

**`answers.run.json`** 은 이벤트 번호별 사장님 답이다. `approve` / `reject` / `cancel`, 거절·취소엔 `message`(사유).
거절·취소엔 "규칙으로 넣을까요?" 답 `promote`(`true`/`false`, 없으면 아니요)를, `true` 면 새 계획서 안을 쓸지 `promote_review`(`approve`/`reject`, 없으면 보류)를 같이 적는다.
파일에 답이 없는 발송은 보내지 않고 '보류'로 기록한다(사람이 판정한 게 아니라 판례는 안 남긴다). AI는 이 파일을 못 본다.
AI가 '물음'으로 끝낸 메시지의 답은 `questions` 에 적는다(`answer`, 그리고 같은 방식의 `promote`·`promote_review`). 없으면 기록만 남는다.
사장님이 답한 뒤 AI가 이어 쓴 초안의 답은 그 칸의 `then` 에만 적는다(`approvals` 의 한 칸과 같은 모양). `approvals` 는 AI가 묻지 않고
바로 보내려 한 초안에만 쓴다. `then` 이 없으면 이어 쓴 초안은 보류다. 답 파일은 초안을 읽지 않으니, 초안이 그 답 판례를 근거로 대지
않았거나 끊긴 뒤 재개했는데 그때 받은 답이 파일의 `answer` 와 다르면 `then` 이 있어도 보류한다. AI가 어느 길로 갈지는 정해 줄 수 없어서 두 길을 다 적어 두되,
"반액 환불해줘"라고 답해 놓고 그대로 쓴 초안을 같은 말로 거절하는 기록이 생기지 않게 칸을 나눈다.

```json
"approvals": {
  "F6": [{"decision": "reject", "message": "확정 문자는 선금 들어온 거 내가 보고 보낼게.", "promote": true, "promote_review": "approve"}],
  "F4": [{"decision": "reject", "message": "수진 님은 단골이라 이번만 반액 환불해줘.", "promote": false}]
},
"questions": {
  "F4": {"answer": "수진 님은 단골이라 이번만 반액 환불해줘.", "promote": false, "then": [{"decision": "approve"}]}
}
```

판례의 적용 범위("어디까지 적용할까요?")는 거절·취소 칸이나 `questions` 칸에 `scope` 로 적을 수 있다(선택).
`{"kind": "once"}`(이번만) / `{"kind": "limited", "who": "customer" 또는 "everyone", "until": "YYYY-MM-DD", "this_week", "this_month" 또는 null}`(한정) /
`{"kind": "rule"}`(앞으로 계속, `promote: true` 와 같다). `this_week`·`this_month` 는 코드가 그 문자 받은 날로 그 주 일요일·그 달 말일로 바꾼다.
`lesson` 에는 AI가 쓴 '배운 것' 대신 남길 사장님 문장을 적는다(선택). `promote` 와 `scope.kind` 가 어긋나면(예: `promote: true` 인데 `once`) 시작 전에 멈춘다.
`scope`·`lesson` 이 없는 칸은 예전처럼 `promote` 로 "규칙으로 넣을까요?"에 답한다.
시연 답 파일은 `scope` 를 적어 두어서 판례가 생길 때마다 "어디까지 적용할까요?"가 보인다. 꽃집 F4 는 이번만,
F5(같은 단골이 또 당일 취소)는 수진 님만 · 기한 없이 계속(한정), F6 은 앞으로 계속(규칙으로). 학원 A2 는 모든 손님 · 이번 주까지(한정).

### 판례를 규칙으로

판례는 저절로 규칙이 되지 않는다. 사장님이 두 번 고른 것만 계획서가 된다.

1. 승인 화면에서 거절·취소하거나 AI 물음에 답해서 판례로 남은 직후 묻는다. `[y] 네, 앞으로도 이렇게 해요` / `[n] 아니요, 이번 한 번만이에요`.
   그 손님 그때 사정의 예외(이별·사고로 당일 취소를 받아준 일, "이번만 반액")는 아니요. 판례로만 남고, 같은 손님이 또 오면 AI가 판례를 근거로 대며 묻는다.
2. 네면 그 메시지 처리가 끝난 뒤 계획서 AI(Deep Agent)가 지금 계획서와 그 판례를 읽고 새 안을 낸다. 화면엔 **바뀐 조항만** 뜬다(`+ 새 조항`, `~ 바뀜 전/후`).
3. 사장님은 `[y] 이 안을 새 계획서로` / `[n] 지금 계획서 그대로` 중 고르기만 한다. 고치는 글은 안 쓴다.
4. 고르면 `state/<가게>/plans/vN.json` 새 버전(어느 판례에서 왔는지 `promoted_from`)으로 저장되고, 다음 메시지부터 그 계획서로 판단한다. 안 고른 안도 거절본으로 남는다.

코드가 막는 것: 조항 지우기, 출처 '판례' 표시 없이 조항 고치기, 바뀐 게 없는 안(이런 안은 사장님께 보여주지도 않는다).
사장님 문장이 바뀌어 계획서가 낡았으면 시작하지 않는다(`plan` 먼저). LangSmith 실행 이름은 `promote:<가게>:<판례 번호>`.

새 규칙에 "선금 반액 환불"처럼 비율이 들어가면, AI는 금액을 머리로 계산하지 않고 `calc_share`(이미 코드가 계산한 금액 × 조항의 비율) 도구로 낸다.
예: 선금 54,000원(`calc_quote`) × 반액 → 27,000원. 기준 금액이 코드 계산값이 아니거나 비율이 조항에 없으면 거부하고, 머리로 쓴 숫자는 초안에서 막힌다.

### 웹 화면 (`web`, 시연용)

`uv run flow-sentinel web` 을 실행하면 브라우저에 `http://127.0.0.1:8765/` 가 열린다(안 열리면 주소를 직접 연다. 끄려면 터미널에서 Ctrl+C).
화면은 한 장이다. 왼쪽 **계획서**(조항 목록, 판례에서 올라온 조항은 노란색), 가운데 **고객 문자 흐름**(AI가 한 일, 판단, 보낸 문자, 사장님 답)과 그 아래 **손님 문자 넣기** 칸, 오른쪽 **판례**.
위쪽 탭으로 꽃집·학원·화면에서 만든 가게를 바꾸고, 맨 끝 **[+ 새 가게]** 탭에서 가게를 새로 만든다. 사장님 답이 필요한 순간에만 카드가 가운데 뜬다.
화면의 번호는 사람 말로 보인다(문자는 받은 순서대로 "1번 문자", 판례는 "1번 판례"). 기록 파일·trace 의 번호(F1, M1, P1)는 그대로다.

꽃집 영상 장면으로 보면:

1. **[계획서 만들기]** → AI가 사장님 문장으로 초안을 만들고 사례 질문 3~6개를 카드로 묻는다. 답을 적고 [답 보내기].
2. 계획서 카드에서 **[승인 · 이대로 일해요]** 또는 **[거절 · 고칠 점이 있어요]**(고칠 점을 적으면 AI가 고친 안을 다시 낸다).
   사례 질문 카드와 계획서 카드엔 **[취소 · 계획서 만들기를 그만둬요]**도 있다. 한 번 확인하면 만들던 안만 버리고 멈춘다(계획서 카드에서 취소한 안은 '거절, 사유: 취소'로 남는다). 가게·사장님 문장·가게 자료와 전에 승인한 계획서는 그대로라, 문장을 고쳐 다시 만들면 된다.
3. **[준비된 문자 받기]** → `events/` 의 고객 메시지가 한 통씩 들어온다(가운데 아래 칸에 손님 문자를 직접 넣어도 된다. 아래 "화면에서 직접 넣기"). AI가 문자를 보내려는 순간 **승인 카드**가 뜬다: 고객 메시지, AI 판단과 이유, 근거 조항·판례, 계획서상 사장님 승인 조항, 보낼 초안.
4. 버튼은 세 개뿐이다. **[승인 · 보내요] [거절 · 안 보내요] [취소 · 이 건을 끝내요]**. 초안을 고치는 버튼은 없다.
   거절·취소를 누르면 "**왜 안 보내나요?**" 칸이 열린다. 고객에게 보낼 문장이 아니라 **안 보내는 이유**를 적는 곳이다(예: 수진 님은 단골이라 이번만 반액 환불). 이유가 판례가 된다.
   AI가 계획서에 없는 상황이라 **물음**으로 멈추면 "**AI가 여쭤봐요**" 카드가 뜬다. 어떻게 할지 적으면(예: 수진 님 같은 단골은 당일 취소해도 선금 반액 환불해 줘) 판례가 되고, [나중에 볼게요]면 기록만 남는다.
5. 거절·취소·물음 답 뒤엔 바로 "**이번 판례를 규칙으로 반영해서 새 계획서를 만들까요?**" 카드 → [네]면 AI가 새 안을 만들고 **바뀐 조항만** 보여준다 → [이 안을 새 계획서로 써요]를 누르면 왼쪽 계획서가 새 버전으로 바뀐다.
6. 다시 [준비된 문자 받기] → 다음 메시지(F5 같은)는 새 계획서로 판단한다.

#### 화면에서 직접 넣기 (처음 보는 업종도)

1. 위쪽 맨 끝 **[+ 새 가게]** 탭 → 칸 세 개를 채운다.
   - **가게 이름**
   - **평소에 어떻게 일하는지 적어 주세요**: 사장님 말 그대로. 맞춤법은 신경 쓰지 않아도 된다.
   - **가게 자료 (없으면 비워 두세요)**: 가격표·영업시간 등을 붙여 넣는다. 표로 바꾸지 않고 글 그대로 저장되고, 계획서 AI가 문장과 같이 읽으며 문자 처리 AI는 조회 자료 `shop_info` 로 읽는다.
2. **[계획서 만들기]** → 가게가 탭에 이름으로 생기고, 위 1~2번과 같은 계획서 흐름(초안 → 사례 질문 → 승인)이 바로 돈다.
3. 계획서를 승인하면 가운데 아래 **손님 문자 넣기** 칸에 손님 이름과 문자 내용을 넣고 **[이 문자 받기]**. 준비된 문자와 똑같이 엔진이 처리하고 승인 카드·판례가 뜬다.
   받은 시각은 누른 순간(한국 시각)이다. 새 가게엔 준비된 문자가 없어서 [준비된 문자 받기] 버튼이 안 보인다.
4. 왼쪽 "사장님이 쓴 문장" 옆 **[문장 고치기]** → 고쳐서 저장하면 "사장님 문장이 바뀌었어요"가 뜨고, 계획서를 다시 만들어 승인받기 전엔 문자를 받지 않는다.

빈 이름·빈 문장, 너무 긴 글(가게 이름 30자, 문장·가게 자료 4,000자, 손님 이름 30자, 문자 1,000자), 승인된 계획서가 없거나 낡았을 때의 문자는 한 줄 안내로 거절한다.
AI가 조회한 가게 자료 글에 '원'으로 적힌 금액("와이셔츠 3,000원")은 초안에 그대로 쓸 수 있다. 그 금액을 더하거나 곱한 값은 계산 도구(`calc_add` 등)로 내야 한다(머리로 쓴 금액을 막는 규칙과 같다).

화면에서 넣은 것은 전부 `state/` 아래(저장소에 안 올라가는 곳)에만 저장한다. `data/owners/` 는 만들지도 고치지도 않는다.

| 넣은 것 | 저장 위치 |
|---|---|
| 새 가게 | `state/new_shops/new1/`(`owner.json`, `procedure.md`, 가게 자료가 있으면 `store.md`·`shop_info.json`). 가게 번호는 코드가 붙인다 |
| 고친 사장님 문장 | `state/<가게>/procedure.md`. 원문 대신 이걸 읽고, `reset --owner <가게>` 하면 지워져 원문으로 돌아간다 |
| 직접 넣은 손님 문자 | `state/<가게>/web_events.json`(번호 M1, M2 …). 화면을 껐다 켜도 남는다 |
| 가게 공유 기록 | `state/_shops/<가게>/`(일정표 `schedules.json`, 장부 `ledger.json`, 인계 `handoffs.jsonl`). 같은 가게 AI 직원들이 함께 쓴다. `reset --shop <가게>` 로 지운다 |

화면이 받는 요청(모두 JSON, 이 컴퓨터에서만): `POST /api/shops` `{name, procedure, store}`, `POST /api/procedure?owner=<가게>` `{procedure}`, `POST /api/message?owner=<가게>` `{customer, text}`.

엔진은 `run`·`plan` 과 같다. 터미널에서 `y/n/c` 를 받던 자리에 화면 버튼을 끼웠을 뿐이라, 판단·가드레일·판례·계획서 저장·LangSmith trace 가 명령줄과 똑같이 남는다
(`run:<가게>:<이벤트>`, `plan:<가게>`, `promote:<가게>:<판례>`). 명령줄과 같은 `state/` 를 쓰므로 `run --until F3` 으로 앞부분을 돌려 두고 화면에서 이어가도 되고, 처음부터 하려면 `reset` 후 다시 연다.
화면에 보이는 흐름은 `state/<가게>/web_log.json` 에도 남아서 화면을 껐다 켜도 이어서 보인다.

- 파이썬 기본 웹 서버와 HTML 한 장(`src/flow_sentinel/web.py`, `web_page.html`)이다. 새로 설치하는 패키지가 없다.
- 이 컴퓨터에서만 열린다(`127.0.0.1`). 다른 사이트가 몰래 버튼을 누르지 못하게 주소 이름과 요청 형식을 확인한다.
- 한 번에 한 가지 일만 돈다(메시지 처리 중엔 받기 버튼이 잠긴다). `ANTHROPIC_API_KEY` 가 없으면 `web` 명령이 화면을 열지 않고 안내만 하고 끝난다.

### 직원 설정 (말투 메모, 감사·후기 답장)

직원마다 두 칸이 있다. `state/<직원>/settings.json` 에 저장되고, 바꾼 기록(언제, 무엇에서 무엇으로)도 같은 파일의 `log` 에 남는다. `reset` 하면 같이 지워진다.

| 칸 | 뜻 | 기본 |
|---|---|---|
| 말투 메모 (`tone_note`) | 손님 문자의 말투·호칭·길이·이모티콘에만 쓴다. 메모 속 숫자·할인·약속은 사실이 아니라 문자에 못 쓴다(코드가 숫자 검사로 막는다). 행동 판단·일정·장부엔 안 쓴다 | 빈 글 |
| 감사·후기 답장 (`thanks_reply`) | 켜면 감사·잡담 문자에 숫자 없는 짧은 답장 초안을 쓰고 **늘 승인 카드**를 거친다. 초안에 숫자가 있으면 코드가 막고 침묵으로 끝낸다. 같은 문자가 또 오면 켜져 있어도 침묵 | 끔(침묵) |

- 둘 다 기본값이면 판단 프롬프트에 아무것도 덧붙지 않는다(지금까지의 평가 결과가 그대로 유효하다). 손님 문자를 보내지 않는 직원(일정·장부)에게는 켜도 안 붙는다.
- 화면: 계획서 탭의 **직원 설정** 칸(그 직원이 일하는 중이면 저장을 거절). 명령: 위 `settings`. 설정을 바꿔도 계획서를 다시 승인받지 않는다.
- 승인 카드에는 **코드가 확인한 것**이 따로 뜬다. 승인 카드를 띄우기 전에 코드가 돌려서 통과한 검사만 적는다(계획서가 낡지 않음, 중복 발송 아님, 건이 열려 있음, 초안 숫자마다 출처, 일정 겹침 수, 장부 금액의 출처 등). 맨 끝 줄은 늘 "문장 표현과 말투는 코드가 확인하지 않아요. 읽고 정해 주세요."다.
- 화면의 **[매뉴얼 내려받기]**(계획서 탭)는 `manual --shop <가게>` 와 같은 글을 파일로 받는다. 화면에서 만든 직원도 같은 가게면 같이 묶인다. 한정 판례의 기한이 만든 날 기준으로 지났으면 적용 범위 끝에 "(기한 지남)"이 붙는다.

화면이 받는 요청(추가): `POST /api/settings?owner=<직원>` `{tone_note?, thanks_reply?}`, `GET /api/manual?owner=<직원>` 또는 `GET /api/manual?shop=<가게>`(마크다운 파일).

### `eval` 이 하는 일 (판단 평가)

`data/eval/judge_cases.json` 에 함정 메시지 19개가 있다. 표기만 다른 재전송, 정정처럼 보이는 새 주문,
'취소' 단어만 든 감사·문의, 고객이 사장님 허락을 주장, 응급 예외, 계획서에 없는 배달비·환불 구간 같은 것들이다.
메시지마다 기대 행동(처리 / 침묵 / 물음 / 승인 요청)과, 필요하면 이어져야 할 건·대야 할(대면 안 되는) 판례가 적혀 있다.

1. 메시지 한 통마다 빈 임시 폴더를 만들고, 고정 계획서(`data/eval/plans/<가게>.json`, 사장님 문장만 옮긴 것)를 승인된 것으로 넣는다.
   plan 결과에 따라 판단이 흔들리지 않게, 평가는 **판단 하나만** 잰다.
2. 앞서 처리한 메시지(seed)와 판례를 이력에 넣는다. 앞 메시지 사실은 실제처럼 분류 AI가 뽑는다.
3. `run` 과 똑같은 판단 에이전트가 메시지를 판단한다. 보내려는 초안은 사장님 대역이 받아 적기만 하고 보내지 않는다.
4. 채점은 코드가 한다(AI 채점 없음). 행동이 기대에 있고, 건 연결과 판례 인용까지 맞아야 정답.
5. 같은 메시지를 3번 돌려 **판단 정확도**와 **3회 일치율**(매번 같은 행동)을 낸다. 표는 `results/eval/judge-<시각>.md`, 원본은 같은 이름 `.json`.

`LANGSMITH_API_KEY` 가 있으면 평가셋이 LangSmith 데이터셋(`flow-sentinel-judge-<내용 지문>`)으로 올라가고
`evaluate(num_repetitions=3)` 실험이 된다. smith.langchain.com → Datasets & Experiments 에서 실행마다 trace 와 점수를 볼 수 있다.
키가 없거나 `--local` 이면 같은 채점을 로컬에서만 한다. 평가셋을 고치면 지문이 바뀌어 새 데이터셋이 생긴다(옛 점수와 안 섞인다).

`--suite plan` 은 계획서 에이전트를 사례 질문(3~6개)까지만 돌리고, 그 질문이 `hidden_gaps.json`(사장님 문장의 숨은 빈칸)을
짚었는지 채점 AI(Claude 한 번, `FLOW_SENTINEL_EVAL_JUDGE_MODEL` 로 변경)가 판정한다. 숨은 빈칸은 채점 AI만 보고 계획서 에이전트는 못 본다.

비용 감: 판단 평가 한 번(19개 × 3회)은 판단 에이전트 실행 57번이다. 먼저 `--only` 와 `--reps 1` 로 몇 개만 돌려 보고 전체를 돌리면 좋다.

### 처음 보는 사장님 30명 시험 (`scripts/testset_eval.py`)

`data/testset/` 에 다른 AI(Gemini·ChatGPT)가 만든 사장님 30명이 있다. 한 명마다 사장님 문장, 가게 자료, 숨은 빈틈, 사장님 머릿속 답,
손님 문자 5통과 기대 행동이 들어 있다. 스크립트는 사장님마다 빈 가게를 만들어 계획서 → 가짜 사장님 답(머릿속 답만 봄) → 승인 →
손님 문자 5통 판단까지 실제 Claude 로 돌리고, `data/testset/criteria.md` 기준으로 채점한다. 결과는 `results/testset/<시각>/`.

```bash
uv run python scripts/testset_eval.py --only G01,G02,G03        # 몇 명만 (키는 .env)
uv run python scripts/testset_eval.py                           # 30명 전체 (약 $8, LangSmith 추정)
uv run python scripts/testset_eval.py --judge-only results/testset/<시각> --only G01,G12 --reps 3   # 계획서 고정, 판단만 3회
uv run python scripts/testset_eval.py --rescore results/testset/<시각>                            # 다시 돌리지 않고 채점만
```

`.env` 가 다른 폴더에 있으면 `--env <경로>`. 결과와 해석은 `results/testset/REPORT*.md`.

### 배움 실험: 같은 문자, 가르치기 전과 후 (`scripts/learn_eval.py`)

같은 시험 문자(학원 3통, 꽃집 6통. 꽃집 주문 3통은 집계에서 뺀다)를 두 조건으로 돌려 사장님 손을 센다. 조건 가는 가르칠 때 판례 범위를 '이번만',
조건 나는 '한정'(학원: 모든 손님 · 이번 주까지, 꽃집: 수진 님만)으로 고른다. 조건마다 깨끗한 임시 상태에서 고정 계획서(`data/eval/plans`)로 돈다.
시험 문자의 사장님 대역은 코드(낱말 규칙)이고, 숫자는 판단 기록에서 센다. 자료와 세는 법은 [`data/learn/README.md`](data/learn/README.md).

```bash
uv run python scripts/learn_eval.py --runs 3                   # 두 장면 × 두 조건 × 3번 (약 $4, 추정. 키는 .env)
uv run python scripts/learn_eval.py --runs 1 --scene academy   # 한 장면만 빨리
```

결과는 `results/learn/<시각>/` 의 `summary.md`(무거운 손 / 가벼운 손 / 범위 밖 인용 / 승인 없이 나간 문자 표)와 `results.json`(문자별 기록).

### 제출용 trace (`traces`)

`run` 을 LangSmith trace 를 켠 채 돌린 뒤 실행한다. 이벤트마다 가장 최근 실행 기록을 찾아 공개 링크(로그인 없이 보는 주소)를 만들고,
AI가 부른 도구 순서와 결과를 `traces/<가게>-<이벤트>.json` 에, 목록을 `traces/README.md` 에 남긴다.
판단 종류는 실행 기록(`state/<가게>/history.json`)에서 읽는다. 승인돼 실제로 보낸 건은 "정상", 나머지는 침묵·물음·거절·취소 등 기록 그대로다. 대회 필수 다섯 가지가 다 있는지도 표에 표시된다.

```bash
uv run flow-sentinel traces --owner flower          --events F1,F2,F3,F4,F5,F6   # 정상·침묵·거절, F5 는 물음 → 사장님 답 → 다시 판단(한정 판례로 반액 27,000원 승인), F6 은 확정 문자 초안이 코드에 막혀 사장님 화면까지 안 감
uv run flow-sentinel traces --owner flower_schedule --events FS1,FS3,FS4,FS5     # 일정 반영 승인·침묵, FS3 은 꽉 찬 시각 물음 → 사장님 답이 규칙으로
uv run flow-sentinel traces --owner flower_ledger   --events FL1,FL3,FL4,FL5     # 장부 기록 승인·침묵, FL1 은 문자에 금액이 없어 공유 기록 금액으로 매출
uv run flow-sentinel traces --owner academy         --events A2,A3,A4            # 취소(한정 판례)·정상, A4 는 환불 안내 초안 승인
uv run flow-sentinel traces --owner new4            --events M1                  # 물음. 웹 화면에서 만든 연습용 일정 직원(state/new_shops, 저장소에 없음)
```

공개 링크를 만들지 않고 JSON 만 받으려면 `--no-share`.

### LangSmith 에서 보기

smith.langchain.com → Tracing Projects → `flow-sentinel` → 실행 이름 `plan:flower` / `plan:academy`,
이벤트 재생은 `run:flower:F4` 처럼 `run:<가게>:<이벤트 번호>`, 판례를 규칙으로 올린 건 `promote:<가게>:<판례 번호>`.
사람 답을 기다릴 때마다 기록이 나뉘어 남고, 같은 thread 로 묶인다.

## 대회 조건 대조

| 대회 조건 | 이 저장소에서 |
|---|---|
| ① 사용자 정의 (대상·목표·선호) | 대상은 **소상공인·1인 사업자(사장님), 업종 불문**. 목표·선호는 사장님마다 자기 문장으로 정한다. 시연 예시 두 사장님은 `data/owners/<가게>/owner.json` 의 `user` 칸에 대상·목표·선호를 하나씩 적었다(아래 표). 내용은 사장님 원문 `procedure.md` 에서 뽑았고(꽃집 선호의 이별·사고 예외만 사례 질문 답 `answers.plan.json` 에서) 원문은 그대로다. `uv run flow-sentinel status` 로도 보인다 |
| ② 이벤트 입력 | 채팅이 아니라 고객 메시지 도착. `data/owners/<가게>/events/` 를 `run` 이 순서대로 재생 |
| ③ Deep Agents 판단 | `create_deep_agent` 판단 에이전트가 읽기 도구(`read_plan`·`read_history`·`read_precedents`·`lookup`)로 상태를 먼저 확인 |
| ④ 바로 쓰는 결과 | 견적·선금 안내·보강 안내 회신 초안, 정정이면 바뀐 점 요약, 버전별 계획서 |
| ⑤ 통제 (침묵 + 승인) | 중복·인사·끝난 건엔 침묵(사유 기록), 밖으로 나가는 문자는 전부 승인 화면(승인/거절/취소), 거절·취소는 판례로 남아 다음 판단에 반영 |
| ⑥ 기록 | 판단마다 행동·사유·근거 조항·판례 번호가 `state/<가게>/history.json` 에, 사장님 거절·취소·물음 답은 판례로 `state/<가게>/precedents.json` 에 남는다. `LANGSMITH_TRACING=true` 와 `LANGSMITH_API_KEY` 가 있으면 입력·도구 호출·결과가 LangSmith 프로젝트 `flow-sentinel` 에 trace 로 남고(`run:<가게>:<이벤트>`), `traces` 명령이 그 기록을 `traces/<가게>-<이벤트>.json` 과 공개 링크로 정리한다 |

6가지 조건과 별개인 제출 요구: 로컬 재현은 위 "처음부터 재현하기". 외부 DB·절대경로 없음.

**제품의 사용자**: 직원 없이 손님 연락을 직접 받는 소상공인·1인 사업자. 꽃집·학원은 같은 엔진으로 업종이 달라도 돌아간다는 걸 보여주는 시연 예시다.

| 시연 예시 | 대상 | 목표 | 선호 |
|---|---|---|---|
| 꽃집 (`flower`) | 동네 꽃집 사장님. 손님 문의·주문·취소 문자를 직접 받는다 | 꽃 문의에 사장님 규칙대로 견적·선금 안내 초안을 만들고, 재전송·인사엔 침묵, 돈이 걸린 답장은 승인 뒤에만 보낸다 | 15만 원 넘으면 선금 30%, 당일 취소는 원래 환불 불가지만 기분 안 상하게, 이별·사고처럼 어쩔 수 없는 예외 상황이면 사장님이 예외를 정함, 2시간 안 급한 주문은 꼭 사장님 확인, 연락처·리본 문구는 꼭 묻기 |
| 학원 (`academy`) | 강사 두 명을 둔 동네 보습학원 원장님. 학부모 상담·결석·환불 연락을 직접 받는다 | 상담·보강·환불 문의를 원장님 기준대로 처리하고, 환불 금액·보강 시간처럼 예민한 건 원장님 확인 뒤에만 보낸다 | 학부모 연락은 부드럽게, 보강은 수업 24시간 전 연락만, 환불 처리는 꼭 원장님께, 보강 시간은 담당 쌤 먼저 확인 |

선호를 바꾸는 방법은 `procedure.md` 문장을 고치는 것이다. 문장이 바뀌면 계획서가 낡음(stale)으로 표시되고, `plan` 으로 새 계획서를 승인받기 전까지 처리·발송이 막힌다.

## 테스트

Claude 를 부르지 않는다(키·네트워크 불필요). 대본대로 도구를 부르는 가짜 모델로 진짜 deepagents 흐름(멈춤·재개)을 돌린다.

```bash
uv run pytest
```

## 폴더

| 위치 | 내용 |
|---|---|
| `src/flow_sentinel/` | 코드. `plan_agent.py`(계획서 에이전트), `storage.py`(버전·해시), `review.py`(사장님 답 받기), `cli.py` |
| | 2단계: `judge_agent.py`(이벤트 판단 에이전트와 도구), `calc.py`(금액·환불액·비율 금액·시간 계산), `numbers.py`(한국어 숫자 뽑기), `linking.py`(중복·정정 연결), `guardrails.py`(가드레일), `history.py`(이력·판례) |
| | 3단계: `runner.py`(이벤트 재생, 승인 화면, 거절·취소 기록) |
| | 판례를 규칙으로: `promote.py`(판례 반영안 만들기, 바뀐 조항 검사·화면) |
| | 4단계: `evals.py`(판단·빈칸 평가와 채점, LangSmith 실험), `traces.py`(공개 trace 내보내기) |
| | 4.5단계: `web.py`(시연용 웹 화면 서버, 화면 버튼을 '사장님 역할'로 엔진에 끼움), `web_page.html`(화면 한 장) |
| `data/eval/` | 평가셋: 함정 메시지(`judge_cases.json`)와 평가용 고정 계획서(`plans/`) |
| `results/eval/` | `eval` 결과 표(.md)와 원본(.json). 제출 근거로 남길 결과만 커밋한다 |
| `data/testset/`, `scripts/testset_eval.py`, `results/testset/` | 처음 보는 사장님 30명 시험셋·채점 기준, 시험 스크립트, 결과와 보고서(`REPORT*.md`). 결과 폴더의 `work/`(임시 가게·상태)는 커밋하지 않는다 |
| `data/learn/`, `scripts/learn_eval.py`, `results/learn/` | 배움 실험(같은 문자, 가르치기 전과 후)의 장면·시험 문자·대역 규칙, 실험 스크립트, 결과 ([설명](data/learn/README.md)) |
| `traces/` | `traces` 가 만든 제출용 trace 목록과 JSON |
| `data/owners/` | 두 사장님 예제 데이터 ([설명](data/README.md)) |
| `tests/` | LLM 없이 도는 테스트 |
| `spikes/hitl/` | 승인 대기 동작을 확인한 실험 (제품 코드 아님) |
| `plan/` | 목표·계획 문서 |
