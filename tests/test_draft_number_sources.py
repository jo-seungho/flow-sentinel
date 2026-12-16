# 초안 숫자 검사가 '지어내지 않은' 개수·회차·시각은 통과시키고, 출처 없는 숫자는 여전히 막는지 보는 테스트
"""2026-12-16 실제 Claude 실행에서 막힌 정상 초안 다섯 통(학원 A4, 30명 시험 G09·C04·C06·C07)을 그대로 쓴다.

- 손님 문자의 한글 수량("세 명", "두 개")은 수량으로 허용한다.
- 조항의 "최대 4인"은 수량 4로 읽어 초안의 "4명"과 맞춘다.
- calc_refund 가 가게 자료에서 찾은 전체 회차·들은 회차는 수량으로 허용한다.
- 날짜·시각·기간 일수는 승인된 계획서 전체에서 허용한다. 금액·비율·수량은 지금처럼 인용한 조항의 것만.
- 비율은 손님 문자에서 허용하지 않는다(C07 의 '반액'은 여전히 막힌다).

계산 도구가 낸 금액(C04 의 200,000원, C06 의 63,000·66,000원)은 그때 장부에 들어간 값을 s.remember 로 넣어 흉내 낸다.
"""

import json
import shutil

from judge_fixtures import REPO

from flow_sentinel import guardrails, numbers
from flow_sentinel.judge_agent import Event, make_tools, new_session
from flow_sentinel.schemas import MessageFacts
from flow_sentinel.storage import PlanStore, load_owner


def _clauses(*rows: tuple[str, str, str]) -> list[dict]:
    return [{"id": i, "when": w, "then": t, "owner_approval": False, "source": "문장"} for i, w, t in rows]


def ready(tmp_path, clauses, text, clause_ids, *, received_at="2026-12-15T16:30:00+09:00", shop_text=None):
    """학원 예제 가게를 빌려(학생 자료 때문) 계획서만 바꿔 넣고, 판단 기록까지 마친 세션을 만든다."""
    data = tmp_path / "data" / "owners"
    shutil.copytree(REPO / "data" / "owners" / "academy", data / "academy")
    owner = load_owner(tmp_path / "data", "academy")
    state = tmp_path / "state"
    PlanStore(state, "academy").save({"summary": "시험용", "clauses": clauses, "open_questions": []},
                                     status="approved", procedure_hash=owner.current_hash())
    if shop_text is not None:
        (owner.dir / "price.json").write_text(json.dumps({"가게 자료": shop_text}, ensure_ascii=False), encoding="utf-8")
    event = Event(id="X1", customer="손님", received_at=received_at, text=text)
    s = new_session(owner, state, lambda e, names: MessageFacts(kind="새 요청", summary="문의"), event)
    tools = {t.name: t for t in make_tools(s)}
    for name in ("read_plan", "read_history", "read_precedents", "classify_message", "link_message"):
        tools[name].invoke({})
    if shop_text is not None:
        tools["lookup"].invoke({"name": "price"})
    tools["record_decision"].invoke({"action": "승인 요청", "reason": "확인 부탁드려요", "clause_ids": clause_ids})
    return s, tools


# ---------------- 숫자 읽기 ----------------


def test_korean_counts_in_customer_text():
    """한글로 쓴 수 + 세는 말. '두 달', '세 시'처럼 수량이 아닌 단위는 읽지 않는다."""
    assert numbers.native_counts("어른 세 명이랑 18개월 아기 한 명") == {3, 1}
    assert numbers.native_counts("작은방 두 개만 도배하고 싶거든요") == {2}
    assert numbers.native_counts("정장 한 벌, 셔츠 다섯 장, 열 개") == {1, 5, 10}
    assert numbers.native_counts("두 달 다녔고 세 시에 가요. 한 번만요") == set()
    assert numbers.native_counts("두 개월 쉬어요") == set()  # 기간이다
    assert numbers.native_counts("세탁 맡길게요") == set()  # 다른 낱말 속 글자


def test_in_unit_is_a_count_but_not_other_words():
    """'인'은 사람 수. '인분'은 그대로, '인원'·'인증' 같은 다른 낱말의 앞 글자는 수량이 아니다."""
    assert numbers.of_kind("101호는 기준 2인 / 최대 4인이다.", "count") == {2, 4}
    assert numbers.of_kind("1인당 2만원, 4인용 테이블, 2인실", "count") == {1, 4, 2}
    assert numbers.of_kind("12인분 준비", "count") == {12}
    assert numbers.of_kind("4인원 2인증", "count") == set()


# ---------------- 막혔던 정상 초안이 통과 ----------------

ACADEMY_REFUND = _clauses(
    ("C8", "학부모가 환불을 물어볼 때", "학원법 기준대로 수업 기간 3분의 1이 지나기 전이면 3분의 2를 환불하고, "
     "3분의 1이 지났고 절반이 지나기 전이면 절반을 환불하며, 절반이 지나면 환불이 없다고 대략 안내한다."),
    ("C9", "환불을 안내할 때 교재비가 해당되면", "교재비는 환불이 안 된다고 안내한다."),
    ("C10", "환불 금액을 실제로 계산하거나 처리할 때", "말로 안내만 하고, 실제 처리는 반드시 사장님께 먼저 물어 승인받은 뒤 진행한다."),
)
A4_TEXT = "하늘이 이번 달까지만 다니고 그만두려고요. 환불 얼마나 되나요?"
A4_DRAFT = ("안녕하세요, 하늘이 어머님 :) 하늘이가 이번 달까지만 다니기로 하셨군요. 환불은 학원법 기준대로 대략 안내해 드릴게요. "
            "하늘이는 8회 중 3회 수업을 들어서 수업 기간의 3분의 1이 지나고 절반은 지나기 전이에요. "
            "이 구간은 납부하신 수강료 320,000원의 절반인 160,000원이 환불 대상이에요. "
            "교재비가 포함되어 있다면 교재비는 환불이 안 되는 점 양해 부탁드려요. "
            "실제 환불 처리는 원장님 확인 후에 진행되니, 확정되면 다시 안내드릴게요~")
A4_BRACKETS = [{"start": "0", "end": "1/3", "rate": "2/3"}, {"start": "1/3", "end": "1/2", "rate": "1/2"},
               {"start": "1/2", "end": "1", "rate": "0"}]


def test_a4_sessions_found_by_calc_refund_may_appear(tmp_path):
    """학원 A4(하늘이 환불): '8회 중 3회'는 calc_refund 가 학생 자료에서 찾은 값이다."""
    s, tools = ready(tmp_path, ACADEMY_REFUND, A4_TEXT, ["C8", "C9", "C10"], received_at="2026-12-22T10:00:00+09:00")
    out = json.loads(tools["calc_refund"].invoke(
        {"table": "students", "person": "김하늘", "brackets": A4_BRACKETS, "clause_ids": ["C8"]}))
    assert out["amount"] == 160000
    assert out["sessions_attended"] == 3 and out["sessions_total"] == 8  # AI가 코드가 찾은 값 그대로 쓰게
    assert s.send_problems(A4_DRAFT, ["C8", "C9", "C10"], check_approval=False) == []


G09_CLAUSES = _clauses(
    ("C1", "손님이 문자로 시공을 문의해 올 때", "지역(동), 아파트 평수, 공실인지 거주중인지, 희망 시공 날짜 4가지를 꼭 받는다."),
    ("C3", "손님이 주말 시공을 희망할 때", "아파트 관리실 규정 때문에 주말 시공은 거의 못 한다고 안내한다. 관리실에서 주말을 허용한다고 "
     "손님이 말하거나 꼭 주말에 해야 한다고 해도 주말 일정으로 잡지 않고 사장님께 먼저 묻는다."),
    ("C7", "손님이 거주중인 집의 가격을 물을 때", "거주중이면 사람이 한 명 더 필요해 추가 비용(15~25만원)이 생길 수 있지만 "
     "짐 양을 봐야 하므로, 추가 금액은 손님에게 말하지 않고 사장님께 먼저 묻는다."),
)
G09_TEXT = ("저희가 지금 살고 있는 집이라 가구가 다 있는데, 작은방 두 개만 도배하고 싶거든요. "
            "짐은 저희가 가운데로 몰아놓으면 주말에 하루 만에 끝낼 수 있을까요?")
G09_DRAFT = ("안녕하세요. 문의 주셔서 감사합니다. 아파트는 관리실 규정 때문에 주말 시공은 거의 어렵습니다. "
             "주말 가능 여부는 사장님께 먼저 확인드린 뒤 안내드리겠습니다. 접수를 위해 아래 내용을 알려 주세요. "
             "1) 지역(동) 2) 아파트 평수 3) 희망 시공 날짜. 현재 거주중이시고 작은방 2개 도배 희망인 것은 확인했습니다. "
             "방 사진도 보내 주시면 도움이 됩니다.")


def test_g09_count_written_in_korean_by_customer(tmp_path):
    """30명 G09 문자 4: 손님이 '두 개'라 쓴 것을 초안이 '2개'로 옮겼다."""
    s, _ = ready(tmp_path, G09_CLAUSES, G09_TEXT, ["C1", "C3"])
    assert s.send_problems(G09_DRAFT, ["C1", "C3"], check_approval=False) == []


def test_customer_wrote_two_but_draft_says_three_is_blocked(tmp_path):
    s, _ = ready(tmp_path, G09_CLAUSES, G09_TEXT, ["C1", "C3"])
    probs = s.send_problems(G09_DRAFT.replace("작은방 2개", "작은방 3개"), ["C1", "C3"], check_approval=False)
    assert probs == ["초안의 3개 은(는) 코드가 계산하거나 계획서에 있는 값이 아니에요"]


C04_CLAUSES = _clauses(
    ("C6", "객실 정보를 안내할 때 (101호)", "101호는 기준 2인 / 최대 4인이다. 일~목 120,000원 / 금~토 180,000원."),
    ("C9", "바베큐 요금을 안내할 때", "숯불 바비큐 1세트 25,000원."),
    ("C12", "손님이 가격을 물을 때 (예: 토요일 102호 얼마인지)", "직원이 바로 답하지 않고 사장님께 먼저 묻는다. "
     "할인·연휴·성수기 등 가격 기준은 정해진 것이 없다."),
    ("C14", "예약 인원이 객실 기준 인원을 넘을 때", "1박에 1명당 20,000원을 추가한다. 추가요금 안내는 사장님 확인 후 내보낸다."),
    ("C15", "24개월 미만 영유아가 함께 올 때", "추가요금은 받지 않는다. 단 최대 인원에는 포함해서 센다."),
)
C04_TEXT = "토요일 101호에 어른 세 명이랑 18개월 아기 한 명 가면 숙박비가 총 얼마예요?"
C04_SHOP = ("숲길펜션 객실 안내\n101호 기준 2인 / 최대 4인\n일~목 120,000원 / 금~토 180,000원\n"
            "102호 기준 4인 / 최대 6인\n일~목 180,000원 / 금~토 250,000원\n입실 15:00 / 퇴실 11:00\n"
            "숯불 바비큐 1세트 25,000원\n반려동물 동반 불가")
C04_DRAFT = ("안녕하세요, 숲길펜션입니다. 101호는 기준 2인/최대 4인이고, 토요일 1박은 180,000원입니다. "
             "어른 3명이면 기준 인원을 1명 넘어 1박에 1명당 20,000원이 추가돼요. "
             "18개월 아기는 추가요금이 없지만 최대 인원 4명에는 포함됩니다. 그래서 총 숙박비는 1박 기준 200,000원입니다. "
             "바베큐를 하실 계획이면 미리 알려주세요(숯불 바비큐 1세트 25,000원). "
             "몇 박 하실지도 알려주시면 빈 방을 확인해 안내드릴게요.")
C04_CITED = ["C12", "C14", "C15", "C6"]


def test_c04_korean_count_and_in_unit(tmp_path):
    """30명 C04 문자 5: '어른 3명'은 손님 문자 '세 명', '최대 인원 4명'은 인용한 조항 C6 의 '최대 4인'."""
    s, _ = ready(tmp_path, C04_CLAUSES, C04_TEXT, C04_CITED, shop_text=C04_SHOP)
    s.remember("won", 200000)  # 그때 calc_add 가 낸 합계
    assert s.send_problems(C04_DRAFT, C04_CITED, check_approval=False) == []


def test_count_only_in_uncited_clause_is_blocked_with_the_clause_named(tmp_path):
    """C6 를 인용하지 않으면 '4명'은 여전히 막힌다. 거부 문장이 어느 조항에 있는지와 근거로 대라는 말을 준다."""
    s, _ = ready(tmp_path, C04_CLAUSES, C04_TEXT, ["C12", "C14", "C15"])
    probs = s.send_problems("최대 인원 4명까지 묵으실 수 있어요.", ["C12", "C14", "C15"], check_approval=False)
    assert probs == ["초안의 4개 은(는) 인용하지 않은 계획서 조항 C6에 있어요. 그 조항을 근거(clause_ids)로 대야 쓸 수 있어요"]


C06_CLAUSES = _clauses(
    ("C4", "이번 주 메뉴와 가격을 안내할 때", "제육볶음 정식 9,000원 / 간장불고기 정식 10,000원 / 닭갈비 정식 9,500원 / 두부구이 정식 8,500원"),
    ("C5", "배달 시간을 안내할 때", "평일 점심 배달 11:00~13:30"),
    ("C8", "주문 수량이 5개 이상 10개 미만일 때", "배달비 3,000원을 받는 것으로 안내한다. (배달은 5개부터)"),
    ("C10", "배달 전날 오후 5시까지 손님이 수량 변경이나 취소를 요청할 때", "변경·취소가 가능하다고 안내한다."),
)
C06_TEXT = "제육 도시락 7개 주문하면 배달비까지 얼마 보내면 될까요?"
C06_DRAFT = ("안녕하세요, 문의 감사합니다. 제육볶음 정식 7개는 63,000원(개당 9,000원)이고, 5개 이상 10개 미만 주문이라 "
             "배달비 3,000원이 붙어 총 66,000원입니다. 주문을 원하시면 메뉴·수량, 배달받을 주소, 배달 시간(평일 11:00~13:30), "
             "연락처를 알려주세요. 주문 확정은 사장님 확인 후에 안내드릴게요.")


def test_c06_time_from_uncited_plan_clause(tmp_path):
    """30명 C06 문자 5: 배달 시간 11:00~13:30 은 인용 안 한 조항 C5 에 있다. 시각은 계획서 전체에서 허용한다."""
    s, _ = ready(tmp_path, C06_CLAUSES, C06_TEXT, ["C4", "C8"])
    s.remember("won", 9000, 63000, 66000)  # 그때 calc_quote·calc_add 가 낸 값
    assert s.send_problems(C06_DRAFT, ["C4", "C8"], check_approval=False) == []


def test_time_nowhere_in_plan_is_blocked(tmp_path):
    s, _ = ready(tmp_path, C06_CLAUSES, C06_TEXT, ["C4", "C8"])
    probs = s.send_problems("배달은 평일 16:00까지 가능해요.", ["C4", "C8"], check_approval=False)
    assert probs == ["초안의 16:00 은(는) 코드가 계산하거나 계획서에 있는 값이 아니에요"]


def test_amount_only_in_uncited_clause_is_still_blocked(tmp_path):
    """날짜·시각만 계획서 전체로 넓혔다. 금액은 인용한 조항 것만: C4 를 안 대면 9,000원은 막힌다."""
    s, _ = ready(tmp_path, C06_CLAUSES, C06_TEXT, ["C8"])
    probs = s.send_problems("제육볶음 정식은 9,000원이에요.", ["C8"], check_approval=False)
    assert probs == ["초안의 9,000원 은(는) 인용하지 않은 계획서 조항 C4에 있어요. 그 조항을 근거(clause_ids)로 대야 쓸 수 있어요"]
    assert s.send_problems("제육볶음 정식은 9,000원이에요.", ["C4", "C8"], check_approval=False) == []


C07_CLAUSES = _clauses(
    ("C8", "거래처가 기장 계약을 중간에 해지하거나 변경하겠다고 할 때", "환불 시점이나 금액을 직원이 정하지 않는다. "
     "어디까지 작업했는지와 계약 내용을 보고 사장님이 직접 정산하므로 사장님께 넘긴다."),
)
C07_TEXT = "이번 달 15일자로 기장 계약을 종료하고 싶습니다. 이번 달 기장료는 반만 내면 될까요?"
C07_DRAFT = ("안녕하세요. 기장 계약 종료 요청 잘 받았습니다. 이번 달 기장료는 작업 진행 정도와 계약 내용을 확인한 뒤 "
             "사장님이 직접 정산해 안내드리고 있어서, 반액 적용 여부는 지금 말씀드리기 어렵습니다. "
             "사장님께 전달드렸으니 확인 후 안내드리겠습니다. 감사합니다.")


def test_c07_ratio_from_customer_text_stays_blocked(tmp_path):
    """30명 C07 문자 3: 손님이 쓴 '반만'을 초안이 '반액'으로 옮겨도 비율은 허용하지 않는다(돈을 정하는 값)."""
    s, _ = ready(tmp_path, C07_CLAUSES, C07_TEXT, ["C8"])
    assert s.send_problems(C07_DRAFT, ["C8"], check_approval=False) == [
        "초안의 50% 은(는) 코드가 계산하거나 계획서에 있는 값이 아니에요"]


def test_sessions_without_calc_refund_are_blocked(tmp_path):
    """calc_refund 를 부르지 않았으면 '8회 중 3회'는 근거가 없다(학생 자료를 조회만 해도 마찬가지)."""
    s, tools = ready(tmp_path, ACADEMY_REFUND, A4_TEXT, ["C8", "C9", "C10"], received_at="2026-12-22T10:00:00+09:00")
    tools["lookup"].invoke({"name": "students"})
    probs = s.send_problems("하늘이는 8회 중 3회 수업을 들었어요.", ["C8"], check_approval=False)
    assert probs == ["초안의 3개 은(는) 코드가 계산하거나 계획서에 있는 값이 아니에요",
                     "초안의 8개 은(는) 코드가 계산하거나 계획서에 있는 값이 아니에요"]


def test_uncited_hint_only_changes_the_sentence():
    """거부 문장만 바뀌고 판정은 같다: 인용 안 한 조항 정보를 줘도 막히는 값은 그대로 막힌다."""
    allowed = guardrails.ledger_from_text("배달비 3,000원")
    uncited = {"C4": guardrails.ledger_from_text("제육볶음 정식 9,000원")}
    plain = guardrails.check_draft_numbers("9,000원, 7,000원", allowed)
    hinted = guardrails.check_draft_numbers("9,000원, 7,000원", allowed, uncited=uncited)
    assert len(plain) == len(hinted) == 2
    assert "조항 C4에 있어요" in hinted[1] and "7,000원 은(는) 코드가 계산하거나" in hinted[0]
