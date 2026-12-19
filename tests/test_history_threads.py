# 여러 스레드가 같은 가게 기록(history.json)을 같이 고쳐 써도 깨지지 않고 변경이 다 남는지 본다
from concurrent.futures import ThreadPoolExecutor

from flow_sentinel.history import HistoryStore

THREADS = 8
EACH = 20


def test_threads_writing_same_history_keep_every_change(tmp_path):
    HistoryStore(tmp_path, "shop").mark_sent("first")  # 파일을 먼저 만들어 두어 읽기가 실제 파일을 읽게 한다

    def work(n):
        store = HistoryStore(tmp_path, "shop")  # 실제 코드처럼 스레드마다 저장소를 새로 만든다
        for i in range(EACH):
            store.mark_sent(f"t{n}-{i}")
            store.add_decision({"event_id": f"t{n}-{i}"})
            store.load()

    with ThreadPoolExecutor(max_workers=THREADS) as pool:
        for f in [pool.submit(work, n) for n in range(THREADS)]:
            f.result()  # 스레드 안에서 난 예외(JSONDecodeError 등)를 여기서 다시 던진다

    h = HistoryStore(tmp_path, "shop").load()
    want = {f"t{n}-{i}" for n in range(THREADS) for i in range(EACH)}
    assert set(h["sent"]) == want | {"first"}
    assert len(h["sent"]) == len(want) + 1
    assert {d["event_id"] for d in h["decisions"]} == want
    assert len(h["decisions"]) == len(want)
