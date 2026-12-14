"""판단 테스트 공용: 진짜 예제 데이터(data/owners)를 임시 폴더로 복사하고, 승인된 계획서를 직접 넣는다.

계획서는 평가와 같은 고정 계획서(data/eval/plans)다. 사장님 문장(procedure.md)을 옮긴 시험용 값이고, 진짜 plan 실행 결과가 아니다.
"""

import json
import shutil
from pathlib import Path

from flow_sentinel.judge_agent import load_events, make_tools, new_session
from flow_sentinel.schemas import MessageFacts
from flow_sentinel.storage import PlanStore, load_owner

REPO = Path(__file__).resolve().parents[1]


def _plan(shop: str) -> dict:
    """평가와 같은 고정 계획서(data/eval/plans). '_note' 같은 설명 칸은 뺀다."""
    doc = json.loads((REPO / "data" / "eval" / "plans" / f"{shop}.json").read_text(encoding="utf-8"))
    return {k: v for k, v in doc.items() if not k.startswith("_")}


FLOWER_PLAN = _plan("flower")
ACADEMY_PLAN = _plan("academy")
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
