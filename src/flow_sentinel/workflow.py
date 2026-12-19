"""이 직원이 일하는 순서: 문자 한 통을 받아 끝낼 때까지의 단계와, 계획서 규칙이 어느 길로 가는지 (화면·매뉴얼 공용).

AI 를 부르지 않는다. 직원의 '할 수 있는 일'(capabilities)과 승인된 계획서만 보고 코드가 그린다.
단계 글은 엔진이 실제로 하는 순서를 그대로 옮긴 것이다(judge_agent.py 의 지시문과 도구, runner.py 의 승인 화면).
엔진 순서를 바꾸면 이 글도 같이 고친다.

갈림(어느 길로 가나)은 엔진의 판단표(check_requests)가 행동을 정하는 기준을 따른다.
- 근거로 댄 조항 중 '사장님 승인' 조항이 있으면 승인 요청, 없으면 처리. 둘 다 내보내기 전에 사장님 승인 화면을 거친다.
- 근거 조항이 없거나 사장님이 정할 것이 남았거나 계획서와 판례가 부딪히면 물음. 계획서의 '아직 정하지 않은 것'(open_questions)이 이쪽이다.
- 같은 문자가 또 왔거나 감사·잡담이면 침묵(사장님이 감사 답장을 켰으면 감사 답장 초안을 승인 요청으로).
업종 낱말은 넣지 않는다. 마지막에 하는 일만 직원의 능력으로 갈린다.
"""

from __future__ import annotations

# 능력 → (만드는 것, 승인되면 하는 일, 그 일의 '…거나' 꼴). 엔진의 쓰기 도구 셋과 같다(judge_agent.WRITE_TOOLS).
_DOES = {
    "send_message": ("손님에게 보낼 답장 초안", "손님에게 문자를 보내요", "손님에게 문자를 보내거나"),
    "record_schedule": ("가게 일정표에 올릴 일정", "가게 일정표에 올려요", "가게 일정표에 올리거나"),
    "record_ledger": ("가게 장부에 적을 내용", "가게 장부에 적어요", "가게 장부에 적거나"),
}


def work_flow(capabilities: list[str] | tuple[str, ...], plan: dict | None, *, settings: dict | None = None,
              stale: bool = False) -> dict:
    """{"steps": [단계 글 …], "route_step": 갈림이 붙는 단계(1부터), "routes": [길 …], "note": 덧붙일 말 또는 None}.
    길마다 {"key", "title", "note", "count"}. count 는 이 계획서에서 그 길로 가는 것의 수(계획서가 없으면 None),
    'silent' 길은 규칙으로 세지 않아 늘 None. key 는 화면 조항 필터와 같은 이름을 쓴다(approval, plain)."""
    caps = [c for c in _DOES if c in capabilities]
    makes = " 또는 ".join(_DOES[c][0] for c in caps) or "할 일"
    does = " ".join([_DOES[c][2] for c in caps[:-1]] + [_DOES[c][1] for c in caps[-1:]]) or "할 일을 해요"
    first = "문자가 오면 계획서, 지난 기록, 사장님 결정(사장님이 전에 정한 것)부터 읽어요."
    if "record_schedule" in caps or "record_ledger" in caps:
        first = "문자가 오면 계획서, 지난 기록, 사장님 결정(사장님이 전에 정한 것), 가게 공유 기록(일정·장부)부터 읽어요."
    steps = [
        first,
        "어떤 문자인지(새 요청·정정·취소·감사) 가르고, 앞서 온 문자와 같은지·이어지는지 확인해요.",
        "금액과 날짜가 필요하면 AI 가 셈하지 않고 프로그램이 계산해요.",
        "손님 요청마다 근거 규칙을 대면, 어느 길로 갈지는 프로그램이 정해요.",
        f"{makes}을 올리면 프로그램이 숫자와 근거를 한 번 더 맞춰 보고, 안 맞으면 되돌려요.",
        f"사장님이 승인하면 {does}. 거절·취소하거나 AI 질문에 답하시면 사장님 결정으로 남아요.",
    ]

    clauses = (plan or {}).get("clauses", []) if plan else []
    n_approval = sum(1 for c in clauses if c.get("owner_approval"))
    open_q = list((plan or {}).get("open_questions", []) or []) if plan else []
    send = "send_message" in caps
    thanks = send and bool((settings or {}).get("thanks_reply"))
    routes = [
        {"key": "approval", "title": "사장님 승인 규칙",
         "note": f"{makes}을 만들어 승인 요청으로 올려요.",
         "count": n_approval if plan else None},
        {"key": "plain", "title": "계획서대로 처리",
         "note": f"{makes}을 만들어요. 그래도 {'내보내기' if send else '반영하기'} 전에 사장님 승인 화면을 거쳐요.",
         "count": len(clauses) - n_approval if plan else None},
        {"key": "ask", "title": "사장님께 먼저 묻기",
         "note": "맞는 규칙이 없거나, 사장님이 정할 것이 남았거나, 계획서와 사장님 결정이 다를 때예요. 계획서에 아직 정하지 않은 것으로 남은 일이 여기로 와요.",
         "count": len(open_q) if plan else None, "items": open_q},
        {"key": "silent", "title": "답하지 않기" if send else "할 일 없음",
         "note": ("같은 문자가 또 왔을 때예요. 감사 문자에는 짧은 답장 초안을 올려요(사장님이 켬)." if thanks
                  else "같은 문자가 또 왔거나 감사·잡담일 때예요. 이유만 기록해요."),
         "count": None},
    ]
    note = None
    if plan is None:
        note = "계획서를 승인받기 전에는 모든 문자를 사장님께 먼저 물어요."
    elif stale:
        note = "사장님 문장이 바뀌어 계획서가 낡았어요. 다시 승인받기 전까지는 답할 문자를 모두 사장님께 먼저 물어요."
    return {"steps": steps, "route_step": 4, "routes": routes, "note": note}
