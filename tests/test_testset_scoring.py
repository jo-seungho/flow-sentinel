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
