"""계획서 저장·절차 해시·stale 감지 (LLM 없음)."""

from flow_sentinel.storage import (
    PlanStore,
    load_owner,
    plan_status,
    procedure_hash,
    reset_owner,
)


def test_hash_ignores_comments_and_spacing():
    a = procedure_hash("<!-- 임시 -->\n주문 오면 견적.  \n\n\n\n배달은 3만 원 이상.")
    b = procedure_hash("주문 오면 견적.\n\n배달은 3만 원 이상.\n")
    assert a == b


def test_hash_changes_when_words_change():
    assert procedure_hash("당일 취소는 환불 안 해.") != procedure_hash("당일 취소는 반액 환불.")


def test_versions_increment_and_latest_approved(tmp_path):
    store = PlanStore(tmp_path / "state", "flower")
    assert store.latest_approved() is None
    v1 = store.save({"summary": "1"}, status="rejected", procedure_hash="h", reason="고쳐")
    v2 = store.save({"summary": "2"}, status="approved", procedure_hash="h")
    assert (v1, v2) == (1, 2)
    assert store.latest_approved()["version"] == 2
    assert [v["status"] for v in store.versions()] == ["rejected", "approved"]
    assert store.versions()[0]["reason"] == "고쳐"


def test_stale_when_procedure_changes(data_dir, tmp_path):
    owner = load_owner(data_dir, "flower")
    store = PlanStore(tmp_path / "state", "flower")
    assert plan_status(owner, store)["approved_version"] is None

    store.save({"summary": "x"}, status="approved", procedure_hash=owner.current_hash())
    assert plan_status(owner, store)["stale"] is False

    # 주석만 바꾸면 stale 아님
    owner.procedure_path.write_text("<!-- 다른 메모 -->\n10만 원 넘으면 선금 50%.", encoding="utf-8")
    assert plan_status(owner, store)["stale"] is False

    # 사장님 문장이 바뀌면 stale
    owner.procedure_path.write_text("단골은 당일 취소도 반액 환불.\n10만 원 넘으면 선금 50%.", encoding="utf-8")
    assert plan_status(owner, store)["stale"] is True


def test_reset_only_touches_state(data_dir, tmp_path):
    state = tmp_path / "state"
    PlanStore(state, "flower").save({"summary": "x"}, status="approved", procedure_hash="h")
    assert reset_owner(state, "flower") is True
    assert not (state / "flower").exists()
    assert (data_dir / "owners" / "flower" / "procedure.md").exists()
    assert reset_owner(state, "flower") is False


def test_both_owners_name_target_goal_preference():
    """대회 '사용자 정의' 조건: 두 가게 모두 대상·목표·선호를 각각 하나씩 적어 둔다."""
    from pathlib import Path

    from flow_sentinel.storage import list_owners

    data = Path(__file__).resolve().parents[1] / "data"
    for oid in list_owners(data):
        prof = load_owner(data, oid).profile
        assert all(prof.get(k) for k in ("대상", "목표", "선호")), oid
