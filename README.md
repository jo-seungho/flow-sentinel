# flow-sentinel

직원 없는 사장님에게, 내 말로 만드는 나만의 AI부서.

동네 꽃집 사장님은 평소 말투 그대로 이렇게 적었습니다.

> 주문금액 15만원 넘어가면 선금 30프로 먼저 입금받아야 진행하거든 계좌번호 바로 보내줘
> 그리고 당일에 갑자기 취소한다는 사람들 있는데 생화라 환불 안된다고 잘 설명해줘 기분 상하지 않게 정중히

AI 직원은 이 말을 계획서로 바꾸고, 그 계획서대로 손님 문자를 받습니다.
손님에게 보낼 문자는 늘 사장님이 먼저 보고 승인합니다.

<p align="center">
  <img src="docs/images/tour.gif" alt="사장님 화면을 둘러보는 장면" width="100%">
  <br>
  <sub>사장님 화면을 둘러보는 모습입니다.</sub>
</p>

<p align="center">
  <a href="https://youtu.be/GpQM7ZMCSCU">3분 영상 보기</a> &nbsp;|&nbsp; <a href="#직접-써-보기">직접 써 보기</a> &nbsp;|&nbsp; <a href="docs/SUBMISSION.md">10쪽 설명서</a>
</p>

---

## 서비스 구성

사장님 화면 하나와 파이썬 프로그램 하나로, 이 PC 안에서 돕니다.
사장님이 쓴 글과 손님 문자는 Deep Agents 세 에이전트를 거치고, 프로그램 확인과 사장님 승인을 지나야 밖으로 나갑니다.

| 구성 요소 | 하는 일 | 비고 |
|---|---|---|
| 사장님 화면 | 손님 문자, 승인 카드, 계획서, 사장님 결정, 가게 매뉴얼을 한 화면에서 봅니다 | `uv run flow-sentinel web` |
| 계획서 에이전트 | 사장님 글을 읽고, 글에 없는 경우를 사례 3~6개로 물은 뒤 계획서를 씁니다 | `create_deep_agent` |
| 판단 에이전트 | 손님 문자마다 계획서, 지난 기록, 사장님 결정, 가게 자료를 읽고 처리, 답 안 함, 물음, 승인 요청 가운데 하나를 고릅니다 | `create_deep_agent` |
| 규칙 올리기 에이전트 | 사장님이 "앞으로 계속"을 고른 결정을 새 계획서 안으로 냅니다 | `create_deep_agent` |
| 프로그램 확인 | 금액, 날짜, 비율을 계산하고, 초안 속 숫자의 근거와 같은 문자를 두 번 보내지 않는지 확인합니다 | AI 가 아니라 프로그램이 합니다 |
| 사장님 승인 | 문자, 일정, 장부처럼 밖으로 나가는 일 앞에서 멈춰 승인, 거절, 취소를 기다립니다 | `interrupt_on` |
| 가게 공유 기록 | 일정표, 장부, 인계 기록으로 같은 가게의 AI 직원들이 이어져 일합니다 | 꽃집 주문, 일정, 장부 직원 |
| 기록과 매뉴얼 | 판단 기록, 사장님 결정, 계획서의 판이 남고, 가게 매뉴얼 한 장으로 내보냅니다 | 매뉴얼은 AI 를 부르지 않습니다 |
| 모델과 추적 | 세 에이전트는 Claude(`claude-sonnet-5-5`)로 돌고, 실행 과정은 LangSmith 에 남습니다 | LangSmith 는 선택 |

<p align="center">
  <img src="docs/images/service-map.png" alt="flow-sentinel 서비스 구성도: 사장님 화면, Deep Agents 세 에이전트, 읽는 도구와 계산 도구, 프로그램 확인, 사장님 승인 대기, 기록, Claude, LangSmith" width="100%">
</p>

한 가게 안에 역할이 다른 AI 직원을 여럿 둘 수 있습니다. 꽃집에는 주문·예약 직원(손님 문자), 예약 스케줄 직원(가게 일정표), 매입·매출 정산 직원(가게 장부)이 있고, 셋은 가게 공유 기록(일정표, 장부, 인계 기록)으로 이어져 일합니다. 업종에 따른 차이는 사장님 원문과 가게 자료에만 있고, 보습학원도 같은 엔진으로 돕니다. 화면에서 새 AI 직원을 뽑아 다른 업종의 계획서를 만들 수도 있습니다.

<p align="center">
  <img src="docs/images/ai-department.png" alt="우리 가게 AI 부서: 꽃집의 주문·예약 직원, 예약 스케줄 직원, 매입·매출 정산 직원이 가게 공유 기록으로 이어지고, 학원 직원과 새 직원도 같은 엔진으로 일함" width="100%">
</p>

## 사장님이 쓴 것

사장님은 일하는 법을 편하게 말로 여섯 줄 적었습니다. 

<details>
<summary>사장님이 평소 말로 적은 여섯 줄</summary>

```text
아 맞다 배달얘기부터 해야겠네 배달은 반경 3키로 이내만 가능하고 7만원 이상 사야 무료임
손님들이 꽃다발이나 근조화환 가격물어보면 보통 다발 4만원대 화환 8만원대라고 견적보내주고 사진있음 참고하라고하고
주문금액 15만원 넘어가면 선금 30프로 먼저 입금받아야 진행하거든 계좌번호 바로 보내줘
그리고 당일에 갑자기 취소한다는 사람들 있는데 생화라 환불 안된다고 잘 설명해줘 기분 상하지 않게 정중히
근데 막 오늘 당장 2시간안에 배달해달라거나 엄청 급한 화환주문은 내가 시장갔다와야될수도있어서 꼭 나한테 물어보고 받아야돼
아 문의올때 받는사람 연락처랑 리본문구 꼭 같이 물어보고 까먹지마
```

</details>

AI 직원은 이 글로 계획서를 쓰기 전에, 글에 없는 경우를 사례 3~6개로 사장님께 묻습니다.
배달지가 3km 밖이면 어떻게 하는지 같은 것들입니다. 사장님 답에 따라 퀵 착불로 보내는 방법을 안내한다는 규칙이 계획서에 들어갔습니다.
사장님이 계획서를 승인한 뒤부터 AI 직원이 손님 문자를 받았습니다. 마음에 들지 않으면 이유를 적어 돌려보낼 수 있습니다.

## 손님 문자가 오면

단골 손님 수진 님이 오늘 받기로 한 화환을 취소하겠다는 문자를 보냈습니다.
AI 직원은 사장님이 적은 대로 생화라 환불이 어렵다는 답장 초안을 올렸습니다.
사장님은 그 초안을 보내지 않고 한 줄을 남겼습니다.

> 수진 님은 단골이라 이번만 반액 환불해줘.

화면이 "어디까지 적용할까요?" 하고 묻자, 사장님은 이번만을 골랐습니다.

다음 달에 수진 님이 또 당일 취소 문자를 보냈습니다.
이번에는 AI 직원이 지난 일을 들어 먼저 물었습니다. "수진 님 오늘 꽃다발 취소, 지난번처럼 선금 반액 환불해 드릴까요?"
사장님은 "응, 수진 님은 이번에도 반액 환불해줘."라고 답하고, 이 손님에게만 계속 적용하도록 골랐습니다.
반액 27,000원은 프로그램이 선금 54,000원에서 계산했고, 사장님은 승인만 눌렀습니다.

<p align="center">
  <img src="docs/images/scene-refund.png" alt="다음 달 당일 취소 문자를 사장님 화면에서 연 모습" width="560">
  <br>
  <sub>다음 달 당일 취소 문자를 사장님 화면에서 연 모습입니다.</sub>
</p>

## 다음 달, 같은 일이 생기면

계획서에 없는 일이나 근거가 없는 금액은 짐작으로 채우지 않고 사장님께 여쭙니다.
사장님이 답하면서 고른 범위가 쌓일수록, 같은 일로 묻는 횟수가 줄어듭니다.

사장님이 결정에 적용 범위를 정해 주면 손이 얼마나 덜 가는지, 같은 시험 문자로 재 봤습니다.
결정을 "이번만"으로 둔 경우와, 손님이나 기한을 정해 준 경우를 비교했습니다.

사장님이 직접 답하거나 거절하거나 취소한 횟수는 학원 **4 → 0**, 꽃집 **6 → 3** 으로 줄었습니다.
승인 단추를 누른 횟수는 학원 **5 → 7**, 꽃집 **6 → 6** 입니다.
승인은 그대로 남고, 같은 일을 다시 묻고 답하는 일이 줄었습니다.

<sub>2026-12-18 배움 실험. 사장님 역할은 미리 정한 규칙대로 답하는 프로그램이 맡았고, 횟수는 프로그램이 판단 기록에서 셌습니다.</sub>

함정 문자 평가에서 AI 직원의 판단 **57건이 모두** 기대한 판정과 같았습니다.
문자는 보내기 직전에 프로그램이 사장님 승인 기록을 한 번 더 확인합니다. 지금까지의 실험 기록에서 사장님 승인 없이 나간 문자는 **0통**입니다.

<sub>2026-12-18 판단 평가와 배움 실험. 함정 문자에는 같은 문의를 말만 바꿔 다시 보낸 문자, 손님이 사장님 허락을 받았다고 하는 문자 같은 것들이 들어 있습니다.</sub>

## 우리 가게 매뉴얼이 남습니다

> 쓸수록 사장님 손이 덜 가고, 그 과정에서 우리 가게 매뉴얼이 문서로 남는다.

사장님이 쓴 원문, 승인한 계획서, 사장님이 남긴 말과 적용 범위, 아직 정하지 않은 것이 문서 한 장으로 모입니다.
화면의 매뉴얼 단추나 `manual` 명령으로 내려받습니다. 이때는 AI 를 부르지 않습니다.
아래는 꽃집 매뉴얼에 실제로 적힌 한 건입니다.

```text
- 상황(손님 문자): 사장님 또 죄송해요ㅠㅠ 오늘 받기로 한 꽃다발 취소할게요
- AI가 물은 것: 수진 님 오늘 꽃다발 취소, 지난번처럼 선금 반액 환불해 드릴까요?
- 사장님이 고른 것: AI 질문에 답함
- 사장님 말: 응, 수진 님은 이번에도 반액 환불해줘.
- 배운 것: 수진 님이 받기로 한 날 당일에 꽃다발을 취소하면, 이번에도 선금 반액을 환불해 준다.
- 어디까지: 이 손님만, 기한 없음
```

## 다른 제품과 다른 점

평소 말로 규칙을 넣는 일, 보내기 전에 사람이 확인하는 일, 사람의 답을 다음 응대에 쓰는 일은 다른 제품에도 있습니다.
flow-sentinel 은 여기에 둘을 더합니다. 사장님이 답할 때마다 그 결정을 어디까지 적용할지 고르고, 쌓인 규칙이 사람이 읽는 가게 매뉴얼로 남습니다.
사장님 원문에서 승인된 계획서, 범위가 붙은 사장님 결정, 다음 문자에서 그 결정을 다시 쓰는 일, 매뉴얼 내보내기까지가 한 흐름으로 이어집니다.

| 제품 | 켜기 전 사례 질문 | 보내기 전 승인 | 답의 범위 고르기 | 사람이 읽는 문서 |
|---|:---:|:---:|:---:|:---:|
| 카카오 카나나 상담매니저 | ✕ | ✕ | ✕ | ✕ |
| 채널톡 ALF | △ | △ | ✕ | ✕ |
| Meta Business Agent | △ | △ | ✕ | ✕ |
| Intercom Fin | ✕ | △ | ✕ | ✕ |
| Empacer | ✕ | ○ | ✕ | ✕ |
| **flow-sentinel** | ○ | ○ | ○ | ○ |

<sub>○ 있음 · △ 일부 또는 선택 설정 · ✕ 없음. 각 제품의 공식 도움말과 소개 페이지 기준입니다(2026-12-18).</sub>

<details>
<summary>제품별 자세한 사실과 출처</summary>

- 카카오 카나나 상담매니저: 채널 정보를 그대로 쓰고, 더 넣을 것은 키워드로 적습니다. 켜기 전에 사장님이 직접 해 보는 미리보기가 있습니다. 카카오톡 채널에 연결하면 바로 AI 상담이 시작되고, 손님이 관리자 호출을 누르면 사람이 나섭니다. 관리자가 보낸 답은 손으로 등록해 AI 답변으로 씁니다. 톡채널 사업자가 대상입니다. [1] [2]
- 채널톡 ALF: 평소 문장으로 규칙과 프로시저를 씁니다. 질문 몇 개에 답하면 프로시저 초안을 만듭니다. 기본은 자동 응답이고, 일부 단계에 상담사 승인을 둘 수 있습니다. 상담원 답에서 지식을 제안하면 사람이 승인합니다. 규칙 변경 이력과 복원이 있습니다. 스몰 비즈니스에 1년 무료 혜택이 있습니다. [3] [4] [5] [6] [7]
- Meta Business Agent: 가게 정보, 질문별 예시 답변, 문서로 가르칩니다. 에이전트가 사장님에게 정보를 요청합니다. 학습 모드에서 AI 답을 미리 보고 켤 수 있습니다. 사장님 답을 자동으로 저장해 다음 문의에 쓰고, 사장님이 고치거나 지울 수 있습니다. [8] [9] [10] [11]
- Intercom Fin: 자연어 지시와 단계형 절차로 가르칩니다. 공개 전에 시뮬레이션을 돌려 볼 수 있습니다. 확신이 기준보다 낮으면 답을 보류하고 팀원에게 묻는 기능이 베타로 있습니다. 지식은 사람이 따로 추가하고, 제안 기능이 돕습니다. 해결 1건당 $0.99 이고 14일 무료 체험이 있습니다. [12] [13] [14] [15] [16]
- Empacer: 사장님이 말로 지시하고, AI 가 쓴 초안을 사장님이 승인하면 보냅니다. 소규모 서비스업 사장님이 대상인 유료 구독입니다. [17] [18]
- flow-sentinel: 계획서를 켜기 전에 사례 3~6개로 묻고, 사장님이 승인해야 켜집니다. 문자, 일정, 장부처럼 밖으로 나가는 일은 전부 사장님 승인 뒤에 실행합니다. 사장님 답마다 이번만, 한정, 앞으로 계속 가운데 범위를 고르고, 앞으로 계속이면 계획서 새 판을 다시 승인받습니다.

출처 (2026-12-18 확인. 공식은 업체 도움말, 발표는 업체 소개 페이지나 보도자료)

1. 카카오비즈니스 가이드, 카나나 상담매니저 (공식) https://kakaobusiness.gitbook.io/main/channel/run/chat.md
2. 카카오, 카나나 상담매니저 정식 출시 보도자료 (발표) https://www.kakaocorp.com/page/detail/11719
3. 채널톡 ALF 소개 (발표) https://channel.io/kr/alf-customer
4. 채널톡 도움말, 프로시저 (공식) https://docs.channel.io/help/ko/articles/%ED%94%84%EB%A1%9C%EC%8B%9C%EC%A0%80-6d520d9d
5. 채널톡 도움말, 제안 - 지식 (공식) https://docs.channel.io/help/ko/articles/%EC%A0%9C%EC%95%88---%EC%A7%80%EC%8B%9D--9655a2c6
6. 채널톡 도움말, 제안 - 규칙 (공식) https://docs.channel.io/help/ko/articles/%EC%A0%9C%EC%95%88---%EA%B7%9C%EC%B9%99-05a8d38f
7. 채널톡 for Small Business (발표) https://channel.io/kr/smallbiz
8. WhatsApp 도움말, 비즈니스 AI 가르치기 (공식) https://faq.whatsapp.com/1868464300583929/
9. WhatsApp 도움말, 대화 중 AI 동작 (공식) https://faq.whatsapp.com/810657551906035/
10. WhatsApp 도움말, 비즈니스 AI 설정 (공식) https://faq.whatsapp.com/1153795669452207/
11. Meta Business Agent 발표 (발표) https://about.fb.com/news/2026/06/meta-business-agent/
12. Intercom 도움말, Fin 에 Guidance 주기 (공식) https://www.intercom.com/help/en/articles/10210126-provide-fin-ai-agent-with-specific-guidance
13. Intercom 도움말, Fin Procedures 의 사람 승인 (공식) https://www.intercom.com/help/en/articles/14468561-human-in-the-loop-approvals-for-fin-procedures
14. Intercom 도움말, Fin 답장의 Human in the Loop (공식) https://www.intercom.com/help/en/articles/16198358
15. Intercom Fin 소개 (발표) https://fin.ai/
16. Intercom Fin 가격 (발표) https://fin.ai/pricing
17. Empacer (발표) https://www.empacer.com/
18. Empacer 가격 (발표) https://www.empacer.com/pricing

</details>

## 직접 써 보기

키가 없어도 테스트는 돕니다. 가짜 모델로 실제 승인 대기와 재개를 돌려 봅니다.

```bash
git clone https://github.com/jo-seungho/flow-sentinel.git
cd flow-sentinel
git checkout submission-final  # 심사용으로 고정한 판입니다
uv sync                       # 파이썬 3.12 와 의존성을 설치합니다
uv run pytest                 # 키 없이 도는 테스트입니다. 전부 통과해야 합니다
```

Anthropic 키가 있으면 꽃집 주문 직원 하나로 처음부터 끝까지 볼 수 있습니다.
이 명령은 실제 Claude 를 부르므로 API 요금이 듭니다.
AI 의 답 문장은 실행할 때마다 조금씩 다릅니다.

```bash
cp .env.example .env          # ANTHROPIC_API_KEY 를 채웁니다 (LangSmith 키는 선택)
uv run flow-sentinel plan --owner flower  --answers data/owners/flower/answers.plan.json
uv run flow-sentinel run  --owner flower  --answers data/owners/flower/answers.run.json
uv run flow-sentinel manual --shop flower                       # 가게 매뉴얼 (AI 를 부르지 않습니다)
```

<details>
<summary>꽃집 일정 직원, 장부 직원, 학원, 판단 평가, 화면</summary>

```bash
# 꽃집 새 직원 둘은 주문 직원 다음에 이 순서로 돌립니다 (앞 직원이 남긴 인계 기록을 뒤 직원이 읽습니다)
uv run flow-sentinel plan --owner flower_schedule --answers data/owners/flower_schedule/answers.plan.json
uv run flow-sentinel run  --owner flower_schedule --answers data/owners/flower_schedule/answers.run.json
uv run flow-sentinel plan --owner flower_ledger   --answers data/owners/flower_ledger/answers.plan.json
uv run flow-sentinel run  --owner flower_ledger   --answers data/owners/flower_ledger/answers.run.json
uv run flow-sentinel plan --owner academy --answers data/owners/academy/answers.plan.json
uv run flow-sentinel run  --owner academy --answers data/owners/academy/answers.run.json
uv run flow-sentinel eval     # 함정 문자로 판단을 평가합니다
uv run flow-sentinel web      # (선택) 같은 과정을 브라우저 화면에서 단추로 봅니다
```

</details>

윈도우 PowerShell 에서는 `cp` 대신 `Copy-Item .env.example .env` 를 쓰세요. 처음부터 다시 하려면 `uv run flow-sentinel reset` 뒤에 `plan` 부터 돌리세요.

## 자세히

<details>
<summary>설치와 환경 설정</summary>

1. [uv](https://docs.astral.sh/uv/getting-started/installation/) 를 설치합니다.
2. 저장소 루트에서 `uv sync` 를 실행합니다. Python 3.12 와 의존성이 설치됩니다. 윈도우 앱 환경에서 파이썬 설치가 실패하면 `$env:UV_PYTHON_INSTALL_DIR = "$PWD\.uv-python"` 을 먼저 실행하세요.
3. `.env.example` 을 `.env` 로 복사하고 키를 채웁니다. `.env` 는 git 에 올라가지 않습니다.
   - `ANTHROPIC_API_KEY`: 꼭 필요합니다.
   - `LANGSMITH_API_KEY`: 고를 수 있습니다. 있으면 실행 과정이 LangSmith 프로젝트 `flow-sentinel` 에 남습니다.
4. 한글이 깨지면 PowerShell 에서 `$env:PYTHONIOENCODING = "utf-8"` 를 먼저 실행하세요.
5. 쓰는 버전(2026-12-18 설치본)은 `deepagents` 0.7.49, `langchain` 1.6.0, `langgraph` 1.3.2, `langsmith` 0.16.12, `langchain-anthropic` 1.9.0 입니다. 모델은 `claude-sonnet-5-5`, 파이썬은 3.12 입니다.

</details>

<details>
<summary>명령 모음</summary>

```bash
# 계획서 만들기 (직접 답하기 / 재현용 답 파일)
uv run flow-sentinel plan --owner flower
uv run flow-sentinel plan --owner academy --answers data/owners/academy/answers.plan.json

# 손님 문자 재생 (직접 승인 / 답 파일 / 특정 문자만 직접 누르기)
uv run flow-sentinel run --owner flower
uv run flow-sentinel run --owner flower --answers data/owners/flower/answers.run.json
uv run flow-sentinel run --owner flower --answers data/owners/flower/answers.run.json --ask F4

# 평가 (함정 문자 판단 / 계획서 빈칸 / 새 직원 판단)
uv run flow-sentinel eval
uv run flow-sentinel eval --only T13,T14 --reps 1
uv run flow-sentinel eval --suite plan
uv run flow-sentinel eval --suite staff

# 제출용 LangSmith 공개 링크와 JSON 내보내기
uv run flow-sentinel traces --owner flower          --events F1,F2,F3,F4,F5,F6
uv run flow-sentinel traces --owner flower_schedule --events FS1,FS3,FS4,FS5
uv run flow-sentinel traces --owner flower_ledger   --events FL1,FL3,FL4,FL5
uv run flow-sentinel traces --owner academy         --events A2,A3,A4

# 상태 보기, 가게 매뉴얼(AI 를 부르지 않음), 직원 설정
uv run flow-sentinel status
uv run flow-sentinel manual --owner flower
uv run flow-sentinel manual --shop flower --out 꽃집-매뉴얼.md
uv run flow-sentinel settings --owner flower
uv run flow-sentinel settings --owner flower --tone "존댓말, 이모티콘은 ^^ 하나만, 짧게" --thanks-reply on

# 화면, 초기화
uv run flow-sentinel web
uv run flow-sentinel web --owner flower --port 8765 --no-open
uv run flow-sentinel reset
uv run flow-sentinel reset --shop flower
```

- 공식 실행과 재현 경로는 명령줄의 `plan` 과 `run` 입니다.
- `--answers` 답 파일에는 사장님 머릿속 메모(`owner_memo`)와 승인, 거절, 범위(`scope`, `lesson`)가 들어 있습니다. AI 는 이 파일을 보지 못합니다.
- `--until F4` 로 중간까지만 돌리고 다시 `run` 하면 이어서 돕니다.

</details>

<details>
<summary>사장님 화면 (<code>uv run flow-sentinel web</code>)</summary>

`uv run flow-sentinel web` 을 실행하면 `http://127.0.0.1:8765/` 가 열립니다. 외부 CDN 이나 추가 패키지 없이 이 PC 안에서만 돕니다.

- 왼쪽에는 가게별 AI 직원 목록이 있고, 새 AI 직원을 뽑을 수 있습니다.
- 가운데에는 들어온 손님 문자가 손님별이나 시간순으로 쌓입니다. 손님 문자를 직접 넣어 볼 수도 있습니다.
- 오른쪽에서 요청 상세, 계획서, 사장님 결정, 가게 공유 기록, 직원 설정을 봅니다.
- 승인 카드에서 승인, 거절, 이 건 취소 가운데 하나를 누릅니다. 사장님이 답하거나 거절하면 적용 범위를 고르는 카드가 이어서 뜹니다.
- 직원 설정에서는 말투 메모와 감사 문자 답장 여부를 정합니다. 계획서를 다시 승인받지 않고 바로 저장됩니다.

화면에서 넣은 것은 `state/` 아래에만 저장되고, `data/owners/` 는 건드리지 않습니다.

- 새 직원과 가게: `state/new_shops/new1/`
- 고친 사장님 문장: `state/<직원>/procedure.md` (`reset --owner <직원>` 으로 되돌립니다)
- 직접 넣은 손님 문자: `state/<직원>/web_events.json`
- 직원 설정: `state/<직원>/settings.json`
- 가게 공유 기록(일정표, 장부, 인계): `state/_shops/<가게>/`

</details>

<details>
<summary>평가와 실행 기록</summary>

- 판단 평가(`uv run flow-sentinel eval`)는 `data/eval/judge_cases.json` 의 함정 문자를 고정 계획서(`data/eval/plans/`)로 돌려 프로그램이 채점합니다. `--suite staff` 는 일정과 장부 직원(`data/eval/staff_cases.json`)을, `--suite plan` 은 계획서의 사례 질문이 숨은 빈칸을 짚는지 잽니다.
- 배움 실험(`scripts/learn_eval.py`)은 같은 시험 문자를 이번만과 한정으로 나눠 돌리고, 사장님이 손댄 횟수를 프로그램이 셉니다.
  ```bash
  uv run python scripts/learn_eval.py --runs 3
  uv run python scripts/learn_eval.py --runs 1 --scene academy
  ```
- 판단 기록(`state/<직원>/history.json`)은 늘 남습니다. LangSmith 추적을 켜면(선택) 실행 과정이 프로젝트 `flow-sentinel` 에 `plan:<직원>`, `run:<직원>:<이벤트>`, `promote:<직원>:<결정 번호>` 이름으로도 남습니다.
- 제출용 실행 기록은 [traces/README.md](traces/README.md) 에 이벤트 JSON 18건과 LangSmith 공개 링크 37개로 정리했습니다.

</details>

<details>
<summary>대회 최소 구현 6가지 대조</summary>

| 대회 조건 | 이 저장소에서 |
|---|---|
| ① 사용자 (대상, 목표, 선호) | 소상공인과 1인 사업자. 사장님이 자기 문장(`procedure.md`, `owner.json`)으로 목표와 선호를 정합니다 |
| ② 이벤트 입력 | 손님 문자 도착. `data/owners/<직원>/events/` 순차 재생과 화면 직접 입력 |
| ③ Deep Agents 판단과 읽기 도구 | `create_deep_agent` 세 에이전트(계획서, 판단, 사장님 결정을 규칙으로 올리기). 판단 에이전트는 `read_plan`, `read_history`, `read_precedents`, `lookup`, `read_shop_records` 로 읽고 계산 도구 4개를 씁니다 |
| ④ 바로 쓰는 결과 | 근거 규칙이 붙은 답장 초안, 정정 때 바뀐 점, 일정표와 장부에 적을 안, 판마다 남는 계획서, 가게 매뉴얼 한 장 |
| ⑤ 통제 (답 안 함과 승인) | 같은 문의 재전송, 인사, 끝난 건에는 답하지 않고 이유를 남깁니다. 문자, 일정, 장부는 전부 `interrupt_on` 승인 뒤 실행하고, 거절과 취소 뒤에는 다시 시도하지 않습니다 |
| ⑥ 기록 | `state/<직원>/history.json`(판단 기록), `precedents.json`(사장님 결정), 추적을 켰을 때의 LangSmith 실행 기록, [traces/README.md](traces/README.md) |

</details>

<details>
<summary>폴더 구조</summary>

- `src/flow_sentinel/`: 계획서 에이전트(`plan_agent.py`), 판단 에이전트(`judge_agent.py`), 사장님 결정을 규칙으로 올리기(`promote.py`), 실행과 승인(`runner.py`), 계산과 검사, 저장과 매뉴얼, 평가, 화면(`web.py`, `web_page.html`), 명령(`cli.py`)
- `data/`: 꽃집과 학원 시연(`owners/`), 판단 평가용 함정 문자(`eval/`), 배움 실험(`learn/`)
- `traces/`: 제출용 LangSmith 공개 링크 목록과 실행 기록 JSON
- `docs/`: 10쪽 제출 설명서([docs/SUBMISSION.md](docs/SUBMISSION.md))
- `tests/`: 키 없이 도는 테스트

</details>

## 지금 범위

지금 판에서 답장은 프로그램 안의 보낸 문자함에, 일정과 장부는 프로그램의 파일에 쌓입니다.
이 기록은 데이터베이스와 메모리 관리 프레임워크로 옮겨 확장할 예정입니다.
카카오톡과 문자 같은 실제 채널 연결은 다음 단계입니다.
Deep Agents 가 맡은 단계, 새로 만든 범위, 지금까지 구현한 범위와 다음 구현 목표는 [10쪽 설명서](docs/SUBMISSION.md)에 있습니다.

---

<sub>2026 LangChain Personal Agent Hackathon 출품작 | 팀 내말대로</sub>
