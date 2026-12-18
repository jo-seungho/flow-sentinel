# flow-sentinel

**팀 내말대로** · 2026 LangChain Personal Agent Hackathon 출품작

**직원 없는 사장님에게, 말로 만드는 부서.**

> **쓸수록 사장님 손이 덜 가고, 그 과정에서 우리 가게 매뉴얼이 문서로 남는다.**

사람이 자신의 일(업무)을 자연어로 작성하면, AI가 계획서를 만들고, 사람이 승인하면 에이전트가 절차대로 실행하며, 중요한 순간엔 사람의 승인을 받고 다음 단계를 골라서 진행하는 워크플로를 만든다.

| 한눈에 보기 | 핵심 내용 |
|---|---|
| **누구의 문제인가** | 직원 없이 손님 문의·주문·취소·일정·장부를 혼자 처리하는 소상공인·1인 사업자 (업종 불문, 시연은 동네 꽃집·보습학원) |
| **무엇이 달라지나** | 사장님이 평소 말로 적은 규칙이 계획서가 되고, 거절·답변이 판례로 쌓여 같은 상황의 다음 문자부터 사장님 손이 줄어든다 |
| **가르친 뒤 변화** | 같은 시험 문자에서 사장님이 글로 답한 횟수: 학원 **4 → 0**, 꽃집 **6 → 3** (범위 밖 판례 인용 **0**) |
| **기본 통제·시험** | 승인 없이 나간 문자 **0**, 함정 문자 판단 정확도 **57/57**, 키 없이 도는 테스트 **503개 통과** |
| **솔직한 한계** | 실제 메신저 미연동(모의 발송), 처음 보는 업종 30명 시험 **16/30**(통과선 25명 미달, [한계](#5-당연히-지키는-조건과-한계)) |

## 목차

1. [사장님의 하루: 사용 전과 후](#1-사장님의-하루-사용-전과-후)
2. [비슷한 제품군과 무엇이 다른가](#2-비슷한-제품군과-무엇이-다른가)
3. [아키텍처와 네 걸음](#3-아키텍처와-네-걸음)
4. [쓸수록 손이 덜 가고, 매뉴얼이 남는다](#4-쓸수록-손이-덜-가고-매뉴얼이-남는다)
5. [당연히 지키는 조건과 한계](#5-당연히-지키는-조건과-한계)
6. [직접 돌려 보기 (깨끗한 clone 기준)](#6-직접-돌려-보기-깨끗한-clone-기준)
7. [자세히 (설치 · 명령 · 웹 화면 · 평가 · 폴더)](#7-자세히-설치--명령--웹-화면--평가--폴더)

---

## 1. 사장님의 하루: 사용 전과 후

큰 회사는 결재 시스템이 절차를 지켜 준다. 1인 사장님은 개발자도 없고, 프로그램을 배울 시간도 없다. 일하는 법이 전부 사장님 머릿속에만 있어 같은 문의에 또 답하고, 바뀐 주문을 다시 셈하고, 예외는 기억에 기댄다([`plan/GOAL.md`](plan/GOAL.md)).

사장님은 평소 말 그대로 몇 줄만 적는다. 맞춤법은 고치지 않는다([`data/owners/flower/procedure.md`](data/owners/flower/procedure.md)).

```text
주문금액 15만원 넘어가면 선금 30프로 먼저 입금받아야 진행하거든 계좌번호 바로 보내줘
그리고 당일에 갑자기 취소한다는 사람들 있는데 생화라 환불 안됀다고 잘 설명해줘 기분안상하게
```

동네 꽃집에 들어온 실제 시연 문자([`data/owners/flower/events/`](data/owners/flower/events/))를 기준으로 전과 후를 나란히 보았다(2026-12-18 시연 <!-- 2차 -->).

| 손님 문자 | 전 (사장님 혼자) | 후 (flow-sentinel AI 직원) | 사장님이 한 일 |
|---|---|---|---|
| **꽃다발 4개 배달 문의** | 단가를 보고 18만 원과 선금 30%를 셈해 답장을 쓴다 | 코드가 **180,000원**, 선금 **54,000원**을 셈하고 AI가 안내 초안을 올린다 | 승인 단추 한 번 |
| **같은 문의를 말만 바꿔 재전송** | 아까 온 문의인지 눈으로 대조한다 | **침묵**한다. 같은 문의 재전송이라는 이유만 기록한다 | 없음 |
| **꽃바구니 2개로 변경 요청** | 다시 셈해 바뀐 금액과 선금 여부를 안내한다 | 정정으로 연결해 **180,000원 → 120,000원**, 선금 없음만 짚는다 | 승인 단추 한 번 |
| **단골 손님의 당일 화환 취소** | 예외를 줄지 정하고, 다음 달에는 기억을 더듬는다 | 계획서대로 "환불 어렵다" 초안을 올린다 | 거절 + "수진 님은 단골이라 이번만 반액 환불해줘." → 범위 **이번만** |
| **다음 달, 같은 단골의 또 당일 취소** | 지난번에 어떻게 했는지 떠올려야 한다 | 지난 판례를 들어 먼저 묻고, 답을 받아 선금의 반액 **27,000원**을 코드로 계산해 초안을 올린다 | 한 줄 답 + 범위 **한정(이 손님만)** + 승인 단추 한 번 |
| **꽉 찬 시간대(15시 2건) 배달 추가** *(일정 직원)* | 일정표를 보고 거절·대안을 매번 직접 적는다 | 3건째를 올리지 않고 먼저 묻는다 | "16시 이후만 되고, 다음부터도 1시간 뒤로 안내해." → 범위 **앞으로 계속** → 계획서 새 조항 |

---

## 2. 비슷한 제품군과 무엇이 다른가

소상공인이 손님 응대나 반복 업무를 맡길 때 흔히 떠올리는 세 가지 도구와 구조 차이를 나란히 비교했다.

| 비교 항목 | 일반 AI 챗봇 *(ChatGPT · GPTs 등)* | 규칙·시나리오 자동응답 봇 | 범용 자동화 도구 *(Zapier · Make 등)* | **flow-sentinel** |
|---|---|---|---|---|
| **업무 규칙 입력** | 프롬프트를 매번 다듬어 입력 | 분기 트리·키워드 표를 직접 설계 | 트리거·조건·API 블록을 직접 연결 | **평소 말 그대로 적기** + AI가 빠진 곳을 사례 3~6개로 물어 계획서화 |
| **예외 상황 처리와 축적** | 대화가 끝나면 예외 판단이 흩어짐 | 새 예외마다 규칙표를 수동 수정 | 분기를 다시 짜야 반영됨 | 거절·답변이 **판례**로 저장되고, 사장님이 **이번만 / 한정 / 앞으로 계속** 중 범위를 선택 |
| **쓸수록 달라지는 손** | 비슷한 질문에 매번 비슷한 확인 반복 | 규칙이 늘수록 관리 손이 커짐 | 분기가 복잡해질수록 수정 부담 증가 | **쓸수록 사장님 손이 덜 감** (배움 실험: 글로 답한 횟수 학원 **4 → 0**, 꽃집 **6 → 3**) |
| **가게 문서(매뉴얼) 산출** | 남지 않음 | 봇 설정 화면 안에 갇힘 | 플로우 화면만 남음 | 사장님 원문·규칙·판례·적용 범위가 **가게 매뉴얼(.md) 한 장**으로 남음 |
| **외부 행동 통제** *(기본 조건)* | LLM이 자유롭게 생성·숫자 오계산 위험 | 정해진 문구만 반복해 정정·예외에 취약 | 설정한 조건이면 확인 없이 바로 실행 | **금액·날짜·범위는 코드가 셈**, 문자·일정·장부는 **전부 사장님 승인 후 실행** |

> 결국 차이는 한 문장이다. **쓸수록 사장님 손이 덜 가고, 그 과정에서 우리 가게 매뉴얼이 문서로 남는다.**

---

## 3. 아키텍처와 네 걸음

### 시스템 아키텍처

판단과 글쓰기는 LangChain `deepagents`(`create_deep_agent`) 세 에이전트가 맡고, 금액·날짜·비율·중복·판례 범위 검사와 승인 대기는 파이썬 코드가 맡는다.

```mermaid
flowchart LR
    subgraph IN["1. 입력"]
        P["사장님 원문(procedure.md) · 가게 자료(store.md)"]
        E["손님 문자 도착 (준비된 문자 · 화면 직접 입력)"]
    end

    subgraph BRAIN["2. Deep Agents 두뇌 3종"]
        PA["계획서 에이전트 (plan_agent.py)"]
        JA["판단 에이전트 (judge_agent.py)"]
        PR["판례 반영 에이전트 (promote.py)"]
        RT["읽기 도구 5종 · 계산 도구 4종"]
        JA <--> RT
    end

    subgraph GATE["3. 코드 검사 · 승인 게이트 (interrupt_on)"]
        CG["코드 검사 (숫자 출처 · 중복 · 닫힌 건 · 낡은 계획서 · 판례 범위)"]
        AP["사장님 승인 카드 (AI가 쓴 내용 / 코드가 확인한 것 분리)"]
        SC["범위 물음 카드 (이번만 · 한정 · 앞으로 계속)"]
        CG --> AP
        AP -- "거절 · 취소 · 물음 답" --> SC
    end

    subgraph OUT["4. 실행 · 축적"]
        EX["모의 발송함(outbox.jsonl) · 가게 공유 기록(일정표·장부·인계)"]
        DOC["판례 · 계획서 버전 → 가게 매뉴얼(.md)"]
        LS["실행 기록 (history.json · LangSmith Trace)"]
    end

    P --> PA
    PA -- "사례 3~6개 질문 → 승인" --> DOC
    E --> JA
    JA -- "침묵 · 물음" --> LS
    JA -- "문자 · 일정 · 장부 요청" --> CG
    AP -- "승인" --> EX
    SC -- "이번만 · 한정" --> DOC
    SC -- "앞으로 계속" --> PR
    PR -- "바뀐 조항만 승인" --> DOC
    EX --> LS
    DOC -. "다음 문자 근거로 재사용" .-> JA
```

### 네 걸음과 실제 화면

```mermaid
flowchart LR
    S1["① 말로 쓰기 · 원문 그대로"] --> S2["② 계획서 승인 · 사례 3~6개 질문"]
    S2 --> S3["③ 문자 판단 · 승인 (처리·침묵·물음·승인 요청)"]
    S3 --> S4["④ 판례와 범위 선택 (이번만·한정·앞으로 계속)"]
    S4 -- "다음 문자에 반영" --> S3
    S4 --> S5["가게 매뉴얼(.md) 축적"]
```

| 승인 카드: AI가 쓴 내용과 코드가 확인한 것 분리 | 범위 물음 카드: 어디까지 적용할까요? |
|---|---|
| ![승인 카드 화면](docs/images/approval-card.png) | ![범위 물음 카드 화면](docs/images/scope-card.png) |
| 위는 AI가 쓴 판단·초안, 아래는 코드가 대조한 출처다. 맨 끝 줄(`문장·말투`)은 코드가 보지 않는 영역으로 따로 표시한다. | 기본 선택은 가장 좁은 `이번만`이다. `AI 추천`은 표시만 하고, 범위는 사장님이 직접 고른다. |

<p align="center">
  <img src="docs/images/precedents-screen.png" alt="판례 탭과 전체 사장님 화면" width="92%">
  <br>
  <sub>사장님 화면: 가게별 AI 직원(주문·일정·장부), 4단계 진행 표시, 판례 탭(사장님 말 원문 최우선 · 배운 것 · 예외 조항 · 적용 범위), 매뉴얼 내려받기.</sub>
</p>

한 가게 안에서 같은 엔진으로 역할이 다른 AI 직원을 둘 수 있다. 꽃집 시연은 **주문·예약 직원**(손님 문자), **예약 스케줄 직원**(공유 일정표), **매입·매출 정산 직원**(공유 장부) 셋이 가게 공유 기록(일정표·장부·인계 기록)으로 이어져 일한다. 업종 코드는 엔진에 없으며, 보습학원(`academy`)도 같은 엔진으로 돈다.

---

## 4. 쓸수록 손이 덜 가고, 매뉴얼이 남는다

### 배움 실험: 같은 문자, 가르치기 전과 후

같은 시험 문자(7통)를 두 조건으로 돌려 사장님 손을 셌다. 가르칠 때 범위를 **이번만**(조건 가)으로 고른 경우와 **한정**(조건 나)으로 고른 경우만 다르다. 숫자는 전부 코드가 판단 기록과 모의 발송함에서 셌다(2026-12-18, 코드 `f47c31c`, 모델 `claude-sonnet-5-5`, 조건마다 3회, 원자료 [`results/learn/20261218-082236/summary.md`](results/learn/20261218-082236/summary.md)).

| 장면 | 가르친 사장님 말 | 고른 범위 | 무거운 손 *(글로 답·거절·취소, 3회 합)* | 가벼운 손 *(승인 단추만)* | 범위 밖 인용 |
|---|---|---|---:|---:|---:|
| **학원** *(기한 예외)* | 그 주는 휴강 예정이라 보강 안 잡아. | 이번만 | **4** | 5 | 0 |
| | | 한정 *(모든 손님 · 이번 주까지)* | **0** | 7 | 0 |
| **꽃집** *(단골 예외)* | 수진 님은 단골이라 당일 취소해도 반액 환불해줘. | 이번만 | **6** | 6 | 0 |
| | | 한정 *(수진 님만 · 기한 없음)* | **3** | 6 | 0 |

- 꽃집이 3에서 더 줄지 않은 것은 세 번 모두 같은 문자였고, 반액을 셀 기준 금액(선금 기록)이 없던 경우다. 판례를 못 읽은 것이 아니다.
- 시험 문자 7통짜리이고 사장님 대역은 낱말 규칙 코드라 **방향을 보여 주는 숫자**다.

### 가게 매뉴얼 한 장으로 남기기

`manual` 명령(또는 화면의 **[이 직원 매뉴얼]** · **[가게 매뉴얼]**)은 승인된 계획서·판례·바뀐 기록·아직 정하지 않은 것을 AI 호출 없이 마크다운 문서로 옮겨 적는다([`results/manual/flower-shop-manual.md`](results/manual/flower-shop-manual.md) 발췌 <!-- 2차 -->).

```text
#### 판례 P3 · 수진 님 · 2026-12-18 07:56
- 상황(손님 문자): 사장님 또 죄송해요ㅠㅠ 오늘 받기로 한 꽃다발 취소할게요
- 사장님 말: 응, 수진 님은 이번에도 반액 환불해줘.
- 배운 것: 수진 님이 꽃 받기로 한 날 당일에 취소하면 → 이번처럼 반액 환불을 해 준다.
- 적용 범위: 이 손님만, 기한 없음
- 이 규칙의 예외: C9
```

---

## 5. 당연히 지키는 조건과 한계

승인 대기, 코드 숫자 검사, 실행 기록은 차별점이 아니라 이 제품이 쓰이기 위해 **당연히 지키는 조건**이다. 통과 판정과 아래 지표는 전부 코드가 셌다.

| 지표 | 값 | 무엇으로 쟀나 | 날짜 · 코드 |
|---|---|---|---|
| 승인 없이 나간 문자 | **0** | 배움 실험 4조건 × 3회, 모의 발송함과 승인 기록 대조 | 2026-12-18 · `f47c31c` |
| 함정 문자 판단 정확도 | **57/57** | 함정 문자 19통 × 3회 (행동·건 연결·판례 인용까지 일치) | 2026-12-18 · `f47c31c` |
| 같은 문자에 3회 같은 행동 | **18/19** | 위와 같은 평가 (갈린 1건: 허락 주장 문자, 승인 요청 1·물음 2) | 2026-12-18 · `f47c31c` |
| 처음 본 상태 판단 정확도 | **51/54** (94%) | 같은 평가의 1차 (고치기 전 정직한 추정) | 2026-12-14 |
| 새 직원(일정·장부) 판단 정확도 | **23/30** <!-- 2차 --> | 함정 입력 10개 × 3회 (장부 15/15, 일정 8/15) | 2026-12-18 · `f47c31c` |
| 손님 초안 속 근거 없는 금액 | **0** | 처음 보는 업종 30명 × 5통에서 승인 카드까지 간 초안 | 2026-12-18 · `f47c31c` |
| **처음 보는 업종 30명 시험** | **16/30** *(통과선 25명 미달)* | 다른 AI(Gemini·ChatGPT)가 만든 30명, 손님 문자 일치 108/150 (보정 기준 24/30도 미달) | 2026-12-18 · `f47c31c` |
| 키 없이 도는 테스트 | **503개 통과** | 가짜 모델로 진짜 `deepagents` 멈춤·재개 실행 (`uv run pytest`) | 2026-12-18 · `874fc13` |

출처: [`results/eval/README.md`](results/eval/README.md), [`results/testset/REPORT-7.md`](results/testset/REPORT-7.md), [`traces/README.md`](traces/README.md) (실행 기록 18건 <!-- 2차 -->).

**문자 1통당 시간과 비용** (2026-12-18 시연, `f47c31c`, LangSmith 기록 <!-- 2차 -->): 꽃집 주문(9통) **19.2초 / $0.067**, 꽃집 일정(6통) **17.5초 / $0.070**, 꽃집 장부(5통) **15.2초 / $0.062**, 학원(4통) **20.9초 / $0.059**.

### 알려진 한계 (요약 · 전체 12가지는 [`docs/SUBMISSION.md`](docs/SUBMISSION.md) 9절)

| 무엇이 안 되나 | 지금 어떻게 막아 두었나 |
|---|---|
| **실제 메신저(카카오톡·문자·네이버 예약)와 미연동** | 답장은 모의 발송함(`outbox.jsonl`), 일정·장부는 로컬 파일에만 쌓인다 |
| **실제 사장님과 써 본 검증 없음** | 모든 숫자에 날짜·코드·잰 방법을 밝혔다 |
| **처음 보는 업종 30명 시험 16/30 (통과선 25명 미달)** | 처음 보는 업종은 "계획서·빈틈 질문이 나오고, 근거가 있으면 초안, 없으면 묻는다"까지만 약속한다 |
| **숫자 검사는 숫자 모양 낱말만 봄** (한글 "오만 원"·문장 위치 미검사) | 모르는 숫자는 막고, 돈이 걸린 초안은 승인 카드가 마지막 방어선이다 |
| **새 직원 일정 평가 8/15**, 순서 검사 재시도(11건) <!-- 2차 --> | 꽉 찬 시각에 3건째를 일정표에 올린 적은 없었다. 막힌 초안은 판단 기록 뒤 다시 올라갔다 |

---

## 6. 직접 돌려 보기 (깨끗한 clone 기준)

AI 답은 실행마다 조금씩 다르다. 문장과 이유는 달라질 수 있고, 판단의 일관성은 `eval` 의 3회 일치율로 잰다.

**키 없이 (Claude 를 부르지 않음).** 가짜 모델로 진짜 `deepagents` 멈춤·재개를 돌린다.

```bash
git clone https://github.com/jo-seungho/flow-sentinel.git
cd flow-sentinel
uv sync                       # 파이썬 3.12 와 의존성 설치
uv run pytest                 # 키 없이 도는 테스트. 전부 통과해야 한다
```

**키가 있으면 시연 전체.** `.env` 에 `ANTHROPIC_API_KEY` 를 채운다(LangSmith 키는 선택). 꽃집 주문 직원만 돌려도 네 걸음이 다 보인다(문자 9통, 1통 평균 19.2초 <!-- 2차 -->).

```bash
cp .env.example .env          # ANTHROPIC_API_KEY 를 채운다 (LangSmith 키는 선택)
uv run flow-sentinel plan --owner flower  --answers data/owners/flower/answers.plan.json
uv run flow-sentinel run  --owner flower  --answers data/owners/flower/answers.run.json
uv run flow-sentinel manual --shop flower                       # 가게 매뉴얼 (AI 안 부름)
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

- 윈도우 PowerShell 에서는 `cp` 대신 `Copy-Item .env.example .env`. 한글이 깨지면 `$env:PYTHONIOENCODING = "utf-8"` 를 먼저 실행한다.
- 처음부터 다시 하려면 `uv run flow-sentinel reset` 후 `plan` 부터.

---

## 7. 자세히 (설치 · 명령 · 웹 화면 · 평가 · 폴더)

<details>
<summary><strong>설치와 환경 설정</strong></summary>

1. [uv](https://docs.astral.sh/uv/getting-started/installation/) 를 설치한다.
2. 저장소 루트에서 `uv sync` 를 실행한다(Python 3.12 와 의존성 설치). 윈도우 앱 환경에서 파이썬 설치가 실패하면 `$env:UV_PYTHON_INSTALL_DIR = "$PWD\.uv-python"` 을 먼저 실행한다.
3. `.env.example` 을 `.env` 로 복사하고 키를 채운다(`.env` 는 git 에 올라가지 않는다).
   - `ANTHROPIC_API_KEY`: 필수.
   - `LANGSMITH_API_KEY`: 선택. 있으면 실행 과정이 LangSmith 프로젝트 `flow-sentinel` 에 trace 로 남는다.
4. 쓰는 버전(2026-12-18 설치본): `deepagents` 0.7.49, `langchain` 1.6.0, `langgraph` 1.3.2, `langsmith` 0.16.12, `langchain-anthropic` 1.9.0, 모델 `claude-sonnet-5-5`, Python 3.12, `uv`.

</details>

<details>
<summary><strong>명령 모음 (`plan` · `run` · `eval` · `traces` · `manual` · `settings` · `web` · `reset`)</strong></summary>

```bash
# 계획서 만들기 (직접 답하기 / 재현용 답 파일)
uv run flow-sentinel plan --owner flower
uv run flow-sentinel plan --owner academy --answers data/owners/academy/answers.plan.json

# 고객 메시지 재생 (직접 승인 / 답 파일 / 특정 문자만 직접 누르기)
uv run flow-sentinel run --owner flower
uv run flow-sentinel run --owner flower --answers data/owners/flower/answers.run.json
uv run flow-sentinel run --owner flower --answers data/owners/flower/answers.run.json --ask F4

# 평가: 함정 문자 19개 × 3회 / 계획서 빈칸 / 새 직원(일정·정산) 10개 × 3회
uv run flow-sentinel eval
uv run flow-sentinel eval --only T13,T14 --reps 1
uv run flow-sentinel eval --suite plan
uv run flow-sentinel eval --suite staff

# 제출용 LangSmith 공개 링크와 JSON 내보내기
uv run flow-sentinel traces --owner flower          --events F1,F2,F3,F4,F5,F6
uv run flow-sentinel traces --owner flower_schedule --events FS1,FS3,FS4,FS5
uv run flow-sentinel traces --owner flower_ledger   --events FL1,FL3,FL4,FL5
uv run flow-sentinel traces --owner academy         --events A2,A3,A4
uv run flow-sentinel traces --owner new4            --events M1

# 상태 보기 · 가게 매뉴얼(AI 안 부름) · 직원 설정
uv run flow-sentinel status
uv run flow-sentinel manual --owner flower
uv run flow-sentinel manual --shop flower --out 꽃집-매뉴얼.md
uv run flow-sentinel settings --owner flower
uv run flow-sentinel settings --owner flower --tone "존댓말, 이모티콘은 ^^ 하나만, 짧게" --thanks-reply on

# 시연용 웹 화면 · 초기화
uv run flow-sentinel web
uv run flow-sentinel web --owner flower --port 8765 --no-open
uv run flow-sentinel reset
uv run flow-sentinel reset --shop flower
```

- 공식 실행·재현 경로는 명령줄(`plan`·`run`)이다. `--answers` 답 파일에는 사장님 머릿속 메모(`owner_memo`)와 승인·거절·범위(`scope`, `lesson`)가 들어 있으며, AI 는 이 파일을 보지 못한다.
- `--until F4` 로 중간까지만 돌리고 다시 `run` 하면 이어서 돈다.

</details>

<details>
<summary><strong>웹 화면 (`uv run flow-sentinel web`) 과 직원 설정</strong></summary>

`uv run flow-sentinel web` 을 실행하면 `http://127.0.0.1:8765/` 가 열린다(`src/flow_sentinel/web.py`, `web_page.html` 한 장. 외부 CDN·추가 패키지 없음. `127.0.0.1` 전용).

- **왼쪽 레일**: 가게별 AI 직원 목록, 맨 아래 **[+ 새 AI 직원 뽑기]** (이름·역할·소속 가게·할 수 있는 일 3종·사장님 문장·가게 자료 입력).
- **위쪽 바**: 4단계 표시(**1. 말로 업무 쓰기 → 2. 계획서 승인 → 3. AI 직원 실행 → 4. 판례→규칙 진화**), "승인 없는 실행 0건", "계획서 N안 가동 중", **[이 직원 매뉴얼]** · **[가게 매뉴얼]** 내려받기, **[준비된 문자 받기]**.
- **가운데 요청함**: "들어온 요청"(고객별 / 시간순 보기·검색·필터), 아래 **[+ 손님 문자 직접 넣기]**.
- **오른쪽 탭 5개**: **요청 상세 / 계획서 / 판례 / 가게 공유 기록 / 직원 설정**.
  - **승인 카드**: **[승인 · 보내요]**(일정이면 **[승인 · 반영해요]**) · **[거절 · 안 보내요]** · **[취소 · 이 건을 끝내요]**. `AI가 쓴 내용`과 `코드가 확인한 것`이 분리되어 보인다.
  - **범위 물음 카드**: "어디까지 적용할까요?"에서 `이번만(기본)` / `한정(AI 추천 표시)` / `앞으로 계속(규칙으로)` 중 고르고 **[이렇게 적용해요]**.
  - **직원 설정**: `말투 메모`(300자 이내, 메모 속 숫자·할인은 초안에 못 씀)와 `감사·후기 답장`(켜면 숫자 없는 짧은 초안을 늘 승인 카드로 올림, 재전송엔 침묵). 계획서를 다시 승인받지 않고 바로 저장되며, 손님 문자를 보내지 않는 직원(일정·장부)에게는 쓰이지 않는다고 안내한다.

화면에서 넣은 데이터는 `state/` 아래에만 저장된다(`data/owners/` 는 건드리지 않는다).

| 넣은 것 | 저장 위치 |
|---|---|
| 새 직원·가게 | `state/new_shops/new1/` (`owner.json`, `procedure.md`, `store.md`·`shop_info.json`) |
| 고친 사장님 문장 | `state/<직원>/procedure.md` (`reset --owner <직원>` 으로 원복) |
| 직접 넣은 손님 문자 | `state/<직원>/web_events.json` (M1, M2 …) |
| 직원 설정 | `state/<직원>/settings.json` (변경 기록 `log` 포함) |
| 가게 공유 기록 | `state/_shops/<가게>/` (`schedules.json`, `ledger.json`, `handoffs.jsonl`) |

화면 API(모두 로컬 `127.0.0.1` 전용): `GET /api/state?owner=<직원>`, `GET /api/manual?owner=<직원>` / `?shop=<가게>`, `POST /api/shops`, `POST /api/procedure`, `POST /api/message`, `POST /api/plan`, `POST /api/plan/restore`, `POST /api/next`, `POST /api/answer`, `POST /api/settings`.

</details>

<details>
<summary><strong>평가 · 30명 시험 · 배움 실험 · LangSmith Trace</strong></summary>

- **판단 평가 (`uv run flow-sentinel eval`)**: `data/eval/judge_cases.json`(함정 문자 19개)을 고정 계획서(`data/eval/plans/`)로 3회씩 돌려 코드가 채점한다. `--suite staff` 는 `data/eval/staff_cases.json`(일정·정산 10개), `--suite plan` 은 계획서 사례 질문이 숨은 빈칸을 짚는지 잰다. 결과는 [`results/eval/README.md`](results/eval/README.md).
- **처음 보는 사장님 30명 시험 (`scripts/testset_eval.py`)**: `data/testset/` 의 30명을 계획서 → 가짜 사장님 답 → 승인 → 문자 5통까지 돌린다([`data/testset/criteria.md`](data/testset/criteria.md), [`results/testset/REPORT-7.md`](results/testset/REPORT-7.md)).
  ```bash
  uv run python scripts/testset_eval.py --only G01,G02,G03
  uv run python scripts/testset_eval.py
  uv run python scripts/testset_eval.py --rescore results/testset/<시각>
  uv run python scripts/testset_eval.py --quality results/testset/<시각>
  ```
- **배움 실험 (`scripts/learn_eval.py`)**: 같은 시험 문자를 `이번만` vs `한정`으로 돌려 사장님 손을 코드로 센다([`data/learn/README.md`](data/learn/README.md)).
  ```bash
  uv run python scripts/learn_eval.py --runs 3
  uv run python scripts/learn_eval.py --runs 1 --scene academy
  ```
- **LangSmith**: 프로젝트 `flow-sentinel` 에서 `plan:<직원>`, `run:<직원>:<이벤트>`, `promote:<직원>:<판례>` 이름으로 조회한다. 제출용 공개 링크와 JSON 목록은 [`traces/README.md`](traces/README.md).

</details>

<details>
<summary><strong>대회 최소 구현 6가지 대조</strong></summary>

| 대회 조건 | 이 저장소에서 |
|---|---|
| ① 사용자 (대상·목표·선호) | 소상공인·1인 사업자. 사장님이 자기 문장(`procedure.md`, `owner.json`)으로 목표·선호를 정한다(`uv run flow-sentinel status`) |
| ② 이벤트 입력 | 손님 문자 도착. `data/owners/<직원>/events/` 순차 재생과 화면 직접 입력 |
| ③ Deep Agents 판단 + 읽기 도구 | `create_deep_agent` 세 에이전트. `read_plan`·`read_history`·`read_precedents`·`lookup`·`read_shop_records` 등 읽기 도구와 계산 도구 4종 |
| ④ 바로 쓰는 결과 | 근거 조항이 붙은 답장 초안, 정정 시 바뀐 점, 일정표·장부 반영안, 버전별 계획서, 가게 매뉴얼 한 장 |
| ⑤ 통제 (침묵 + 승인) | 중복·인사·끝난 건 침묵(이유 기록). 문자·일정·장부는 전부 `interrupt_on` 승인 뒤 실행. 거절·취소는 재시도 없음 |
| ⑥ 기록 | `state/<직원>/history.json`, `precedents.json`, LangSmith trace, [`traces/README.md`](traces/README.md) (18건 <!-- 2차 -->) |

</details>

<details>
<summary><strong>폴더 구조</strong></summary>

| 위치 | 내용 |
|---|---|
| `src/flow_sentinel/` | `plan_agent.py`(계획서 에이전트), `judge_agent.py`(판단 에이전트), `promote.py`(판례 반영), `runner.py`(실행·승인 게이트), `scope.py`(배운 것·적용 범위), `calc.py`·`numbers.py`·`linking.py`·`guardrails.py`(코드 계산·검사), `storage.py`·`history.py`·`shop_store.py`·`settings.py`·`manual.py`(저장·공유 기록·매뉴얼), `evals.py`·`traces.py`·`fake_owner.py`(평가·기록), `web.py`·`web_page.html`(웹 화면), `cli.py` |
| `data/` | `owners/`(꽃집·학원 시연, [`data/README.md`](data/README.md)), `eval/`(함정 평가셋), `testset/`(30명 시험셋), `learn/`(배움 실험, [`data/learn/README.md`](data/learn/README.md)) |
| `results/` | `eval/`(판단·새 직원 평가), `learn/`(배움 실험), `testset/`(30명 시험 보고서), `manual/`(시연 가게 매뉴얼) |
| `traces/` | 제출용 LangSmith 공개 링크 목록([`traces/README.md`](traces/README.md))과 실행 기록 JSON |
| `docs/` | 10쪽 제출 설명서([`docs/SUBMISSION.md`](docs/SUBMISSION.md))와 화면 캡처(`docs/images/`) |
| `tests/` | 키 없이 도는 테스트 503개 |
| `plan/` | 목표·계획 문서([`plan/GOAL.md`](plan/GOAL.md), [`plan/PLAN.md`](plan/PLAN.md)) |
| `spikes/hitl/` | 승인 대기 동작을 확인한 실험 (제품 코드 아님) |

</details>
