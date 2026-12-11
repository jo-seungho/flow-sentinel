"""명령줄 입구: `flow-sentinel plan | run | status | reset`.

예)
    uv run flow-sentinel plan --owner flower
    uv run flow-sentinel plan --owner academy --answers data/owners/academy/answers.plan.json
    uv run flow-sentinel run --owner flower
    uv run flow-sentinel run --owner flower --answers data/owners/flower/answers.run.json --ask F4
    uv run flow-sentinel status
    uv run flow-sentinel reset --owner flower
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from .history import HistoryStore, PrecedentStore
from .storage import PlanStore, list_owners, load_owner, plan_status, reset_owner

DEFAULT_MODEL = "claude-sonnet-5-5"


def find_root() -> Path:
    """data/owners 가 있는 저장소 루트. 지금 폴더에 없으면 이 파일 기준으로 찾는다."""
    cwd = Path.cwd()
    if (cwd / "data" / "owners").is_dir():
        return cwd
    return Path(__file__).resolve().parents[2]


def make_model(name: str):
    """Claude 모델 객체. 키는 환경변수(ANTHROPIC_API_KEY)에서 langchain-anthropic 이 알아서 읽는다."""
    if not os.getenv("ANTHROPIC_API_KEY"):
        raise SystemExit("ANTHROPIC_API_KEY 가 없어요. 저장소 루트의 .env 에 넣어 주세요 (README 참고).")
    from langchain_anthropic import ChatAnthropic

    # claude-sonnet-5-5 는 temperature 를 지정하면 오류가 나서 기본값으로 둔다 (spikes/hitl/NOTES.md).
    return ChatAnthropic(model=name)


def cmd_plan(args, root: Path) -> int:
    from .plan_agent import run_plan
    from .fake_owner import DEFAULT_OWNER_MODEL, make_owner_answer_fn
    from .review import make_reviewer

    data_dir, state_dir = root / "data", root / "state"
    owner = load_owner(data_dir, args.owner)
    store = PlanStore(state_dir, owner.id)
    model = make_model(args.model)
    tracing = os.getenv("LANGSMITH_TRACING", "").lower() == "true" and os.getenv("LANGSMITH_API_KEY")
    print(f"[{owner.name}] 계획서 만들기 시작 (모델 {args.model}, LangSmith trace {'켜짐' if tracing else '꺼짐'})")

    # --answers 로 돌릴 때만 가짜 사장님(작은 Claude)이 메모를 보고 사례 질문에 답한다
    answer_fn = None
    if args.answers:
        owner_model = os.getenv("FLOW_SENTINEL_OWNER_MODEL", DEFAULT_OWNER_MODEL)
        answer_fn = make_owner_answer_fn(owner_model)
        print(f"사례 답: 가짜 사장님({owner_model})이 {args.answers} 의 메모를 보고 답해요")
    result = run_plan(owner, store, model, make_reviewer(args.answers, answer_fn))
    print()
    if result.approved_version:
        print(f"완료: {result.approved_version}안 승인. 저장 위치 {store.dir}")
    else:
        print("승인된 계획서 없이 끝났어요.")
    if result.rejected_versions:
        print("거절된 안: " + ", ".join(f"{v}안" for v in result.rejected_versions))
    print(f"LangSmith 에서 찾을 이름: plan:{owner.id} (thread {result.thread_id})")
    return 0 if result.approved_version else 1


def cmd_run(args, root: Path) -> int:
    from .judge_agent import load_events, make_classifier
    from .runner import make_approver, run_events

    data_dir, state_dir = root / "data", root / "state"
    owner = load_owner(data_dir, args.owner)
    st = plan_status(owner, PlanStore(state_dir, owner.id))
    if st["approved_version"] is None:
        raise SystemExit(f"{owner.name}의 승인된 계획서가 없어요. 먼저 `uv run flow-sentinel plan --owner {owner.id}` 를 실행해 주세요.")
    events = load_events(owner)
    ask = [x.strip() for a in (args.ask or []) for x in a.split(",") if x.strip()]
    unknown = sorted(set(ask) - {e.id for e in events})
    if unknown:
        raise SystemExit(f"--ask {', '.join(unknown)}: 그런 이벤트가 없어요. 있는 것: {', '.join(e.id for e in events)}")
    approver = make_approver(args.answers, ask)
    model = make_model(args.model)
    tracing = os.getenv("LANGSMITH_TRACING", "").lower() == "true" and os.getenv("LANGSMITH_API_KEY")
    print(f"[{owner.name}] 이벤트 재생 시작: {st['approved_version']}안 기준 "
          f"(모델 {args.model}, LangSmith trace {'켜짐' if tracing else '꺼짐'})")
    if st["stale"]:
        print("주의: 사장님 문장이 바뀌어 계획서가 낡았어요(stale). 처리·발송은 막히고 전부 '물음'이 돼요.")

    result = run_events(owner, state_dir, model, make_classifier(model), approver, until=args.until)

    print("\n━━ 정리")
    if result.skipped:
        print(f"이미 처리해서 건너뜀: {', '.join(result.skipped)}  (처음부터 하려면 reset 후 plan 부터 해 주세요)")
    for o in result.outcomes:
        extra = []
        if o.owner:
            extra.append("사장님 " + " / ".join(o.owner))
        if o.blocked:
            extra.append(f"코드가 막은 발송 {len(o.blocked)}건")
        if o.sent:
            extra.append(f"보냄 {o.sent}통")
        print(f"{o.event_id}: {o.action}" + (f"  ({', '.join(extra)})" if extra else ""))
    if result.outcomes:
        print(f"LangSmith 에서 찾을 이름: run:{owner.id}:<이벤트 번호> (예: run:{owner.id}:{result.outcomes[0].event_id})")
    return 0


def cmd_status(args, root: Path) -> int:
    data_dir, state_dir = root / "data", root / "state"
    owners = [args.owner] if args.owner else list_owners(data_dir)
    for oid in owners:
        owner = load_owner(data_dir, oid)
        s = plan_status(owner, PlanStore(state_dir, oid))
        if s["approved_version"] is None:
            msg = "승인된 계획서 없음"
        elif s["stale"]:
            msg = f"{s['approved_version']}안 승인됨. 그런데 사장님 문장이 바뀌었어요(stale). plan 을 다시 실행해 주세요"
        else:
            msg = f"{s['approved_version']}안 승인됨, 최신"
        print(f"{owner.name}({oid}): {msg}")
        done = HistoryStore(state_dir, oid).processed()
        if done:
            print(f"  처리한 이벤트: {', '.join(done)} · 판례 {len(PrecedentStore(state_dir, oid).all())}개")
    return 0


def cmd_reset(args, root: Path) -> int:
    data_dir, state_dir = root / "data", root / "state"
    owners = [args.owner] if args.owner else list_owners(data_dir)
    for oid in owners:
        print(f"{oid}: {'실행 기록 지움' if reset_owner(state_dir, oid) else '지울 기록 없음'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    # 윈도우 터미널에서 한글이 깨지지 않게
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    root = find_root()
    load_dotenv(root / ".env")  # 키는 여기서 환경변수로만 읽고, 화면에 찍지 않는다

    p = argparse.ArgumentParser(prog="flow-sentinel", description="사장님 말로 만드는 업무 계획서")
    sub = p.add_subparsers(dest="cmd", required=True)

    pp = sub.add_parser("plan", help="사장님 문장으로 계획서를 만들고 승인받는다")
    pp.add_argument("--owner", required=True, help="data/owners 아래 폴더 이름 (flower, academy)")
    pp.add_argument("--answers", type=Path, help="사례 답·승인 답을 미리 적은 JSON 파일")
    pp.add_argument("--model", default=os.getenv("FLOW_SENTINEL_MODEL", DEFAULT_MODEL))

    pv = sub.add_parser("run", help="고객 메시지(events/)를 순서대로 재생하고, 보낼 문자는 승인 화면에서 묻는다")
    pv.add_argument("--owner", required=True, help="data/owners 아래 폴더 이름 (flower, academy)")
    pv.add_argument("--answers", type=Path, help="승인·거절·취소 답을 미리 적은 JSON 파일 (answers.run.json)")
    pv.add_argument("--ask", action="append", metavar="이벤트",
                    help="답 파일이 있어도 이 이벤트는 터미널에서 직접 답한다. 예: --ask F4 (쉼표로 여러 개)")
    pv.add_argument("--until", metavar="이벤트", help="이 이벤트까지만 돌고 멈춘다. 다시 run 하면 이어서 돈다")
    pv.add_argument("--model", default=os.getenv("FLOW_SENTINEL_MODEL", DEFAULT_MODEL))

    ps = sub.add_parser("status", help="계획서 버전과 stale 여부를 본다")
    ps.add_argument("--owner")

    pr = sub.add_parser("reset", help="실행 기록(state/)을 지운다")
    pr.add_argument("--owner")

    args = p.parse_args(argv)
    return {"plan": cmd_plan, "run": cmd_run, "status": cmd_status, "reset": cmd_reset}[args.cmd](args, root)


if __name__ == "__main__":
    sys.exit(main())
