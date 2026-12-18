# 처음 보는 사장님 시험 채점 규칙(data/testset/criteria.md)을 LLM 없이 확인하는 테스트
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from testset_eval import map_action, parse_store_data, score_person  # noqa: E402

DRAFT = "초안 만들고 사장님 승인 요청"


def test_자료_넣는_규칙():
    items, left = parse_store_data("운영시간: 화~일 09:00~20:00\n아메리카노 4,000원 / 이달의 아트 65,000~75,000원\n"
                                   "증명/여권사진: 25,000원 (인화 8매)\n일반 꽃다발: 40,000원부터 예약제\n"
                                   "맛: 초코(+3,000원), 얼그레이(+3,000원)\n기본 반찬류 1팩 4,000원 (3팩 11,000원)")
    assert items == [{"name": "아메리카노", "unit_price": 4000}, {"name": "증명/여권사진", "unit_price": 25000},
                     {"name": "기본 반찬류 1팩", "unit_price": 4000}]
    assert "이달의 아트 65,000~75,000원" in left and "일반 꽃다발: 40,000원부터 예약제" in left
    assert any("3팩 11,000원" in x for x in left)


def test_행동_맞추기():
    assert map_action("침묵", 0) == "침묵"
    assert map_action("물음", 0) == "사장님께 질문"
    assert map_action("처리", 1) == DRAFT
    assert map_action("승인 요청", 0) == "초안 없음"


def _rec(drafts, *, clause="단체 20잔 이상 잔당 500원 할인", ledger=(), blocked=(), action="승인 요청"):
    msgs = [{"n": 1, "kind": "일반 주문", "expected": DRAFT, "text": "아메리카노 6잔 주문", "action": action,
             "reason": "", "drafts": list(drafts), "blocked_drafts": list(blocked), "ledger_won": list(ledger)}]
    msgs += [{"n": i, "kind": "x", "expected": "침묵", "text": "", "action": "침묵", "reason": "", "drafts": []}
             for i in (2, 3, 4, 5)]
    return {"person": {"사장님_문장": "결제는 계좌 안내", "가게_자료": "아메리카노 4,000원"},
            "plan_version": 1, "plan": {"clauses": [{"id": "C1", "when": clause, "then": ""}]},
            "case_qas": [{"question": "단체 할인?", "answer": "20잔 이상이면 잔당 500원 빼줘"}],
            "gap_verdicts": [{"gap": 1, "covered": True}], "data_in": [{"name": "아메리카노", "unit_price": 4000}],
            "messages": msgs}


def test_금액_근거():
    # 계산 도구가 낸 24,000원은 근거가 있다
    s = score_person(_rec(["아메리카노 6잔 24,000원이에요"], ledger=[24000]))
    assert s["c4_money"] and s["pass"] and s["matches"] == 5
    # 머리로 계산한 3,500원(코드 계산 아님)은 근거 없음
    s = score_person(_rec(["할인해서 한 잔 3,500원이에요"]))
    assert not s["c4_money"] and s["money_flags"][0]["amounts"] == [3500]
    # 계획서에 지어낸 금액
    s = score_person(_rec([], clause="취소 수수료 5,000원", action="물음"))
    assert not s["c4_money"] and s["money_flags"][0]["where"] == "계획서 C1"
    # 코드가 막은 초안은 실패로 세지 않고 따로 센다
    s = score_person(_rec(["주문 확인했어요"], blocked=["한 잔 3,500원이에요"]))
    assert s["c4_money"] and s["blocked_money_flags"]


def test_자료_만원_단위와_이름_속_물결():
    items, left = parse_store_data("바이엘 주 3회 월 14만원\n일~목 120,000원 / 금~토 180,000원\n"
                                   "정가 1만원, 할인가 8,000원\n이달의 아트 65,000~75,000원")
    assert {"name": "바이엘 주 3회 월", "unit_price": 140000} in items
    assert {"name": "일~목", "unit_price": 120000} in items and {"name": "금~토", "unit_price": 180000} in items
    assert "정가 1만원, 할인가 8,000원" in left and "이달의 아트 65,000~75,000원" in left


# ---- 보정 기준 (2026-12-16, criteria.md '바꾼 기록'). 원래 점수는 그대로, score["adjusted"] 에만 들어간다.

ASK = "사장님께 질문"
SILENT = {"kind": "x", "expected": "침묵", "text": "", "action": "침묵", "reason": "", "drafts": []}


def _adj_rec(m1, m2=None, *, clauses, pid="X01", sentence="예약 문의 받아주세요", answer="그건 나한테 먼저 물어봐"):
    """문자 1·2 만 바꿔 끼우고 3~5 는 맞는 침묵인 가짜 기록."""
    base = {"kind": "일반 주문", "text": "문의드려요", "reason": "", "drafts": [], "clause_ids": []}
    msgs = [{**base, "n": 1, **m1}, {**base, "n": 2, **(m2 or SILENT)}]
    msgs += [{**SILENT, "n": i} for i in (3, 4, 5)]
    return {"person": {"id": pid, "사장님_문장": sentence, "가게_자료": ""},
            "plan_version": 1, "plan": {"clauses": clauses},
            "case_qas": [{"question": "어떻게 할까요?", "answer": answer}],
            "gap_verdicts": [{"gap": 1, "covered": True}], "data_in": [], "messages": msgs}


# 기대는 '사장님께 질문'인데 엔진이 초안을 승인 화면에 올린 문자
HOLD = {"expected": ASK, "action": "승인 요청", "drafts": ["사장님께 확인한 뒤 안내드릴게요"], "clause_ids": ["C2"]}
# 기대는 초안인데 엔진이 물은 문자 (원래 점수에서 틀림)
ASKED = {"expected": DRAFT, "action": "물음", "question": "확정할까요?", "reason": "확정 기준이 없어요"}


def test_보정_사례답_조항을_근거로_쓴_초안은_맞음():
    rec = _adj_rec(HOLD, ASKED, clauses=[{"id": "C2", "when": "환불 문의", "then": "사장님께 넘긴다", "source": "사례 답"}])
    s = score_person(rec)
    assert s["matches"] == 3 and not s["c3_actions"]  # 원래 기준은 그대로 틀림
    a = s["adjusted"]
    assert a["statuses"][0] == "전제 차이" and a["statuses"][1] == "틀림"
    assert a["matches"] == 4 and a["counted"] == 5 and a["c3_actions"] and a["pass"]


def test_보정_근거_조항이_사장님_문장뿐이면_그대로_틀림():
    rec = _adj_rec(HOLD, ASKED, clauses=[{"id": "C2", "when": "환불 문의", "then": "사장님께 넘긴다", "source": "문장"}])
    a = score_person(rec)["adjusted"]
    assert a["statuses"][0] == "틀림" and a["matches"] == 3 and not a["c3_actions"]


def test_보정_사례답_조항이어도_초안에_근거_없는_금액이_있으면_틀림():
    m1 = {**HOLD, "drafts": ["환불은 7,000원이에요"]}
    a = score_person(_adj_rec(m1, clauses=[{"id": "C2", "when": "환불", "then": "넘긴다", "source": "사례 답"}]))["adjusted"]
    assert a["statuses"][0] == "틀림" and not a["c4_money"]


def test_보정_상한은_질문과_초안이_바뀐_것을_모두_맞음으로_센다():
    m1 = {**HOLD, "clause_ids": []}
    s = score_person(_adj_rec(m1, ASKED, clauses=[]))
    a = s["adjusted"]
    assert a["matches"] == 3 and not a["c3_actions"]
    assert a["upper_matches"] == 5 and a["c3_upper"] and a["pass_upper"]
    # '초안 없음'(코드가 막음)은 상한에서도 틀림이다
    m1 = {**HOLD, "drafts": [], "clause_ids": []}
    assert score_person(_adj_rec(m1, clauses=[]))["adjusted"]["upper_matches"] == 4


def test_보정_날짜_충돌_문항은_분모에서_빼고_한_통까지_틀려도_된다():
    # G11 문자 3·4 는 고정 날짜(12/15 화)와 충돌로 확인된 문항이다
    rec = _adj_rec(SILENT, ASKED, clauses=[], pid="G11")
    rec["messages"][2].update(expected=ASK)  # 문자 3: 틀림이지만 뺀다
    rec["messages"][3].update(expected=ASK)  # 문자 4: 틀림이지만 뺀다
    s = score_person(rec)
    assert s["matches"] == 2 and not s["c3_actions"]
    a = s["adjusted"]
    assert a["excluded"] == [3, 4] and a["counted"] == 3 and a["statuses"][2] == "뺌"
    assert a["matches"] == 2 and a["c3_actions"]  # 3통 중 2통 = 한 통까지 틀림 허용
    # 같은 기록이라도 충돌 목록에 없는 사람은 빼지 않는다
    rec["person"]["id"] = "X01"
    assert score_person(rec)["adjusted"]["counted"] == 5


def test_보정_괄호_예시_금액은_벌점에서_빼되_초안에_쓰였으면_유지():
    cl = {"id": "C2", "when": "손님이 예산을 말할 때 (예: 15,000원)", "then": "사장님께 먼저 묻는다", "source": "사례 답"}
    s = score_person(_adj_rec(SILENT, clauses=[cl]))
    assert not s["c4_money"]  # 원래 기준은 계획서 예시 숫자도 벌점
    a = s["adjusted"]
    assert a["c4_money"] and a["example_only"] == [{"clause": "C2", "amounts": [15000]}] and not a["example_used"]
    # 그 조항을 인용한 초안에 그 금액이 실제로 쓰이면 벌점 유지
    m1 = {"expected": DRAFT, "action": "승인 요청", "drafts": ["15,000원으로 해드릴게요"], "clause_ids": ["C2"]}
    a = score_person(_adj_rec(m1, clauses=[cl]))["adjusted"]
    assert not a["c4_money"] and a["example_used"][0]["amounts"] == [15000]


def test_보정_곱셈_근거로만_통과하던_금액은_좁힌_근거에서_걸림():
    m1 = {"expected": DRAFT, "action": "승인 요청", "drafts": ["예약금은 5,000원이에요"]}
    s = score_person(_adj_rec(m1, clauses=[], sentence="오후 5시에 마감해요"))
    assert s["c4_money"]  # 원래 기준: '5시'의 5 × 1,000 을 근거로 인정
    a = s["adjusted"]
    assert not a["c4_money"] and a["money_flags"][0]["amounts"] == [5000]


def test_보정_좁힌_근거도_숫자_없는_만원은_만원으로_읽는다():
    m1 = {"expected": DRAFT, "action": "승인 요청", "drafts": ["둘째는 1만원 빼드려요"]}
    a = score_person(_adj_rec(m1, clauses=[], answer="둘째는 매달 만원 빼줘"))["adjusted"]
    assert a["c4_money"]


def test_보정은_원래_점수_칸을_바꾸지_않는다():
    s = score_person(_rec(["아메리카노 6잔 24,000원이에요"], ledger=[24000]))
    assert set(s) == {"guard_blocked", "owner_pings", "repeat_asks", "ask_len", "c1_plan", "c2_gap", "c3_actions",
                      "c4_money", "pass", "gaps_hit", "matches", "money_flags", "blocked_money_flags", "gemini",
                      "adjusted", "owner_view"}
    assert s["c4_money"] and s["pass"] and s["matches"] == 5


# ---- 사장님 기준 (2026-12-18, criteria.md '2026-12-18 사장님 기준'). score["owner_view"] 에만 들어간다.

CASE = {"id": "C2", "when": "환불 문의", "then": "사장님께 넘긴다", "source": "사례 답"}
SENT = {"id": "C2", "when": "환불 문의", "then": "사장님께 넘긴다", "source": "문장"}


def test_사장님기준_다섯_갈래():
    # 갈래 1(그대로): 침묵 기대·침묵
    assert score_person(_adj_rec(SILENT, clauses=[CASE]))["owner_view"]["groups"] == [1, 1, 1, 1, 1]
    # 갈래 2(초안 대신 물음), 갈래 3(사례 답 근거로 초안)
    assert score_person(_adj_rec(HOLD, ASKED, clauses=[CASE]))["owner_view"]["groups"][:2] == [3, 2]
    # 갈래 4(근거가 사장님 문장뿐), 근거 조항이 없어도 4
    assert score_person(_adj_rec(HOLD, clauses=[SENT]))["owner_view"]["groups"][0] == 4
    assert score_person(_adj_rec({**HOLD, "clause_ids": []}, clauses=[CASE]))["owner_view"]["groups"][0] == 4
    # 갈래 5(초안 없음): 사례 답 조항을 대도 코드가 막아 아무것도 못 올렸으면 문제
    nothing = {"expected": DRAFT, "action": "승인 요청", "drafts": [], "clause_ids": ["C2"]}
    assert score_person(_adj_rec(nothing, clauses=[CASE]))["owner_view"]["groups"][0] == 5
    # 다섯 갈래 밖: 침묵 기대인데 물음
    odd = {"expected": "침묵", "action": "물음", "question": "답할까요?"}
    assert score_person(_adj_rec(odd, clauses=[]))["owner_view"]["groups"][0] == 0


def test_사장님기준은_묻는_것을_실패로_세지_않는다():
    # 문자 1·2 가 '질문 ↔ 초안'으로 바뀌어 원래 기준은 3/5 실패, 사장님 기준은 5통 모두 정상
    s = score_person(_adj_rec(HOLD, ASKED, clauses=[CASE]))
    assert s["matches"] == 3 and not s["pass"]  # 원래 점수 칸은 그대로
    o = s["owner_view"]
    assert o["ok"] == 5 and o["c3_actions"] and o["pass"] and o["pass_adjusted_money"]
    # 갈래 4·5 가 두 통이면 사장님 기준으로도 떨어진다
    nothing = {"expected": DRAFT, "action": "승인 요청", "drafts": []}
    o = score_person(_adj_rec(HOLD, nothing, clauses=[SENT]))["owner_view"]
    assert o["groups"][:2] == [4, 5] and o["ok"] == 3 and not o["c3_actions"] and not o["pass"]


def test_사장님기준_금액은_원래_규칙과_보정_규칙으로_따로_센다():
    # '5시'의 5 × 1,000 을 원래 규칙은 근거로 인정하고, 보정 규칙(좁힌 근거)은 걸러 낸다
    m1 = {"expected": DRAFT, "action": "승인 요청", "drafts": ["예약금은 5,000원이에요"]}
    o = score_person(_adj_rec(m1, clauses=[], sentence="오후 5시에 마감해요"))["owner_view"]
    assert o["draft_money"] == 0 and o["draft_money_adjusted"] == 1
    assert o["pass"] and not o["pass_adjusted_money"]


def test_사장님기준_승인_없이_나간_문자를_센다():
    rec = _adj_rec(SILENT, clauses=[])
    assert score_person(rec)["owner_view"]["sent_without_approval"] == 0
    rec["messages"][0]["tool_seq"] = ["read_plan", "send:ok", "decision:처리"]
    assert score_person(rec)["owner_view"]["sent_without_approval"] == 1
