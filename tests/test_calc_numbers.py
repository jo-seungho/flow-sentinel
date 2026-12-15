"""숫자 뽑기·계산 (순수 코드)."""

from datetime import datetime
from fractions import Fraction as F

from flow_sentinel import calc, linking
from flow_sentinel.numbers import extract, of_kind, ratios


def test_extract_korean_numbers():
    assert of_kind("주문금액 15만원 넘어가면 선금 30프로", "won") == {150000}
    assert ratios("주문금액 15만원 넘어가면 선금 30프로") == {F(3, 10)}
    assert of_kind("선금 5만 4천 원, 합계 180,000원", "won") == {54000, 180000}
    assert ratios("3분의1 지나기전엔 3분의2 돌려주고 반 지나면 환불없다") == {F(1, 3), F(2, 3), F(1, 2)}
    assert ratios("반경 3키로") == set()  # '반경'의 반은 절반이 아니다
    assert of_kind("꽃바구니 2개 12월 15일", "date") == {"12-15"}
    assert of_kind("받는 분 010-1234-5678", "won") == set()


def test_deposit_is_strictly_over_threshold():
    table = [{"name": "A", "unit_price": 50000, "stock": 9}]
    args = dict(distance_km=None, radius_km=3, free_over=70000, deposit_over=150000, deposit_rate=F(3, 10))
    assert calc.quote([{"name": "A", "qty": 3}], table, **args).deposit == 0  # 15만 원 딱이면 없음
    assert calc.quote([{"name": "A", "qty": 4}], table, **args).deposit == 60000


def test_delivery_rules_and_unknown_item():
    table = [{"name": "A", "unit_price": 30000, "stock": 1}]
    q = calc.quote([{"name": "A", "qty": 2}, {"name": "B", "qty": 1}], table, distance_km=5, radius_km=3,
                   free_over=70000, deposit_over=None, deposit_rate=None)
    assert q.delivery == "반경 밖" and len(q.problems) == 2  # 재고 부족 + 없는 품목


def test_refund_brackets():
    b = [calc.Bracket(F(0), F(1, 3), F(2, 3)), calc.Bracket(F(1, 3), F(1, 2), F(1, 2)), calc.Bracket(F(1, 2), F(1), F(0))]
    assert calc.refund(320000, 2, 8, b).amount == 213333
    assert calc.refund(320000, 3, 8, b).amount == 160000
    assert calc.refund(320000, 8, 8, b).amount == 0


def test_time_gap_boundary_and_next_class():
    t = calc.next_weekday_time(datetime.fromisoformat("2026-12-15T11:00:00+09:00"), "수", "17:00")
    assert t.isoformat() == "2026-12-16T17:00:00+09:00"
    assert calc.time_gap(datetime.fromisoformat("2026-12-15T11:00:00+09:00"), t, 24).hours == 30
    assert calc.time_gap(datetime.fromisoformat("2026-12-15T17:00:00+09:00"), t, 24).meets  # 딱 24시간은 된다


def test_duplicate_ignores_wording_but_not_content():
    f = {"kind": "새 요청", "summary": "a", "items": [{"name": "꽃다발", "qty": 4}], "target_at": "2026-12-15T15:00"}
    h = {"cases": {"F1": {"customer": "민지", "status": "열림", "facts_history": [f]}}}
    assert linking.find_duplicate(h, "민지", {**f, "summary": "다른 말"}) == "F1"
    assert linking.find_duplicate(h, "민지", {**f, "items": [{"name": "꽃다발", "qty": 5}]}) is None
    assert linking.find_duplicate(h, "수진", f) is None


# ---------- 실제 실행에서 나온 오탐 (3단계) ----------


def test_slash_dates_are_dates_not_ratios():
    got = extract("12/15(화) 오후 3시에 배달해 드릴게요. 1/20 수요일, 1/3(토)도 돼요")
    assert {n.value for n in got if n.kind == "date"} == {"12-15", "01-20", "01-03"}
    assert not [n for n in got if n.kind == "fraction"]
    fr = extract("1/3 지나기 전엔 2/3 환불, 진도 3/8")
    assert {n.value for n in fr if n.kind == "fraction"} == {F(1, 3), F(2, 3), F(3, 8)}


def test_half_means_ratio_only_for_money():
    """시각·기간·학급의 '반'은 비율이 아니다. 30명 시험 3차 G03-M4: '6시 반 시작은 어려워요' 초안이 1/2로 읽혀 막혔다."""
    not_ratio = ["오후 6시 반 시작은 어려워요", "1시간 반 정도 걸려요", "한 시간 반 뒤에 오세요", "두 달 반 남았어요",
                 "3반 수업은 화요일이에요", "2학년 3반", "A반은 화목 수업이에요", "반 친구들과 같이 와요",
                 "오전 10시 반 수업이에요"]
    for text in not_ratio:
        assert not [n for n in extract(text) if n.kind == "fraction"], text
    ratio = ["선금 반액 환불해 드려요", "절반만 환불돼요", "선금의 반을 돌려드려요", "반만 환불 가능해요",
             # '~할 때'의 '시'는 시각이 아니다. 앞에 수가 있는 시각·기간만 뺀다
             "당일 취소 시 반만 환불돼요", "취소 시 반을 돌려드려요", "환불 시 반만 가능해요", "1년 반이 지나면 반만 환불돼요"]
    for text in ratio:
        assert F(1, 2) in ratios(text), text


def test_sparse_requests_from_same_person_are_not_duplicates():
    h = {"cases": {"A2": {"customer": "김하늘 어머님", "facts_history": [
        {"kind": "새 요청", "items": [], "target_at": None, "person": "김하늘", "distance_km": None}]}}}
    refund = {"kind": "새 요청", "items": [], "target_at": None, "person": "김하늘", "distance_km": None}
    assert linking.find_duplicate(h, "김하늘 어머님", refund) is None


def test_same_time_written_differently_is_same_request():
    from flow_sentinel.linking import fact_key

    a = {"items": [{"name": "꽃다발", "qty": 4}], "target_at": "2026-12-15T15:00", "distance_km": 2}
    b = {"items": [{"name": "꽃다발", "qty": 4}], "target_at": "2026-12-15T15:00:00+09:00", "distance_km": 2.0}
    assert fact_key(a) == fact_key(b)


def test_identical_resend_is_duplicate_even_without_date():
    """평가 T18: 취소된 보강 요청을 글자 그대로 다시 보냄. 날짜가 비어 분류돼도 원문이 같으면 중복."""
    from flow_sentinel.linking import find_duplicate

    text = "원장님 내일 하늘이 수업 못 가요ㅠ 보강 잡아주실 수 있을까요?"
    old = {"kind": "새 요청", "items": [], "target_at": None, "person": "김하늘", "source_text": text}
    h = {"cases": {"S1": {"customer": "김하늘 어머님", "status": "취소", "facts_history": [old]}}}
    new = {**old, "source_text": text.replace(" ", "") + "!!"}
    assert find_duplicate(h, "김하늘 어머님", new) == "S1"
    assert find_duplicate(h, "다른 어머님", new) is None
    other = {**old, "source_text": "하늘이 환불 문의드려요"}  # 이름만 같은 다른 일은 여전히 중복 아님 (A4)
    assert find_duplicate(h, "김하늘 어머님", other) is None


def test_duplicate_skips_only_the_case_this_event_opened():
    """끊긴 뒤 같은 이벤트를 다시 돌릴 때: 그 이벤트가 연 건은 빼고, 다른 건은 전처럼 중복으로 본다."""
    from flow_sentinel.linking import find_duplicate

    f = {"kind": "새 요청", "items": [{"name": "꽃다발", "qty": 4}], "target_at": "2026-12-15T15:00",
         "source_text": "꽃다발 4개 내일 오후 3시"}
    h = {"cases": {"F1": {"customer": "민지", "status": "열림", "facts_history": [f]}}}
    assert find_duplicate(h, "민지", f, skip="F1") is None  # 글자도 사실도 같지만 자기 건
    assert find_duplicate(h, "민지", {**f, "source_text": "다른 말"}, skip="F1") is None
    assert find_duplicate(h, "민지", f, skip="F2") == "F1"  # 다른 이벤트면 중복
    h["cases"]["F1"]["status"] = "종료"
    assert find_duplicate(h, "민지", f, skip="F2") == "F1"  # 끝난 건도 그대로


def test_shift_date_for_deadlines():
    from datetime import datetime

    from flow_sentinel.calc import shift_date

    t = shift_date(datetime.fromisoformat("2026-12-15T15:00:00+09:00"), -1, "18:00")
    assert t.isoformat() == "2026-12-14T18:00:00+09:00"


def test_money_without_won_unit():
    """'선금 9만 3시까지', '선금 90,000' 처럼 원이 없어도 금액이다. 못 뽑으면 초안 검사 없이 지나간다."""
    assert of_kind("선금 9만 3시까지 입금해 주세요", "won") == {90000}
    assert of_kind("선금 90,000 입금해 주세요", "won") == {90000}
    assert of_kind("합계 1,250,000 이에요", "won") == {1250000}
    got = extract("15만 3개 주문이요")
    assert {n.value for n in got if n.kind == "won"} == {150000} and {n.value for n in got if n.kind == "count"} == {3}
    assert of_kind("선금 5만4천 입금해 주세요", "won") == {54000}
    for text in ["010-1234-5678로 연락 주세요", "계좌 110-123-456789", "2026년 12월", "101호로 오세요", "3시에 뵐게요",
                 "1,000개 있어요", "1,500km 거리예요"]:
        assert of_kind(text, "won") == set(), text
    # 초안 검사에서도 걸린다: 코드가 계산한 선금이 54,000원인데 "9만"이라고 쓰면 막힌다
    from flow_sentinel.guardrails import check_draft_numbers
    allowed = {"won": {54000}, "ratio": set(), "count": set(), "date": set()}
    assert check_draft_numbers("선금 9만 3시까지 입금해 주세요", allowed)
    assert check_draft_numbers("선금 90,000 입금해 주세요", allowed)
    assert not check_draft_numbers("선금 54,000 입금해 주세요", allowed)


def _dt(text):
    got = extract(text)
    return {n.value for n in got if n.kind == "date"}, {n.value for n in got if n.kind == "time"}


def test_dates_and_times_in_many_spellings():
    """'15일 오후 3시', '2026-12-16', '10시 반', '저녁 7시'는 전엔 하나도 안 뽑혀 검사 없이 지나갔다."""
    assert _dt("15일 오후 3시에 뵐게요") == ({"??-15"}, {"15:00"})
    assert _dt("2026-12-16 에 배송돼요") == ({"12-16"}, set())
    assert _dt("내일 오전 10시 반에 오세요") == (set(), {"10:30"})
    assert _dt("저녁 7시까지 영업해요") == (set(), {"19:00"})
    assert _dt("3시 30분에 뵐게요") == (set(), {"03:30|15:30"})  # 오전·오후가 없으면 둘 중 하나
    assert _dt("수업은 15:00 시작") == (set(), {"15:00"})
    assert _dt("12월 15일 오후 3시") == ({"12-15"}, {"15:00"})
    for text in ["1시간 반 걸려요", "3일 안에 보내 드려요", "15일 전까지 취소하면 돼요", "24시간 전에 알려 주세요"]:
        assert _dt(text) == (set(), set()), text


def test_draft_date_written_differently_is_still_checked():
    """G13: 막힌 '12/16'을 표기만 바꿔 올리면 통과했다. 어떤 표기든 같은 날짜로 대조한다."""
    from flow_sentinel.guardrails import check_draft_numbers, ledger_from_text

    empty = ledger_from_text("")
    ok = ledger_from_text("")
    ok["date"].add("12-16")
    ok["time"].add("15:00")
    for draft in ["이번 수요일(12/16) 회차", "2026-12-16 회차", "12월 16일 회차", "16일 회차", "2026.12.16 회차"]:
        assert check_draft_numbers(draft, empty), draft
        assert check_draft_numbers(draft, ok) == [], draft
    assert check_draft_numbers("오후 3시에 갈게요", ok) == [] and check_draft_numbers("3시에 갈게요", ok) == []
    assert check_draft_numbers("오후 4시에 갈게요", ok) and check_draft_numbers("오전 3시에 갈게요", ok)
    day_only = ledger_from_text("매달 16일 결제")  # 장부에 달 없는 16일이 있으면 어느 달 16일이든 된다
    assert check_draft_numbers("12월 16일 결제돼요", day_only) == []


def test_half_is_ratio_only_in_money_sentences():
    """'반'은 돈·환불·값을 말하는 문장에서만 1/2 로 읽는다. 금지 낱말을 하나씩 늘리면 끝이 없다
    (전에 '시 + 반'을 막았다가 '취소 시 반만 환불'을 놓쳤다)."""
    not_ratio = ["반 배정 기준은 레벨 테스트예요", "직원이 반을 정해 드려요", "학부모가 반을 이미 말씀하셔서요",
                 "2주 반 남았어요", "다음 시간 반은 쉬어요", "원장님이 반을 정해 주세요"]
    for text in not_ratio:
        assert not [n for n in extract(text) if n.kind == "fraction"], text
    ratio = ["이번 달 반만 내면 돼요", "남은 금액의 반을 돌려드려요", "당일 취소 시 반만 환불돼요"]
    for text in ratio:
        assert F(1, 2) in ratios(text), text
    # 돈 문장 옆에 있어도 다른 문장의 '반'은 비율이 아니다
    assert ratios("반 배정은 레벨 테스트로 해요. 수업료는 30만 원이에요") == set()


def test_count_units_beyond_items():
    """수량 단위가 개·다발·송이뿐이라 '성인 2명 아이 1명', '강아지 3마리'는 아무것도 안 뽑혔다."""
    assert of_kind("성인 2명 아이 1명이요", "count") == {2, 1}
    assert of_kind("강아지 3마리 미용 예약이요", "count") == {3}
    assert of_kind("와인 2병, 3박스, 4상자, 5장, 6잔, 7건, 8회, 9판, 10벌, 11켤레, 12인분", "count") == set(range(2, 13))
    assert of_kind("꽃다발 4개, 장미 10송이", "count") == {4, 10}
    # '분'은 시간과 겹쳐서 수량으로 안 본다. 금액·시각도 수량이 아니다
    assert of_kind("30분 뒤에 도착해요", "count") == set()
    assert of_kind("3시 30분에 2명 갈게요", "count") == {2}
    assert of_kind("15만 3명", "won") == {150000}


def test_half_ratio_not_missed_when_money_word_is_elsewhere():
    """'반만'은 돈 낱말이 없어도 비율이고, 돈 낱말은 앞 문장에 있어도 본다(놓치면 검사 없이 나간다).
    학급 문맥('반 배정', '반을 옮기면')과 다른 낱말 속 글자('자료'의 료, '안내요'의 내요)는 비율로 안 읽는다."""
    for text in ["당일 취소는 반만 가능해요", "환불 문의 주셨네요. 당일 취소는 반만 가능해요.",
                 "환불 규정 안내드려요.\n당일 취소는 반만 돼요"]:
        assert F(1, 2) in ratios(text), text
    for text in ["반 배정 자료를 보내드릴게요", "반 배정은 내일 안내요", "반 변경 시 수강료 차액은 다음 달에 정산해요",
                 "반을 옮기면 교재비는 따로 내셔야 해요"]:
        assert F(1, 2) not in ratios(text), text


def test_number_after_man_is_added_when_it_is_thousands():
    """'1만 5000', '5만 4,000'의 뒤 숫자를 버려 10000·50000으로 틀리게 읽었다. 뒤에 다른 단위가 없는 천 단위면 더한다."""
    assert of_kind("1만 5000 입금해 주세요", "won") == {15000}
    assert of_kind("5만 4,000 입금해 주세요", "won") == {54000}
    assert of_kind("15만 3개 주문이요", "won") == {150000}
    got = extract("선금 9만 3시까지 입금해 주세요")
    assert {n.value for n in got if n.kind == "won"} == {90000} and {n.kind for n in got} == {"won", "time"}
    assert of_kind("선금 5만 1588-9999로 문의", "won") == {50000}  # 뒤 숫자가 번호면 더하지 않는다


def test_count_with_thousands_comma():
    """'1,200명'의 뒷자리 200만 읽었다."""
    assert of_kind("회원 1,200명이 다녀요", "count") == {1200}
    assert of_kind("재고 1,200개 있어요", "count") == {1200}
    assert of_kind("재고 1,200개 있어요", "won") == set()


def test_midnight_twelve():
    """'밤 12시'가 낮 12시로 읽혔다. 밤·새벽 12시는 00:00, 낮·오후 12시는 12:00."""
    assert _dt("밤 12시까지 영업해요")[1] == {"00:00"}
    assert _dt("새벽 12시에 문 닫아요")[1] == {"00:00"}
    assert _dt("낮 12시에 오세요")[1] == {"12:00"}
    assert _dt("오후 12시에 오세요")[1] == {"12:00"}
