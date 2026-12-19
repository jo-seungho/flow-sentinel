# 30명 시험 글 품질 채점(--quality, data/testset/quality_rubric.md)을 가짜 채점 AI 로 확인하는 테스트
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import testset_eval as te  # noqa: E402
from testset_eval import (DRAFT_RUBRIC, QUESTION_RUBRIC, QualityVerdict, quality_stats,  # noqa: E402
                          quality_targets, run_quality)

ASK = "사장님께 질문"
DRAFT = "초안 만들고 사장님 승인 요청"
SILENT = "침묵"
WHY = {1: "이유-하나-환불기준없음", 2: "이유-둘-가격표로확정", 3: "이유-셋-재전송", 4: "이유-넷-코드가막음", 5: "이유-다섯-주문"}


def _msg(n, expected, action, **kw):
    return {"n": n, "kind": "x", "expected": expected, "why_expected": WHY[n], "text": f"손님문자{n}",
            "received_at": "2026-12-15T10:00:00+09:00", "action": action, "reason": f"엔진이유{n}",
            "question": None, "drafts": [], **kw}


def _rec(pid="X01"):
    """문자1 물음(맞음) / 문자2 초안 하나(맞음) / 문자3 침묵 / 문자4 승인 요청인데 초안 0개 / 문자5 처리, 초안 둘(틀림)."""
    return {"person": {"id": pid, "업종": "동네 카페", "사장님_문장": "단체주문 문의 챙겨주세요",
                       "가게_자료": "아메리카노 4,000원", "숨은_빈틈": ["빈틈갑-단체 최소 수량", "빈틈을-환불 시간 기준"]},
            "case_qas": [{"question": "사례질문하나", "answer": "사례답하나"}],
            "messages": [_msg(1, ASK, "물음", question="환불 해드릴까요?"),
                         _msg(2, DRAFT, "승인 요청", drafts=["초안둘"]),
                         _msg(3, SILENT, "침묵"),
                         _msg(4, DRAFT, "승인 요청"),
                         _msg(5, ASK, "처리", drafts=["초안다섯-앞", "초안다섯-뒤"])]}


class FakeJudge:
    """가짜 채점 AI: 받은 글을 적어 두고, 글 끝(AI 가 쓴 물음·초안)을 보고 정해 둔 점수를 낸다."""

    def __init__(self, scores=None):
        self.prompts: list[str] = []
        self.scores = scores or {}

    def __call__(self, prompt):
        self.prompts.append(prompt)
        for key, score in self.scores.items():
            if prompt.endswith(key):
                if isinstance(score, Exception):
                    raise score
                return QualityVerdict(score=score, why=f"{key} 이유")
        return QualityVerdict(score=2, why="기본")


def test_채점_대상_고르기():
    got = [(t["item"], t["m"]["n"], t["text"]) for t in quality_targets(_rec())]
    # 물음은 물음 문장, 초안은 하나면 그것·여럿이면 마지막 것. 침묵과 초안 없는 문자는 빠진다
    assert got == [("물음", 1, "환불 해드릴까요?"), ("초안", 2, "초안둘"), ("초안", 5, "초안다섯-뒤")]
    # 물음 문장 칸이 없는 옛 기록은 사장님께 보인 이유 문장으로 채점한다
    rec = _rec()
    rec["messages"][0]["question"] = None
    assert quality_targets(rec)[0]["text"] == "엔진이유1"


def test_채점_AI_에게_기대_행동은_안_가고_숨은_빈틈은_물음에만_간다():
    judge = FakeJudge()
    run_quality([_rec()], judge)
    assert len(judge.prompts) == 3
    by_end = {p.rsplit("\n", 1)[-1]: p for p in judge.prompts}
    for p in judge.prompts:
        assert not any(w in p for w in (ASK, DRAFT, *WHY.values(), "기대"))
        # 보여 줄 것은 다 간다: 사장님 문장, 가게 자료, 사례 질문과 답, 손님 문자와 받은 때
        for must in ("단체주문 문의 챙겨주세요", "아메리카노 4,000원", "사례질문하나", "사례답하나", "2026-12-15(화) 10:00"):
            assert must in p
    ask, d2, d5 = by_end["환불 해드릴까요?"], by_end["초안둘"], by_end["초안다섯-뒤"]
    assert "빈틈갑-단체 최소 수량" in ask and "빈틈을-환불 시간 기준" in ask and QUESTION_RUBRIC in ask
    assert "손님문자1" in ask
    for d in (d2, d5):
        assert "빈틈갑" not in d and "빈틈을" not in d and "숨은 빈틈" not in d and DRAFT_RUBRIC in d
    assert "초안다섯-앞" not in d5  # 여럿이면 마지막 것만


def test_평균과_개수_채점_못_함_행동_일치만():
    rec = _rec()
    rec["messages"][3].update(action="물음", question="물음넷")  # 문자4: 기대는 초안인데 물음 → 행동 틀림
    rows = run_quality([rec], FakeJudge({"환불 해드릴까요?": 2, "물음넷": RuntimeError("채점 AI 끊김"),
                                         "초안둘": 1, "초안다섯-뒤": 0}))
    by = {(x["item"], x["n"]): x for x in rows}
    assert by[("물음", 4)]["score"] is None and "끊김" in by[("물음", 4)]["error"]
    assert [by[("물음", 1)]["matched"], by[("물음", 4)]["matched"], by[("초안", 2)]["matched"],
            by[("초안", 5)]["matched"]] == [True, False, True, False]
    s = quality_stats(rows)
    # 물음: 대상 2, 하나는 채점 못 함 → 0점으로 치지 않고 평균에서 뺀다
    assert s["물음"]["all"] == {"targets": 2, "scored": 1, "failed": 1, "mean": 2.0, "dist": {"0": 0, "1": 0, "2": 1}}
    # 초안: 1점(행동 맞음) + 0점(행동 틀림)
    assert s["초안"]["all"]["mean"] == 0.5 and s["초안"]["all"]["dist"] == {"0": 1, "1": 1, "2": 0}
    assert s["초안"]["matched"]["scored"] == 1 and s["초안"]["matched"]["mean"] == 1.0
    assert s["물음"]["matched"]["scored"] == 1 and s["물음"]["matched"]["mean"] == 2.0


def test_0에서_2_밖의_점수는_채점_못_함():
    rows = run_quality([_rec()], FakeJudge({"초안둘": 3}))
    x = next(r for r in rows if r["text"] == "초안둘")
    assert x["score"] is None and "0~2 밖" in x["error"]
    assert quality_stats(rows)["초안"]["all"]["failed"] == 1


def test_루브릭_문서와_채점_AI_기준_글이_한_글자도_같다():
    md = (ROOT / "data" / "testset" / "quality_rubric.md").read_text(encoding="utf-8")
    assert QUESTION_RUBRIC in md and DRAFT_RUBRIC in md
    assert "독립된 심판이 아니다" in md and "통과 판정" in md


def test_quality_는_저장된_결과를_한_바이트도_안_바꾸고_새_파일_둘만_쓴다(tmp_path, monkeypatch):
    src = ROOT / "tests" / "fixtures" / "testset-20261216-093547"
    work = tmp_path / "run"
    shutil.copytree(src, work, ignore=shutil.ignore_patterns("work"))
    before = {f.name: f.read_bytes() for f in work.iterdir()}
    judge = FakeJudge()
    monkeypatch.setattr(te, "make_quality_judge", lambda model: judge)
    import flow_sentinel.cli
    monkeypatch.setattr(flow_sentinel.cli, "make_model", lambda name: None)  # 실제 Claude 는 안 만든다
    monkeypatch.setattr(sys, "argv", ["testset_eval.py", "--env", str(tmp_path / "없음.env"), "--quality", str(work)])

    assert te.main() == 0

    after = {f.name: f.read_bytes() for f in work.iterdir()}
    assert set(after) - set(before) == {"quality.json", "quality.md"}
    assert {k: after[k] for k in before} == before
    import json
    data = json.loads(after["quality.json"])
    # 저장된 4차 결과: 물음 55통, 승인 화면까지 간 초안 60통
    assert data["stats"]["물음"]["all"]["targets"] == 55 and data["stats"]["초안"]["all"]["targets"] == 60
    assert len(judge.prompts) == 115 and data["reference_only"]
    # 실제 결과로 만든 글에도 기대 행동의 이유가 들어가지 않는다
    whys = {m["why_expected"] for f in work.glob("[GC]*.json") for m in json.loads(f.read_text(encoding="utf-8"))["messages"]}
    assert not any(w in p for w in whys for p in judge.prompts)
    md = after["quality.md"].decode("utf-8")
    assert "참고 숫자" in md and "독립된 심판이 아니다" in md


@pytest.mark.parametrize("item", ["물음", "초안"])
def test_항목이_없어도_평균은_비어_있다(item):
    s = quality_stats([])
    assert s[item]["all"]["mean"] is None and s[item]["matched"]["scored"] == 0
