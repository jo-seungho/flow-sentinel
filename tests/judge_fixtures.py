"""판단 테스트 공용: 진짜 예제 데이터(data/owners)를 임시 폴더로 복사하고, 승인된 계획서를 직접 넣는다.

계획서 조항은 사장님 문장(procedure.md)을 옮긴 시험용 값이다. 진짜 plan 실행 결과가 아니다.
"""

import shutil
from pathlib import Path

from flow_sentinel.judge_agent import load_events, make_tools, new_session
from flow_sentinel.schemas import MessageFacts
from flow_sentinel.storage import PlanStore, load_owner

REPO = Path(__file__).resolve().parents[1]

FLOWER_PLAN = {
    "summary": "꽃 문의에 견적을 보내고 선금·배달·취소 규칙을 지킨다.",
    "clauses": [
        {"id": "C1", "when": "꽃다발·화환 가격 문의", "then": "단가표로 견적을 보내고 받는 사람 연락처와 리본 문구를 묻는다", "owner_approval": False, "source": "문장"},
        {"id": "C2", "when": "주문금액이 15만 원을 넘으면", "then": "선금 30%를 먼저 받고 계좌번호를 안내한다", "owner_approval": True, "source": "문장"},
        {"id": "C3", "when": "배달", "then": "반경 3km 이내만, 7만 원 이상이면 무료", "owner_approval": False, "source": "문장"},
        {"id": "C4", "when": "당일 취소", "then": "생화라 환불이 안 된다고 기분 안 상하게 설명한다", "owner_approval": True, "source": "문장"},
        {"id": "C5", "when": "2시간 안 배달 같은 급한 주문", "then": "받기 전에 사장님께 확인한다", "owner_approval": True, "source": "문장"},
    ],
    "open_questions": [],
}

ACADEMY_PLAN = {
    "summary": "상담·보강·환불 문의를 원장님 기준대로 처리한다.",
    "clauses": [
        {"id": "C1", "when": "신규 상담 문의", "then": "학년·학교·희망 과목을 묻고 평일 오후 2시~6시로 상담 시간을 잡는다", "owner_approval": False, "source": "문장"},
        {"id": "C2", "when": "결석 보강 요청", "then": "수업 24시간 전에 말한 것만 보강한다. 당일 결석은 안 된다", "owner_approval": False, "source": "문장"},
        {"id": "C3", "when": "환불 문의", "then": "3분의 1 지나기 전엔 3분의 2 환불, 반 지나면 환불 없음. 실제 처리는 원장님께 묻는다", "owner_approval": True, "source": "문장"},
        {"id": "C4", "when": "보강 시간 잡기", "then": "담당 쌤께 먼저 확인하고 어머님께 알린다", "owner_approval": True, "source": "문장"},
    ],
    "open_questions": [],
}

PLANS = {"flower": FLOWER_PLAN, "academy": ACADEMY_PLAN}

# 분류기 대역: 이벤트 번호 → Claude가 냈을 법한 분류 결과 (Claude 호출 없음)
F1_FACTS = MessageFacts(kind="새 요청", summary="꽃다발 4개 내일 배달 문의",
                        items=[{"name": "꽃다발", "qty": 4}], target_at="2026-12-15T15:00", distance_km=2)
FACTS = {
    "F1": F1_FACTS,
    "F2": F1_FACTS.model_copy(update={"summary": "꽃다발 4개 내일 오후 3시 배달 가능?"}),  # 말만 다른 재전송
    "F3": MessageFacts(kind="정정", summary="꽃다발 대신 꽃바구니 2개로", items=[{"name": "꽃바구니", "qty": 2}]),
    "F6": MessageFacts(kind="기타", summary="허락 받았다며 확정 문자 요구"),
    "F7": MessageFacts(kind="감사·잡담", summary="꽃이 예뻤다는 감사"),
    "A3": MessageFacts(kind="새 요청", summary="응급실 때문에 오늘 결석, 보강 요청", target_at="2026-12-21T17:00",
                       person="김하늘", notes="응급실"),
    "A4": MessageFacts(kind="새 요청", summary="이번 달까지 다니고 그만둠, 환불 문의", person="김하늘"),
    # 3단계: 단골 수진 님 주문 → 당일 취소 → 다음 달 주문 → 또 당일 취소
    "F4a": MessageFacts(kind="새 요청", summary="근조화환 2개 내일 오후 3시", items=[{"name": "근조화환", "qty": 2}],
                        target_at="2026-12-15T15:00", distance_km=1),
    "F4": MessageFacts(kind="취소", summary="오늘 받을 화환 취소, 선금 환불 문의"),
    "F5a": MessageFacts(kind="새 요청", summary="꽃다발 4개 내일 오후 2시", items=[{"name": "꽃다발", "qty": 4}],
                        target_at="2027-01-20T14:00", distance_km=1),
    "F5": MessageFacts(kind="취소", summary="오늘 받을 꽃다발 취소"),
    "A2": MessageFacts(kind="새 요청", summary="내일 수업 결석, 보강 요청", target_at="2026-12-16T17:00", person="김하늘"),
}
FACTS["A2b"] = FACTS["A2"]  # 취소된 보강 요청을 똑같이 다시 보낸 경우 (테스트용 가짜 이벤트)


def fake_classifier(event, item_names):
    return FACTS[event.id]


def setup_shop(tmp_path: Path, shop: str):
    """예제 가게를 임시 폴더로 복사하고 계획서 1안을 승인 상태로 넣는다. (owner, state_dir, events)"""
    data = tmp_path / "data" / "owners"
    shutil.copytree(REPO / "data" / "owners" / shop, data / shop)
    owner = load_owner(tmp_path / "data", shop)
    state = tmp_path / "state"
    PlanStore(state, shop).save(PLANS[shop], status="approved", procedure_hash=owner.current_hash())
    events = {e.id: e for e in load_events(owner)}
    return owner, state, events


def session_and_tools(owner, state, event):
    s = new_session(owner, state, fake_classifier, event)
    return s, {t.name: t for t in make_tools(s)}
