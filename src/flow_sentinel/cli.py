"""명령줄 입구: `flow-sentinel plan | status | reset`.

예)
    uv run flow-sentinel plan --owner flower
    uv run flow-sentinel plan --owner academy --answers data/owners/academy/answers.plan.json
    uv run flow-sentinel status
    uv run flow-sentinel reset --owner flower
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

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
        raise SystemExit("ANTHROPIC_API_KEY 가 없어. 저장소 루트의 .env 에 넣어줘 (README 참고).")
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
        print(f"사례 답: 가짜 사장님({owner_model})이 {args.answers} 의 메모를 보고 답함")
    result = run_plan(owner, store, model, make_reviewer(args.answers, answer_fn))
    print()
    if result.approved_version:
        print(f"완료: {result.approved_version}안 승인. 저장 위치 {store.dir}")
    else:
        print("승인된 계획서 없이 끝났어.")
    if result.rejected_versions:
        print("거절된 안: " + ", ".join(f"{v}안" for v in result.rejected_versions))
    print(f"LangSmith 에서 찾을 이름: plan:{owner.id} (thread {result.thread_id})")
    return 0 if result.approved_version else 1


def cmd_status(args, root: Path) -> int:
    data_dir, state_dir = root / "data", root / "state"
    owners = [args.owner] if args.owner else list_owners(data_dir)
    for oid in owners:
        owner = load_owner(data_dir, oid)
        s = plan_status(owner, PlanStore(state_dir, oid))
        if s["approved_version"] is None:
            msg = "승인된 계획서 없음"
        elif s["stale"]:
            msg = f"{s['approved_version']}안 승인됨, 그런데 사장님 문장이 바뀌었어(stale). plan 을 다시 돌려줘"
        else:
            msg = f"{s['approved_version']}안 승인됨, 최신"
        print(f"{owner.name}({oid}): {msg}")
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

    ps = sub.add_parser("status", help="계획서 버전과 stale 여부를 본다")
    ps.add_argument("--owner")

    pr = sub.add_parser("reset", help="실행 기록(state/)을 지운다")
    pr.add_argument("--owner")

    args = p.parse_args(argv)
    return {"plan": cmd_plan, "status": cmd_status, "reset": cmd_reset}[args.cmd](args, root)


if __name__ == "__main__":
    sys.exit(main())
