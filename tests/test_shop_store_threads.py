# 여러 스레드가 같은 가게의 인계 기록·일정표·장부를 같이 남겨도 깨지지 않고 줄이 다 남고 번호가 겹치지 않는지 본다
from concurrent.futures import ThreadPoolExecutor

import pytest

from flow_sentinel.shop_store import ShopStore

THREADS = 8
EACH = 20


def _handoff(store, tag):
    store.add_handoff({"tool": "send_message", "summary": tag})
    return store.recent_handoffs(1000)


def _schedule(store, tag):
    store.add_schedule(title=tag, scheduled_at="2026-12-20T15:00", customer="민지")
    return store.list_schedules()


def _ledger(store, tag):
    store.add_ledger(entry_type="매출", amount=1000, counterparty="민지", occurred_at="2026-12-20", summary=tag)
    return store.list_ledger()


@pytest.mark.parametrize("write, tag_key", [(_handoff, "summary"), (_schedule, "title"), (_ledger, "summary")])
def test_threads_writing_same_shop_keep_every_line(tmp_path, write, tag_key):
    write(ShopStore(tmp_path, "shop"), "first")  # 파일을 먼저 만들어 두어 읽기가 실제 파일을 읽게 한다

    def work(n):
        store = ShopStore(tmp_path, "shop")  # 실제 코드처럼 도구마다 저장소를 새로 만든다
        for i in range(EACH):
            write(store, f"t{n}-{i}")

    with ThreadPoolExecutor(max_workers=THREADS) as pool:
        for f in [pool.submit(work, n) for n in range(THREADS)]:
            f.result()  # 스레드 안에서 난 예외(JSONDecodeError 등)를 여기서 다시 던진다

    items = write(ShopStore(tmp_path, "shop"), "last")
    want = {f"t{n}-{i}" for n in range(THREADS) for i in range(EACH)} | {"first", "last"}
    assert sorted(x[tag_key] for x in items) == sorted(want)  # 줄이 빠지지도 두 번 들어가지도 않았다
    assert len({x["id"] for x in items}) == len(items)  # 번호(H·S·L)가 겹치지 않는다
