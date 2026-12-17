"""가게 → AI 직원 정보(owner.json 선택 칸 4개)와 reset 의 가게 공유 기록 처리 (LLM 없음)."""

import json
import shutil
from pathlib import Path

import pytest

from flow_sentinel import cli
from flow_sentinel.shop_store import ShopStore
from flow_sentinel.storage import PlanStore, create_shop, load_owner

REPO_DATA = Path(__file__).resolve().parents[1] / "data"


# ---------------------------------------------------------------- 가게 정보 칸


def test_owner_without_shop_fields_gets_defaults(data_dir):
    o = load_owner(data_dir, "flower")  # owner.json 에 name 만 있다
    assert (o.shop_id, o.shop_name, o.role, o.capabilities) == ("flower", "꽃집 사장님", "꽃집 사장님", ("send_message",))


def test_business_is_default_shop_name(data_dir):
    (data_dir / "owners" / "flower" / "owner.json").write_text(
        json.dumps({"name": "세탁소 사장님", "business": "골목 세탁소"}, ensure_ascii=False), encoding="utf-8")
    o = load_owner(data_dir, "flower")
    assert (o.shop_id, o.shop_name, o.role) == ("flower", "골목 세탁소", "세탁소 사장님")


def test_shop_made_on_screen_gets_defaults(data_dir, tmp_path):
    state = tmp_path / "state"
    oid = create_shop(data_dir, state, "골목 세탁소", "와이셔츠는 하루 뒤 찾아가요.")
    o = load_owner(data_dir, oid, state)
    assert (o.shop_id, o.shop_name, o.role, o.capabilities) == (oid, "골목 세탁소", "골목 세탁소", ("send_message",))


def test_repo_shops_have_shop_fields():
    f = load_owner(REPO_DATA, "flower")
    assert (f.name, f.shop_id, f.shop_name, f.role, f.capabilities) == (
        "꽃집 사장님", "flower", "동네 꽃집", "주문·예약 직원", ("send_message",))
    a = load_owner(REPO_DATA, "academy")
    assert (a.name, a.shop_id, a.shop_name, a.role, a.capabilities) == (
        "학원 사장님", "academy", "동네 수학·영어 학원", "상담·보강 직원", ("send_message",))


def test_repo_shop_fingerprints_unchanged():
    """owner.json 에 칸을 더해도 사장님 문장 지문은 그대로다 (2026-12-17 카드 13 전 값)."""
    assert load_owner(REPO_DATA, "flower").current_hash() == "20c3328efa46"
    assert load_owner(REPO_DATA, "academy").current_hash() == "81e74c0eb316"


@pytest.mark.parametrize("caps", [["send_message", "delete_all"], "send_message", [1]])
def test_unknown_capability_stops_with_clear_message(data_dir, caps):
    (data_dir / "owners" / "flower" / "owner.json").write_text(
        json.dumps({"name": "꽃집 사장님", "capabilities": caps}, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        load_owner(data_dir, "flower")
    assert "capabilities" in str(e.value) and "record_ledger" in str(e.value)


def test_known_capabilities_are_read(data_dir):
    (data_dir / "owners" / "flower" / "owner.json").write_text(
        json.dumps({"name": "x", "capabilities": ["record_schedule", "send_message"]}), encoding="utf-8")
    assert load_owner(data_dir, "flower").capabilities == ("record_schedule", "send_message")


# ---------------------------------------------------------------- reset


def make_root(tmp_path: Path) -> Path:
    """가게 둘(flower·academy)과 꽃집 직원 하나(flower_ledger)를 가진 임시 저장소 루트."""
    owners = tmp_path / "data" / "owners"
    for oid, meta in {
        "flower": {"name": "꽃집 사장님", "shop_id": "flower"},
        "flower_ledger": {"name": "정산 직원", "shop_id": "flower", "capabilities": ["record_ledger"]},
        "academy": {"name": "학원 사장님", "shop_id": "academy"},
    }.items():
        (owners / oid).mkdir(parents=True)
        (owners / oid / "owner.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        (owners / oid / "procedure.md").write_text("주문 오면 견적.\n", encoding="utf-8")
    state = tmp_path / "state"
    for oid in ("flower", "flower_ledger", "academy"):
        PlanStore(state, oid).save({"summary": "x"}, status="approved", procedure_hash="h")
    for sid in ("flower", "academy"):
        ShopStore(state, sid).add_handoff({"summary": "x"})
    return tmp_path


def run_reset(root: Path, monkeypatch, *args: str) -> None:
    monkeypatch.chdir(root)
    assert cli.main(["reset", *args]) == 0


def test_reset_all_clears_employees_and_their_shops(tmp_path, monkeypatch, capsys):
    root = make_root(tmp_path)
    state = root / "state"
    new = create_shop(root / "data", state, "골목 세탁소", "문장")
    ShopStore(state, new).add_handoff({"summary": "새 가게 기록"})

    run_reset(root, monkeypatch)
    for name in ("flower", "flower_ledger", "academy", "_shops/flower", "_shops/academy"):
        assert not (state / name).exists(), name
    # 화면에서 만든 가게와 그 공유 기록은 그대로
    assert (state / "new_shops" / new / "procedure.md").exists()
    assert ShopStore(state, new).recent_handoffs()[0]["summary"] == "새 가게 기록"
    assert (root / "data" / "owners" / "flower" / "procedure.md").exists()


def test_reset_owner_keeps_shop_store_and_says_so(tmp_path, monkeypatch, capsys):
    root = make_root(tmp_path)
    state = root / "state"
    run_reset(root, monkeypatch, "--owner", "flower")
    assert not (state / "flower").exists()
    assert (state / "flower_ledger").exists()
    assert ShopStore(state, "flower").recent_handoffs()
    assert "reset --shop flower" in capsys.readouterr().out


def test_reset_shop_clears_only_that_shop(tmp_path, monkeypatch):
    root = make_root(tmp_path)
    state = root / "state"
    run_reset(root, monkeypatch, "--shop", "flower")
    assert not (state / "_shops" / "flower").exists()
    assert not (state / "flower").exists() and not (state / "flower_ledger").exists()
    assert (state / "academy").exists() and ShopStore(state, "academy").recent_handoffs()
    assert (root / "data" / "owners" / "flower_ledger" / "owner.json").exists()


def test_reset_never_leaves_state(tmp_path, monkeypatch):
    root = make_root(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.chdir(root)
    with pytest.raises((ValueError, SystemExit)):
        cli.main(["reset", "--shop", "../../outside"])
    assert outside.exists()
    with pytest.raises(ValueError):
        from flow_sentinel.storage import reset_owner
        reset_owner(root / "state", "_shops")  # 모든 가게 공유 기록을 한 번에 지우는 길은 없다
    assert (root / "state" / "_shops" / "flower").exists()


def test_reset_shop_on_repo_copy_keeps_data(tmp_path, monkeypatch):
    """진짜 데이터 복사본에서도 data/ 는 바이트 그대로다."""
    shutil.copytree(REPO_DATA / "owners" / "flower", tmp_path / "data" / "owners" / "flower")
    before = (tmp_path / "data" / "owners" / "flower" / "owner.json").read_bytes()
    ShopStore(tmp_path / "state", "flower").add_handoff({"summary": "x"})
    run_reset(tmp_path, monkeypatch, "--shop", "flower")
    assert not (tmp_path / "state" / "_shops" / "flower").exists()
    assert (tmp_path / "data" / "owners" / "flower" / "owner.json").read_bytes() == before
