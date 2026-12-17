"""가게 공유 저장소(ShopStore): 일정 겹침 세기, 장부 합계, 인계 기록 (LLM 없음)."""

import json

import pytest

from flow_sentinel.shop_store import ShopStore, ledger_key, schedule_key


@pytest.fixture
def store(tmp_path):
    return ShopStore(tmp_path / "state", "flower")


def add(store, title, at, customer="민지 님"):
    return store.add_schedule(title=title, scheduled_at=at, customer=customer, clause_ids=["C1"])


# ---------------------------------------------------------------- 일정


def test_schedule_ids_and_file_layout(store, tmp_path):
    s1 = add(store, "꽃다발 배달", "2026-12-15T15:00")
    s2 = add(store, "화환 배달", "2026-12-15T15:00", "수진 님")
    assert (s1["id"], s2["id"]) == ("S1", "S2")
    assert s1["status"] == "확정" and s1["clause_ids"] == ["C1"]
    assert s1["key"] == schedule_key("flower", "add", "민지 님", "2026-12-15T15:00", "꽃다발 배달")
    saved = json.loads((tmp_path / "state" / "_shops" / "flower" / "schedules.json").read_text(encoding="utf-8"))
    assert saved["next_seq"] == 3 and [x["id"] for x in saved["items"]] == ["S1", "S2"]


def test_conflicts_count_same_time_window_and_day(store):
    add(store, "꽃다발 배달", "2026-12-15T15:00")
    add(store, "화환 배달", "2026-12-15T15:00", "수진 님")
    add(store, "꽃바구니 배달", "2026-12-15T15:30", "지훈 님")
    add(store, "저녁 배달", "2026-12-15T18:00", "하늘 님")  # 범위(앞뒤 60분) 밖, 그날 안
    add(store, "다음 날 배달", "2026-12-16T15:00", "다음 님")  # 다른 날

    c = store.check_schedule_conflicts("2026-12-15T15:00")
    assert c["same_time_count"] == 2
    assert c["window_count"] == 3
    assert c["day_count"] == 4
    assert [x["id"] for x in c["overlaps"]] == ["S1", "S2", "S3"]
    assert c["weekday"] == "화"  # 2026-12-15 는 화요일
    assert c["window_minutes"] == 60

    # 범위를 좁히면 30분 뒤 건은 빠진다
    assert store.check_schedule_conflicts("2026-12-15T15:00", window_minutes=10)["window_count"] == 2


def test_cancelled_schedule_is_not_counted(store):
    s1 = add(store, "꽃다발 배달", "2026-12-15T15:00")
    add(store, "화환 배달", "2026-12-15T15:00", "수진 님")
    add(store, "꽃바구니 배달", "2026-12-15T15:30", "지훈 님")
    store.cancel_schedule(s1["id"])

    c = store.check_schedule_conflicts("2026-12-15T15:00")
    assert (c["same_time_count"], c["window_count"], c["day_count"]) == (1, 2, 2)
    assert [x["id"] for x in store.list_schedules()] == ["S2", "S3"]
    assert [x["status"] for x in store.list_schedules(active_only=False)] == ["취소", "확정", "확정"]
    assert [x["id"] for x in store.list_schedules("2026-12-15T15:30")] == ["S3"]


def test_update_moves_schedule(store):
    s1 = add(store, "꽃다발 배달", "2026-12-15T15:00")
    moved = store.update_schedule(s1["id"], title="꽃다발 배달", scheduled_at="2026-12-15T17:00",
                                  customer="민지 님", detail="1층 경비실", clause_ids=["C2"])
    assert moved["id"] == "S1" and moved["scheduled_at"] == "2026-12-15T17:00" and moved["detail"] == "1층 경비실"
    assert moved["key"] == schedule_key("flower", "update", "민지 님", "2026-12-15T17:00", "꽃다발 배달")
    assert store.check_schedule_conflicts("2026-12-15T15:00")["same_time_count"] == 0
    assert len(store.list_schedules()) == 1


def test_update_or_cancel_unknown_or_cancelled_id_fails(store):
    s1 = add(store, "꽃다발 배달", "2026-12-15T15:00")
    with pytest.raises(ValueError):
        store.cancel_schedule("S9")
    with pytest.raises(ValueError):
        store.update_schedule("S9", title="x", scheduled_at="2026-12-15T16:00", customer="민지 님")
    store.cancel_schedule(s1["id"])
    with pytest.raises(ValueError):
        store.cancel_schedule(s1["id"])
    with pytest.raises(ValueError):
        store.update_schedule(s1["id"], title="x", scheduled_at="2026-12-15T16:00", customer="민지 님")


@pytest.mark.parametrize("bad", ["2026-12-15 15:00", "12/15 15시", "2026-13-01", "2026-12-15T25:00", "내일", ""])
def test_bad_schedule_time_is_not_saved(store, bad):
    with pytest.raises(ValueError):
        add(store, "꽃다발 배달", bad)
    assert store.list_schedules(active_only=False) == []


def test_date_only_schedule_counts_for_day_only(store):
    add(store, "하루 종일 행사", "2026-12-15")
    add(store, "꽃다발 배달", "2026-12-15T15:00")
    c = store.check_schedule_conflicts("2026-12-15T15:00")
    assert (c["same_time_count"], c["window_count"], c["day_count"]) == (1, 1, 2)
    with pytest.raises(ValueError):  # 겹침은 시각까지 있어야 센다
        store.check_schedule_conflicts("2026-12-15")


# ---------------------------------------------------------------- 장부


def ledger(store, entry_type, amount, at="2026-12-15", who="민지 님", summary="기록"):
    return store.add_ledger(entry_type=entry_type, amount=amount, counterparty=who, occurred_at=at,
                            summary=summary, clause_ids=["C1"])


def test_ledger_summary_is_code_sum(store):
    l1 = ledger(store, "매출", 180000, summary="꽃다발 4개 주문 매출")
    ledger(store, "매입", 125000, who="양재 꽃시장")
    ledger(store, "환불", 27000, who="수진 님")
    assert l1["id"] == "L1"
    assert l1["key"] == ledger_key("flower", "매출", "민지 님", "2026-12-15", 180000, "꽃다발 4개 주문 매출")
    assert store.ledger_summary() == {"매출": 180000, "매입": 125000, "환불": 27000, "순합계": 28000, "건수": 3}


def test_ledger_summary_by_month(store):
    ledger(store, "매출", 180000, at="2026-12-15")
    ledger(store, "매입", 125000, at="2026-12-20")
    ledger(store, "매출", 50000, at="2026-11-30")
    assert store.ledger_summary("2026-12") == {"매출": 180000, "매입": 125000, "환불": 0, "순합계": 55000, "건수": 2}
    assert store.ledger_summary("2026-11")["건수"] == 1
    assert [x["id"] for x in store.list_ledger("2026-11")] == ["L3"]


@pytest.mark.parametrize("amount", [0, -1000, 1000.5, 1000.0, "1000", True])
def test_ledger_rejects_non_positive_or_non_integer(store, amount):
    with pytest.raises(ValueError):
        ledger(store, "매출", amount)
    assert store.ledger_summary()["건수"] == 0


@pytest.mark.parametrize("kwargs", [{"entry_type": "기타"}, {"at": "2026-12-15T15:00"}, {"at": "2026/12/15"}])
def test_ledger_rejects_bad_type_or_date(store, kwargs):
    with pytest.raises(ValueError):
        ledger(store, kwargs.get("entry_type", "매출"), 1000, at=kwargs.get("at", "2026-12-15"))
    assert store.ledger_summary()["건수"] == 0


# ---------------------------------------------------------------- 인계


def test_handoff_ids_continue_after_reopen(tmp_path):
    first = ShopStore(tmp_path / "state", "flower")
    h1 = first.add_handoff({"from_employee": "flower", "tool": "send_message", "summary": "주문 접수"})
    h2 = first.add_handoff({"from_employee": "flower", "tool": "send_message", "amounts": {"합계": 180000}})
    assert (h1["id"], h2["id"]) == ("H1", "H2") and h1["at"]
    assert [h["id"] for h in first.recent_handoffs()] == ["H1", "H2"]
    assert first.recent_handoffs()[1]["amounts"] == {"합계": 180000}

    again = ShopStore(tmp_path / "state", "flower")
    assert again.add_handoff({"summary": "세 번째"})["id"] == "H3"
    assert [h["id"] for h in again.recent_handoffs(2)] == ["H2", "H3"]
    lines = (tmp_path / "state" / "_shops" / "flower" / "handoffs.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3


def test_handoff_id_and_time_come_from_code(store):
    h = store.add_handoff({"id": "H99", "at": "아무때나", "summary": "x"})
    assert h["id"] == "H1" and h["at"] != "아무때나"


def test_ids_continue_after_reopen_for_schedules_and_ledger(tmp_path):
    add(ShopStore(tmp_path / "state", "flower"), "꽃다발 배달", "2026-12-15T15:00")
    ledger(ShopStore(tmp_path / "state", "flower"), "매출", 1000)
    again = ShopStore(tmp_path / "state", "flower")
    assert add(again, "화환 배달", "2026-12-15T16:00")["id"] == "S2"
    assert ledger(again, "매입", 2000)["id"] == "L2"


# ---------------------------------------------------------------- 가게끼리 안 섞임


def test_shops_do_not_mix(tmp_path):
    a = ShopStore(tmp_path / "state", "shop_a")
    b = ShopStore(tmp_path / "state", "shop_b")
    add(a, "A 일정", "2026-12-15T15:00")
    ledger(a, "매출", 180000)
    a.add_handoff({"summary": "A 인계"})

    assert b.list_schedules(active_only=False) == []
    assert b.ledger_summary()["건수"] == 0
    assert b.recent_handoffs() == []
    assert b.check_schedule_conflicts("2026-12-15T15:00")["same_time_count"] == 0
    assert add(b, "B 일정", "2026-12-15T15:00")["id"] == "S1"
    assert a.check_schedule_conflicts("2026-12-15T15:00")["same_time_count"] == 1
    assert schedule_key("shop_a", "add", "민지 님", "2026-12-15T15:00", "x") != schedule_key(
        "shop_b", "add", "민지 님", "2026-12-15T15:00", "x")


@pytest.mark.parametrize("bad", ["../flower", "a/b", "", ".", "꽃집"])
def test_shop_id_must_be_plain_folder_name(tmp_path, bad):
    with pytest.raises(ValueError):
        ShopStore(tmp_path / "state", bad)
