# 예제 데이터

`owners/<가게>/` 하나가 사장님 한 명이다. 엔진은 업종을 모르고, 차이는 이 폴더 안에만 있다.

| 파일 | 내용 |
|---|---|
| `owner.json` | 화면에 보일 이름 |
| `procedure.md` | 사장님이 말로 쓴 업무 절차. `<!-- -->` 주석은 AI에게 안 보이고 절차 해시에도 안 들어간다 |
| `hidden_gaps.json` | 사장님 문장에 빠진 빈칸(자기가 적음). **AI에게 안 보여준다**(읽기 도구 `lookup` 도 이 파일은 막는다). 사례 질문이 이걸 짚는지 평가할 때 쓴다 |
| `answers.plan.json` | `plan --answers` 재현용. 사장님 머릿속 메모(`owner_memo`)와 승인/거절 순서(`reviews`) |
| `answers.run.json` | `run --answers` 재현용. 이벤트 번호별 사장님 답(승인 / 거절 / 취소와 사유). AI에게 안 보여준다(`lookup` 도 막음) |
| `stock.json` / `timetable.json`, `students.json` | 읽기 도구가 조회할 사실 데이터 (2단계부터 사용). 숫자는 시연용 고정값 |
| `events/NN_<번호>.json` | 고객 메시지 한 통 = 이벤트 하나. `run` 이 파일 이름 순서대로 재생한다. `scene` 은 사람용 장면 설명이라 에이전트에게 안 보여준다. 번호는 `plan/PLAN.md` 5절 장면 표와 같다 |

`procedure.md` 두 개는 자기가 직접 쓴 사장님 메모 원문이다(맞춤법 틀린 것도 의도). 바꾸면 절차 해시가 달라져 기존 계획서가 stale 로 표시된다.
`answers.plan.json` 의 메모는 Claude 초안을 자기가 확인·수정한 것이다(12/11).
