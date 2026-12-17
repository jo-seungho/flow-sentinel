# 예제 데이터

`owners/<가게>/` 하나가 사장님 한 명이다. 엔진은 업종을 모르고, 차이는 이 폴더 안에만 있다.

| 파일 | 내용 |
|---|---|
| `owner.json` | 화면에 보일 이름, 대회 '사용자 정의' 이름표(`user`: 대상·목표·선호). 원문 `procedure.md` 와 사례 질문 답(`answers.plan.json`)에서 뽑았고 AI에게는 안 보여준다 |
| `procedure.md` | 사장님이 말로 쓴 업무 절차. `<!-- -->` 주석은 AI에게 안 보이고 절차 해시에도 안 들어간다 |
| `store.md` | (있으면) 가게 자료 원문: 가격표·영업시간·휴무·계좌 등을 사장님이 준 글 그대로. 계획서 AI가 문장과 같이 읽고 조항(출처 '가게 자료')으로 옮긴다. 바꾸면 절차 해시도 바뀐다. 꽃집·학원 예제에는 없다 |
| `hidden_gaps.json` | 사장님 문장에 빠진 빈칸(자기가 적음). **AI에게 안 보여준다**(읽기 도구 `lookup` 도 이 파일은 막는다). 사례 질문이 이걸 짚는지 평가할 때 쓴다 |
| `answers.plan.json` | `plan --answers` 재현용. 사장님 머릿속 메모(`owner_memo`)와 승인/거절 순서(`reviews`) |
| `answers.run.json` | `run --answers` 재현용. 이벤트 번호별 사장님 답(승인 / 거절 / 취소와 사유). AI에게 안 보여준다(`lookup` 도 막음) |
| `stock.json` / `timetable.json`, `students.json` | 읽기 도구가 조회할 사실 데이터 (2단계부터 사용). 숫자는 시연용 고정값. 꽃집 `stock.json` 의 `payment` 는 선금 입금 계좌(시연용 가짜 계좌). 초안의 계좌·전화번호는 이 자료나 고객 메시지에 있는 번호여야 보낼 수 있다 |
| `events/NN_<번호>.json` | 고객 메시지 한 통 = 이벤트 하나. `run` 이 파일 이름 순서대로 재생한다. `scene` 은 사람용 장면 설명이라 에이전트에게 안 보여준다. 번호는 `plan/PLAN.md` 5절 장면 표와 같다 |

| 폴더 | 내용 |
|---|---|
| `owners/flower_schedule/` | 꽃집(`shop_id` flower)의 예약 스케줄 직원. 배달 일정을 가게 공유 일정표에 올린다(`record_schedule`). 문자 FS1~FS6, `hidden_gaps.json` 없음. `procedure.md` 는 12/17 초안(자기 확인 전) |
| `owners/flower_ledger/` | 꽃집의 매입·매출 정산 직원. 매출·매입·환불을 가게 공유 장부에 적는다(`record_ledger`). 문자 FL1~FL5, `hidden_gaps.json` 없음. `procedure.md` 는 12/17 초안(자기 확인 전) |

`procedure.md` 두 개는 자기가 직접 쓴 사장님 메모 원문이다(맞춤법 틀린 것도 의도). 바꾸면 절차 해시가 달라져 기존 계획서가 stale 로 표시된다.
`answers.plan.json` 의 메모는 Claude 초안을 자기가 확인·수정한 것이다(12/11).

## 평가셋 (`eval/`)

| 파일 | 내용 |
|---|---|
| `eval/judge_cases.json` | 함정 메시지 19개와 기대 행동. `seed` 는 그 전에 이미 처리된 메시지, `precedents` 는 미리 있는 사장님 판례. AI에게는 고객 메시지만 보인다 |
| `eval/plans/<가게>.json` | 평가·테스트용 고정 계획서. 사장님 문장만 옮겼다(사례 답 조항 없음). 평가는 이걸 승인된 계획서로 놓고 판단 하나만 잰다 |

`testset/` 메모. 2026-12-15: 시험 자료와 실행 기록 13줄에서 처음 예시의 낱말 하나를 '주문'으로 바꿨다. 판단·점수·숫자는 그대로다.
