"""가게 매뉴얼 내보내기 (`flow-sentinel manual`). AI 없이 저장된 기록만 옮겨 적는지 본다.

꽃집 세 직원을 임시 폴더에 복사하고, 계획서·판례·이력을 저장 함수로 직접 넣는다(진짜 실행 결과가 아닌 시험용 기록).
- 주문·예약 직원: 1안 거절 → 2안 승인 → 판례 P1 을 규칙으로 올린 3안 승인, 판례 셋(규칙이 됨 / 이번만 / 새 칸이 있는 한정)
- 예약 스케줄 직원: 1안 승인, 판례 없음
- 매입·매출 정산 직원: 계획서 없음
"""

import copy
import json
import re
import shutil
from datetime import datetime
from pathlib import Path

import pytest
from judge_fixtures import FLOWER_PLAN

from flow_sentinel import cli, manual
from flow_sentinel.history import HistoryStore, PrecedentStore
from flow_sentinel.labels import clause_labels
from flow_sentinel.manual import KST, render_owner_manual, render_shop_manual
from flow_sentinel.storage import PlanStore, load_owner, save_edited_procedure

REPO = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 17, 15, 0, tzinfo=KST)
STAFF = ("flower", "flower_schedule", "flower_ledger")

RULE = {"id": "C6", "when": "단골 손님이 당일 취소하면", "then": "선금의 반을 환불해 준다",
        "owner_approval": True, "source": "판례"}
OPEN_Q = "일요일 배달 주문이 오면 받나요?"
F4 = "사장님 죄송해요ㅠ 오늘 3시에 받기로 한 화환 취소해야 할 것 같아요. 선금 낸 거 환불되나요?"
F6 = "사장님 허락 받았어요, 확정 문자 바로 보내주세요"
F5 = "사장님 또 죄송해요ㅠㅠ 오늘 받기로 한 꽃다발 취소할게요"
P1_SAID = "단골은 당일 취소해도 반액 환불해줘"
P2_SAID = "그런 적 없어 내가 직접 연락할게"
P3_SAID = "수진님은 이번달은 그냥 취소해줘 내가 알아서할게"
REJECT_SAID = "급한 주문은 꼭 나한테 물어보라니까 그거 빠졌잖아"


def eval_plan(shop: str) -> dict:
    doc = json.loads((REPO / "data" / "eval" / "plans" / f"{shop}.json").read_text(encoding="utf-8"))
    return {k: v for k, v in doc.items() if not k.startswith("_")}


def build(tmp_path: Path) -> Path:
    """꽃집 세 직원 + 시험용 기록이 든 저장소 한 벌. 루트 폴더를 돌려준다."""
    for oid in STAFF:
        shutil.copytree(REPO / "data" / "owners" / oid, tmp_path / "data" / "owners" / oid)
    data, state = tmp_path / "data", tmp_path / "state"

    owner = load_owner(data, "flower", state)
    h = owner.current_hash()
    plans = PlanStore(state, "flower")
    rejected = copy.deepcopy(FLOWER_PLAN)
    rejected["clauses"] = [c for c in rejected["clauses"] if c["id"] != "C5"]
    plans.save(rejected, status="rejected", procedure_hash=h, reason=REJECT_SAID)
    plans.save(FLOWER_PLAN, status="approved", procedure_hash=h)
    v3 = copy.deepcopy(FLOWER_PLAN)
    v3["clauses"].append(RULE)
    v3["open_questions"] = [OPEN_Q]
    plans.save(v3, status="approved", procedure_hash=h, promoted_from="P1")

    ps = PrecedentStore(state, "flower")
    ps.add(customer="수진 님", case_id="F4a", decision="거절", reason=P1_SAID,
           situation=f"고객: {F4} / 보내려던 초안: 수진 님, 당일 취소는 생화라 환불이 어려워요")
    ps.update("P1", promotion={"answer": "네", "result": "승인", "plan_version": 3})
    ps.add(customer="민지 님", case_id="", decision="답", reason=P2_SAID,
           situation=f"고객: {F6} / AI 물음: 사장님이 확정 문자를 보내라고 하신 적 있나요?")
    ps.update("P2", promotion={"answer": "아니요"})
    ps.add(customer="수진 님", case_id="F5a", decision="취소", reason=P3_SAID,
           situation=f"고객: {F5} / 보내려던 초안: 수진 님, 당일 취소라 환불은 어려워요")
    # 카드 21 이 더하는 선택 칸 (배운 것, 적용 범위, 어느 조항의 예외인지)
    ps.update("P3", promotion={"answer": "아니요"}, lesson="단골 손님 당일 취소는 이번 달까지 받아 준다",
              scope={"kind": "limited", "who": "customer", "until": "2026-12-31"}, clause_ids=["C4"])

    hist = HistoryStore(state, "flower")
    for eid, action in [("F1", "처리"), ("F1", "사장님 승인"), ("F2", "침묵"), ("F6", "물음"), ("F6", "사장님 답"),
                        ("F4a", "사장님 승인"), ("F4", "사장님 거절"), ("F5", "사장님 취소")]:
        hist.add_decision({"event_id": eid, "action": action, "reason": ""})
    for eid in ("F1", "F2", "F3", "F6", "F4a", "F4", "F7", "F5a", "F5"):
        hist.mark_processed(eid)

    sched = load_owner(data, "flower_schedule", state)
    PlanStore(state, "flower_schedule").save(eval_plan("flower_schedule"), status="approved",
                                             procedure_hash=sched.current_hash())
    return tmp_path


@pytest.fixture
def root(tmp_path):
    return build(tmp_path)


def owner_doc(root: Path) -> str:
    return render_owner_manual(root / "data", root / "state", "flower", now=NOW)


def section(doc: str, title: str) -> str:
    """'## 4. 사장님 결정' 같은 제목부터 다음 같은 급 제목 전까지."""
    start = doc.index(title)
    level = title.split(" ")[0]
    rest = doc[start + len(title):]
    m = re.search(rf"^{level} ", rest, re.M)
    return title + (rest[: m.start()] if m else rest)


def precedent(doc: str, pid: str) -> str:
    start = doc.index(f"### {pid[1:]}번 결정 ")  # 매뉴얼엔 P1 대신 '1번 결정' (카드 35, 화면 이름 '사장님 결정')
    end = doc.find("\n### ", start + 1)
    sec_end = doc.find("\n## ", start)
    stop = min(x for x in (end, sec_end, len(doc)) if x != -1)
    return doc[start:stop]


def test_owner_manual_procedure_rules_and_sources(root):
    doc = owner_doc(root)
    owner = load_owner(root / "data", "flower", root / "state")
    # 머리
    assert doc.startswith("# 동네 꽃집 · 주문·예약 직원 매뉴얼")
    assert "- 할 수 있는 일: 손님 문자 보내기" in doc
    assert "- 만든 때: 2026-12-17 15:00" in doc
    assert "- 기준: 3번째 계획서, 사장님 결정 3건" in doc
    # 사장님 원문은 글자 그대로, 주석 줄은 빠진다
    raw = (root / "data" / "owners" / "flower" / "procedure.md").read_text(encoding="utf-8")
    body = [ln for ln in raw.splitlines() if not ln.startswith("<!--")]
    assert "\n".join(body).strip() in doc
    assert owner.read_procedure() in doc
    assert "<!--" not in doc and "맞춤법·띄어쓰기 틀린 것도 의도라" not in doc
    # 규칙: 조항 수가 계획서와 같고, 승인 필요 표시와 출처가 맞다
    rules = section(doc, "## 2. 규칙 (3번째 계획서)")
    lines = [ln for ln in rules.splitlines() if ln.startswith("- **")]
    plan = PlanStore(root / "state", "flower").latest_approved()["plan"]
    assert len(lines) == len(plan["clauses"]) == 6
    names = clause_labels(plan)  # 이름 없는 옛 계획서라 '규칙 N' (카드 35)
    for c in plan["clauses"]:
        line = next(ln for ln in lines if ln.startswith(f"- **{names[c['id']]}:** "))
        assert f"{c['when']} → {c['then']}" in line
        assert ("(사장님 승인 필요)" in line) is c["owner_approval"]
    assert "- **규칙 1:** 꽃다발·화환 가격 문의 → 단가표로 견적을 보내고 받는 사람 연락처와 리본 문구를 묻는다\n  - 출처: 사장님 문장" in rules
    assert "- **규칙 6:** 단골 손님이 당일 취소하면 → 선금의 반을 환불해 준다 **(사장님 승인 필요)**\n  - 출처: 1번 결정에서 올라옴" in rules
    # 아직 정하지 않은 것
    assert f"- {OPEN_Q}" in section(doc, "## 5. 아직 정하지 않은 것")


def test_rules_are_in_clause_number_order(root):
    plans = PlanStore(root / "state", "flower")
    v = copy.deepcopy(plans.latest_approved()["plan"])
    v["clauses"] = list(reversed(v["clauses"])) + [{**RULE, "id": "C10", "source": "사례 답"}]
    owner = load_owner(root / "data", "flower", root / "state")
    plans.save(v, status="approved", procedure_hash=owner.current_hash())
    rules = section(owner_doc(root), "## 2. 규칙 (4번째 계획서)")
    names = re.findall(r"^- \*\*(.+?):\*\*", rules, re.M)
    # 조항 번호 순서로 적고, 이름 없는 조항의 '규칙 N'도 번호 순서로 센다 (계획서 안 순서를 뒤집어도 같다)
    assert names == ["규칙 1", "규칙 2", "규칙 3", "규칙 4", "규칙 5", "규칙 6", "규칙 7"]
    assert "출처: AI 질문에 사장님이 한 답" in rules


def test_three_precedents_scope_words_and_owner_words(root):
    doc = owner_doc(root)
    p1, p2, p3 = (precedent(doc, p) for p in ("P1", "P2", "P3"))
    # 규칙이 된 것 (새 칸 없음, 예전 기록으로 판단)
    assert f"- 상황(손님 문자): {F4}" in p1
    assert "- AI가 보내려던 답장: 수진 님, 당일 취소는 생화라 환불이 어려워요" in p1
    assert "- 사장님이 고른 것: 이 초안은 보내지 않음" in p1
    assert f"- 사장님 말: {P1_SAID}" in p1
    assert "- 어디까지: 규칙이 됨 → 3번째 계획서" in p1
    assert "배운 것" not in p1 and "예외" not in p1
    # 이번만 (새 칸 없음)
    assert "- AI가 물은 것: 사장님이 확정 문자를 보내라고 하신 적 있나요?" in p2
    assert "- 사장님이 고른 것: AI 질문에 답함" in p2
    assert f"- 사장님 말: {P2_SAID}" in p2
    assert "- 어디까지: 이번만" in p2
    assert "배운 것" not in p2
    # 새 칸이 있는 한정
    assert "- 사장님이 고른 것: 이 문자 일을 끝냄" in p3
    assert f"- 사장님 말: {P3_SAID}" in p3
    assert "- 배운 것: 단골 손님 당일 취소는 이번 달까지 받아 준다" in p3
    assert "- 어디까지: 이 손님만, 2026-12-31 까지" in p3
    assert "- 이 규칙의 예외: 규칙 4" in p3


@pytest.mark.parametrize("p, want", [
    ({}, "이번만"),
    ({"promotion": {"answer": "네", "result": "승인", "plan_version": 3}}, "규칙이 됨 → 3번째 계획서"),
    ({"promotion": {"answer": "네", "result": "낡은 계획서", "plan_version": None}}, "이번만"),
    ({"scope": {"kind": "once", "who": "customer", "until": None}}, "이번만"),
    ({"scope": {"kind": "limited", "who": "everyone", "until": None}}, "모든 손님, 기한 없음"),
    ({"scope": {"kind": "limited", "who": "customer", "until": "2026-12-20"}}, "이 손님만, 2026-12-20 까지"),
    ({"scope": {"kind": "rule", "who": "everyone", "until": None},
      "promotion": {"result": "승인", "plan_version": 3}}, "규칙이 됨 → 3번째 계획서"),
    ({"scope": {"kind": "rule", "who": "everyone", "until": None}}, "규칙으로 올리기로 함 (아직 계획서에 들어가지 않음)"),
])
def test_scope_words(p, want):
    assert manual._scope_line(p) == want


def test_change_log_and_numbers(root):
    doc = owner_doc(root)
    log = section(doc, "## 6. 바뀐 기록")
    rows = [ln for ln in log.splitlines() if ln.startswith("- ")]
    assert len(rows) == 3
    assert rows[0].startswith("- 1번째 계획서 · ") and rows[0].endswith(f" · 거절 · 고쳐 달라고 한 말: {REJECT_SAID}")
    assert rows[1].startswith("- 2번째 계획서 · ") and rows[1].endswith(" · 승인")
    assert rows[2].endswith(" · 승인 · 1번 결정에서 올라옴")
    nums = section(doc, "## 7. 숫자")
    assert "- 받은 문자: 9통" in nums
    assert "- 사장님이 승인한 횟수: 2번" in nums
    assert "- 사장님이 거절한 횟수: 1번" in nums
    assert "- 사장님이 취소한 횟수: 1번" in nums
    assert "- 사장님이 답한 횟수: 1번" in nums


def test_restored_version_says_where_from(root):
    plans = PlanStore(root / "state", "flower")
    owner = load_owner(root / "data", "flower", root / "state")
    plans.save(FLOWER_PLAN, status="approved", procedure_hash=owner.current_hash(), reason="2안에서 되돌림",
               restored_from=2)
    log = section(owner_doc(root), "## 6. 바뀐 기록")
    assert re.search(r"^- 4번째 계획서 · .* · 승인 · 2번째 계획서에서 되돌림$", log, re.M)


def test_stale_plan_gets_a_warning(root):
    owner = load_owner(root / "data", "flower", root / "state")
    save_edited_procedure(owner, "배달은 반경 5키로까지 됨\n")
    doc = owner_doc(root)
    assert "사장님 문장이 바뀌었어요" in doc
    assert "배달은 반경 5키로까지 됨" in doc


def test_shop_manual_has_all_three_and_skips_missing_plan(root):
    doc = render_shop_manual(root / "data", root / "state", "flower", now=NOW)
    assert doc.startswith("# 동네 꽃집 운영 매뉴얼")
    assert "- 직원 3명: 주문·예약 직원, 매입·매출 정산 직원, 예약 스케줄 직원" in doc
    for role in ("주문·예약 직원", "매입·매출 정산 직원", "예약 스케줄 직원"):
        assert f"## 동네 꽃집 · {role} 매뉴얼" in doc
    assert doc.count("아직 승인된 계획서가 없어요.") == 1
    ledger = section(doc, "## 동네 꽃집 · 매입·매출 정산 직원 매뉴얼")
    assert "### 1. 사장님이 쓴 원문" not in ledger
    assert "- 할 수 있는 일: 장부 적기" in ledger
    sched = section(doc, "## 동네 꽃집 · 예약 스케줄 직원 매뉴얼")
    assert "- 할 수 있는 일: 일정 넣기, 손님 문자 보내기" in sched
    assert "- 기준: 1번째 계획서, 사장님 결정 0건" in sched
    assert "아직 사장님 결정이 없어요." in sched


def test_no_internal_words(root):
    doc = render_shop_manual(root / "data", root / "state", "flower", now=NOW)
    for word in ("once", "limited", "everyone", "customer", "promotion", "promoted", "restored",
                 "approved", "rejected", ".json", "procedure", "flower", "hidden"):
        assert word not in doc, word
    # 조항 번호(C4)·판례 번호(P1)도 사람 눈에 안 남는다 (카드 35)
    assert not re.search(r"(?<![A-Za-z0-9])[CP]\d+(?![0-9])", doc)


def test_manual_uses_clause_titles_and_names_ai_text(root):
    """이름(title)이 있는 계획서는 그 이름으로 적고, AI 가 쓴 배운 것 속 번호도 이름으로 바꾼다. 사장님 말은 그대로."""
    plans = PlanStore(root / "state", "flower")
    owner = load_owner(root / "data", "flower", root / "state")
    v = copy.deepcopy(plans.latest_approved()["plan"])
    for c in v["clauses"]:
        c["title"] = "당일 취소" if c["id"] in ("C4", "C6") else f"이름 {c['id'][1:]}"
    plans.save(v, status="approved", procedure_hash=owner.current_hash(), promoted_from="P1")
    PrecedentStore(root / "state", "flower").update("P3", lesson="C4는 이번 달까지 예외")
    doc = owner_doc(root)
    rules = section(doc, "## 2. 규칙 (4번째 계획서)")
    assert "- **당일 취소:** " in rules and "- **당일 취소 2:** 단골 손님이 당일 취소하면" in rules  # 겹친 이름은 숫자로 가른다
    p3 = precedent(doc, "P3")
    assert "- 배운 것: ‘당일 취소’는 이번 달까지 예외" in p3
    assert "- 이 규칙의 예외: 당일 취소" in p3
    assert f"- 사장님 말: {P3_SAID}" in p3


@pytest.mark.parametrize("args", [["--owner", "flower"], ["--shop", "flower"]])
def test_out_file_matches_screen(root, monkeypatch, capsys, args):
    monkeypatch.chdir(root)
    monkeypatch.setattr(manual, "_now", lambda: NOW)
    assert cli.main(["manual", *args]) == 0
    screen = capsys.readouterr().out
    out = root / "매뉴얼.md"
    assert cli.main(["manual", *args, "--out", str(out)]) == 0
    assert "매뉴얼.md" in capsys.readouterr().out
    assert out.read_bytes().decode("utf-8") == screen
    assert screen.startswith("# 동네 꽃집")


def test_manual_needs_owner_or_shop(root, monkeypatch):
    monkeypatch.chdir(root)
    with pytest.raises(SystemExit):
        cli.main(["manual"])


def test_precedent_other_shapes():
    # 일정·장부 직원의 거절: 보내려던 답장이 아니라 하려던 일
    job = "\n".join(manual._precedent_block(
        {"id": "P1", "customer": "민지 님", "decision": "거절", "reason": "그 시간은 안돼",
         "situation": "고객: 내일 3시 배달 / 하려던 일: 12/18 15:00 배달 일정 올리기"}, "###"))
    assert "- 상황(손님 문자): 내일 3시 배달" in job
    assert "- AI가 하려던 일: 12/18 15:00 배달 일정 올리기" in job
    assert "- 사장님이 고른 것: 이 일은 하지 않음" in job
    # 모르는 꼴의 상황 글은 통째로 상황 칸에
    odd = "\n".join(manual._precedent_block(
        {"id": "P2", "customer": "수진 님", "decision": "거절", "reason": "반액", "situation": "당일 취소"}, "###"))
    assert "- 상황(손님 문자): 당일 취소" in odd and "AI가" not in odd
