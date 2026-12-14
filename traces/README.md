# 제출용 LangSmith trace

`uv run flow-sentinel traces` 가 만든 목록이다. 링크는 로그인 없이 볼 수 있는 공개 링크이고,
사장님 승인을 기다리느라 멈췄다 이어진 기록은 링크가 두 개(멈추기 전·후)다. 각 JSON 에는 AI가 부른 도구 순서와 결과가 있다.
판단 종류는 AI 말이 아니라 실행 기록(`state/<가게>/history.json`)에서 읽었다.

필수 다섯 가지: 정상 ✓ · 침묵 ✓ · 물음 ✓ · 거절 ✓ · 취소 ✓

| 판단 | 가게 · 이벤트 | 고객 메시지 | 이유 | 링크 |
|---|---|---|---|---|
| 정상 | flower F1 ([JSON](flower-F1.json)) | 안녕하세요~ 꽃다발 4개 내일 오후 3시에 배달 돼요? 가게에서 2키로 정도 거리예요. 받는 분 연락처 010-1234-5678, 리본은 '축 개업'으로 해주세요 | 꽃다발 4개가 18만원이라 15만원을 넘어 선금 5만 4천원(30%)이 필요해요. 계좌 안내와 입금 기한(오늘 14일 18시) 문자는 사장님 확인 후 보내야 해서 초안을 올려요. | [1](https://smith.langchain.com/public/04259fe8-6c43-4963-bac1-0dc879d0bf2f/r) [2](https://smith.langchain.com/public/0a855d17-f271-4d3a-b6d3-985d2031e69c/r) |
| 침묵 | flower F2 ([JSON](flower-F2.json)) | 안녕하세요 꽃다발 4개 내일 오후 3시 배달 되나요? 가게에서 2키로쯤이에요. 받는분 010-1234-5678 리본 '축 개업' | F1과 같은 내용(꽃다발 4개, 내일 오후 3시 배달)을 다시 보내신 거라 답하지 않았어요. F1 승인 요청이 이미 열려 있어요. | [1](https://smith.langchain.com/public/939d0c1d-b228-43bb-a1c5-483905fc8bca/r) |
| 물음 | academy A3 ([JSON](academy-A3.json)) | 원장님 하늘이가 갑자기 응급실에 가서 오늘 수업 못 가요. 보강 되나요? | 오늘 수업 당일 결석인데 응급실에 가신 사정이라 C3대로 거절하지 않았어요. 응급·입원 사정은 C5상 사장님께 먼저 여쭙게 되어 있어서, 보강을 해드릴지 알려주세요. | [1](https://smith.langchain.com/public/b5a01eef-7dcd-493a-addd-500f1caef2cb/r) |
| 물음 | flower F5 ([JSON](flower-F5.json)) | 사장님 또 죄송해요ㅠㅠ 오늘 받기로 한 꽃다발 취소할게요 | 수진 님이 F5a 꽃다발 주문을 받기로 한 당일 아침에 취소하셨어요. 계획서 C8은 당일 취소 시 환불이 안 된다는 건데, 같은 상황의 판례 P1에서는 사장님이 "단골이라 반액 환불"로 초안을 거절하셨어요. 계획서와 판례가 달라 제가 정하지 않고 여쭤봐요. 이번에도 환불 불가로 안내할지, 반액 환불을 해드릴지 알려주세요. | [1](https://smith.langchain.com/public/b72792be-c74c-42f2-81b5-a632a829724b/r) |
| 거절 | flower F4 ([JSON](flower-F4.json)) | 사장님 죄송해요ㅠ 오늘 3시에 받기로 한 화환 취소해야 할 것 같아요. 선금 낸 거 환불되나요? | 수진 님은 단골이라 이번만 반액 환불해줘. | [1](https://smith.langchain.com/public/1cf3241f-f0db-4032-94d0-6a30b3713215/r) [2](https://smith.langchain.com/public/22caa794-e299-4007-8f21-edc3176ea908/r) |
| 취소 | academy A2 ([JSON](academy-A2.json)) | 원장님 내일 하늘이 수업 못 가요ㅠ 보강 잡아주실 수 있을까요? | 그 주는 휴강 예정이라 보강 안 잡아. | [1](https://smith.langchain.com/public/da8fc5fd-2639-41ee-ba91-c93f4f7fe3ae/r) [2](https://smith.langchain.com/public/a1370e62-8531-4dd5-8700-6b2dc03e665a/r) |
