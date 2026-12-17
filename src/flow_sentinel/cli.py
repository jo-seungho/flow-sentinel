"""명령줄 입구: `flow-sentinel plan | run | eval | traces | web | status | manual | settings | reset`.

예)
    uv run flow-sentinel plan --owner flower
    uv run flow-sentinel plan --owner academy --answers data/owners/academy/answers.plan.json
    uv run flow-sentinel run --owner flower
    uv run flow-sentinel run --owner flower --answers data/owners/flower/answers.run.json --ask F4
    uv run flow-sentinel eval                 # 함정 메시지 평가셋 × 3회
    uv run flow-sentinel eval --suite plan    # 계획서 사례 질문이 숨은 빈칸을 짚나 × 3회
    uv run flow-sentinel eval --suite staff   # 새 직원(일정·정산) 함정 입력 10개 × 3회
    uv run flow-sentinel traces --owner flower --events F1,F2,F4,F5
    uv run flow-sentinel web                  # 시연용 웹 화면 (브라우저에서 버튼으로 답한다)
    uv run flow-sentinel status
    uv run flow-sentinel manual --shop flower --out 꽃집-매뉴얼.md   # 가게 매뉴얼 한 장
    uv run flow-sentinel settings --owner flower --tone "존댓말, 짧게" --thanks-reply on   # 직원 설정
    uv run flow-sentinel reset --owner flower
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from .history import HistoryStore, PrecedentStore
from .shop_store import SHOPS
from .storage import (PlanStore, list_new_shops, list_owners, load_owner, owners_in_shop, plan_status,
                      reset_owner, reset_shop_store)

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
    owner = load_owner(data_dir, args.owner, state_dir)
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
    owner = load_owner(data_dir, args.owner, state_dir)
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
        for pr in o.promotions:
            extra.append(f"규칙 반영 {pr.line()}")
        print(f"{o.event_id}: {o.action}" + (f"  ({', '.join(extra)})" if extra else ""))
    if result.outcomes:
        print(f"LangSmith 에서 찾을 이름: run:{owner.id}:<이벤트 번호> (예: run:{owner.id}:{result.outcomes[0].event_id})")
    return 0


def cmd_eval(args, root: Path) -> int:
    from . import evals
    from .judge_agent import make_classifier

    model = make_model(args.model)
    only = [x.strip() for x in (args.only or "").split(",") if x.strip()]
    suite = evals.make_suite(
        args.suite, root, model,
        classifier=make_classifier(model) if args.suite in ("judge", "staff") else None,
        gap_judge=evals.make_gap_judge(make_model(os.getenv("FLOW_SENTINEL_EVAL_JUDGE_MODEL", args.model)))
        if args.suite == "plan" else None,
        only=only or None,
    )
    has_ls = bool(os.getenv("LANGSMITH_API_KEY"))
    use_ls = has_ls and not args.local
    print(f"평가 시작: {args.suite} {len(suite.items)}개 × {args.reps}회 (모델 {args.model}, "
          + ("LangSmith 실험으로 올림" if use_ls else "로컬만" + ("" if has_ls else ", LANGSMITH_API_KEY 없음")) + ")")
    experiment = None
    if use_ls:
        rows, experiment = evals.run_langsmith(suite, args.reps, args.concurrency, prefix=f"{args.suite}-{args.model}")
    else:
        rows = evals.run_local(suite, args.reps, args.concurrency)
    summary = evals.summarize(suite, rows)
    report = evals.render_report(suite, rows, summary, model=args.model, reps=args.reps, experiment=experiment)
    path = evals.save_report(root, suite, rows, report)
    print()
    print(report.split("\n\n| 번호")[0].split("\n## ")[0])
    print(f"\n결과 표: {path.relative_to(root)}  (원본 기록은 같은 이름의 .json)")
    if experiment:
        print(f"LangSmith: Datasets & Experiments → {evals.dataset_name(suite)} → 실험 {experiment}")
    return 0


def cmd_traces(args, root: Path) -> int:
    from .traces import export_traces

    if not os.getenv("LANGSMITH_API_KEY"):
        raise SystemExit("LANGSMITH_API_KEY 가 없어요. trace 를 공개하려면 LangSmith 키가 필요해요 (README 참고).")
    events = [x.strip() for x in args.events.split(",") if x.strip()]
    project = os.getenv("LANGSMITH_PROJECT", "flow-sentinel")
    export_traces(root, project, args.owner, events, share=not args.no_share)
    return 0


def cmd_web(args, root: Path) -> int:
    from .judge_agent import make_classifier
    from .web import WebApp, serve

    owners = [args.owner] if args.owner else None
    if owners:
        load_owner(root / "data", args.owner, root / "state")  # 없는 가게면 여기서 안내하고 멈춘다
    if not os.getenv("ANTHROPIC_API_KEY"):
        raise SystemExit("ANTHROPIC_API_KEY 가 없어요. 저장소 루트의 .env 에 넣어 주세요 (README 참고).")
    tracing = os.getenv("LANGSMITH_TRACING", "").lower() == "true" and os.getenv("LANGSMITH_API_KEY")
    print(f"웹 화면 시작 (모델 {args.model}, LangSmith trace {'켜짐' if tracing else '꺼짐'}). "
          "판단·기록은 run·plan 명령과 같은 엔진이 해요.")
    app = WebApp(root, lambda: make_model(args.model), make_classifier, owner_ids=owners)
    serve(app, args.port, open_browser=not args.no_open)
    return 0


def cmd_status(args, root: Path) -> int:
    data_dir, state_dir = root / "data", root / "state"
    owners = [args.owner] if args.owner else list_owners(data_dir)
    for oid in owners:
        owner = load_owner(data_dir, oid, state_dir)
        s = plan_status(owner, PlanStore(state_dir, oid))
        if s["approved_version"] is None:
            msg = "승인된 계획서 없음"
        elif s["stale"]:
            msg = f"{s['approved_version']}안 승인됨. 그런데 사장님 문장이 바뀌었어요(stale). plan 을 다시 실행해 주세요"
        else:
            msg = f"{s['approved_version']}안 승인됨, 최신"
        print(f"{owner.name}({oid}): {msg}")
        for k in ("대상", "목표", "선호"):
            if owner.profile.get(k):
                print(f"  {k}: {owner.profile[k]}")
        done = HistoryStore(state_dir, oid).processed()
        if done:
            ps = PrecedentStore(state_dir, oid).all()
            up = [p for p in ps if p.get("promotion", {}).get("result") == "승인"]
            print(f"  처리한 이벤트: {', '.join(done)} · 판례 {len(ps)}개"
                  + (f" (그중 규칙으로 올린 것 {', '.join(p['id'] + '→' + str(p['promotion']['plan_version']) + '안' for p in up)})" if up else ""))
    return 0


def cmd_manual(args, root: Path) -> int:
    """승인된 계획서·판례·이력을 매뉴얼 한 장(마크다운)으로. AI 를 부르지 않는다."""
    from .manual import render_owner_manual, render_shop_manual

    data_dir, state_dir = root / "data", root / "state"
    if args.shop:
        text = render_shop_manual(data_dir, state_dir, args.shop)
    else:
        text = render_owner_manual(data_dir, state_dir, args.owner)
    if args.out:
        args.out.write_text(text, encoding="utf-8", newline="\n")
        print(f"매뉴얼을 {args.out} 에 저장했어요.")
    else:
        print(text, end="")
    return 0


def cmd_settings(args, root: Path) -> int:
    """직원 설정 두 칸(말투 메모, 감사·후기 답장)을 바꾸거나, 옵션 없이 부르면 지금 값을 보여 준다."""
    from . import settings as settings_mod

    data_dir, state_dir = root / "data", root / "state"
    owner = load_owner(data_dir, args.owner, state_dir)  # 없는 직원이면 여기서 안내하고 멈춘다
    if args.tone is not None or args.thanks_reply is not None:
        thanks = None if args.thanks_reply is None else args.thanks_reply == "on"
        try:
            now = settings_mod.save_settings(state_dir, owner.id, tone_note=args.tone, thanks_reply=thanks)
        except settings_mod.SettingsError as e:
            raise SystemExit(str(e)) from None
        print(f"{owner.name}({owner.id}) 설정을 저장했어요.")
    else:
        now = settings_mod.load_settings(state_dir, owner.id)
    print(f"  말투 메모: {now['tone_note'] or '(비어 있음)'}")
    print(f"  감사·후기 답장: {'켬 (짧은 답장 초안 → 사장님 승인)' if now['thanks_reply'] else '끔 (침묵)'}")
    if "send_message" not in owner.capabilities:
        print("  참고: 이 직원은 손님 문자를 보내지 않아서 두 칸 다 판단에 쓰이지 않아요.")
    return 0


def cmd_reset(args, root: Path) -> int:
    """reset: data/owners 직원 전부 + 그 가게들의 공유 기록
    reset --owner X: 그 직원 기록만 (가게 공유 기록은 남긴다)
    reset --shop S: 가게 S 의 공유 기록 + S 에 속한 data/owners 직원 기록
    화면에서 만든 가게 폴더(state/new_shops)는 지우지 않는다. 그 가게의 실행·공유 기록은 --owner·--shop 으로 짚을 때만 지운다."""
    data_dir, state_dir = root / "data", root / "state"
    if args.shop:
        owners, shops = owners_in_shop(data_dir, args.shop), [args.shop]
    elif args.owner:
        owners, shops = [args.owner], []
    else:
        owners = list_owners(data_dir)
        shops = sorted({load_owner(data_dir, oid).shop_id for oid in owners})
    for oid in owners:
        print(f"{oid}: {'실행 기록 지움' if reset_owner(state_dir, oid) else '지울 기록 없음'}")
    for sid in shops:
        print(f"가게 {sid}: {'공유 기록 지움' if reset_shop_store(state_dir, sid) else '지울 공유 기록 없음'}")
    if args.owner and args.owner in list_owners(data_dir) + list_new_shops(state_dir):
        sid = load_owner(data_dir, args.owner, state_dir).shop_id
        if (state_dir / SHOPS / sid).exists():
            print(f"가게 공유 기록은 남아 있어요. 같이 지우려면 `reset --shop {sid}`")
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

    pe = sub.add_parser("eval", help="평가셋으로 판단 정확도(또는 숨은 빈칸 적중률)를 잰다")
    pe.add_argument("--suite", choices=["judge", "staff", "plan"], default="judge",
                    help="judge: 함정 메시지 판단(기본), staff: 새 직원(일정·정산) 함정 입력 판단, "
                         "plan: 계획서 사례 질문이 숨은 빈칸을 짚나")
    pe.add_argument("--reps", type=int, default=3, help="같은 항목을 몇 번 돌리나 (기본 3)")
    pe.add_argument("--only", metavar="번호", help="이 항목만. 예: --only T13,T14")
    pe.add_argument("--local", action="store_true", help="LangSmith 키가 있어도 올리지 않고 로컬에서만")
    pe.add_argument("--concurrency", type=int, default=4, help="동시에 몇 개 돌리나 (기본 4)")
    pe.add_argument("--model", default=os.getenv("FLOW_SENTINEL_MODEL", DEFAULT_MODEL))

    pt = sub.add_parser("traces", help="run 의 LangSmith trace 를 공개 링크로 만들고 traces/ 에 저장한다")
    pt.add_argument("--owner", required=True)
    pt.add_argument("--events", required=True, help="이벤트 번호들, 쉼표로. 예: F1,F2,F4,F5")
    pt.add_argument("--no-share", action="store_true", help="공개 링크는 만들지 않고 JSON 만 저장")

    pw = sub.add_parser("web", help="시연용 웹 화면: 계획서 만들기·메시지 받기·승인 카드를 브라우저에서 버튼으로")
    pw.add_argument("--owner", help="이 가게만 보여준다 (없으면 꽃집·학원 둘 다, 위쪽 탭으로 바꿈)")
    pw.add_argument("--port", type=int, default=8765, help="주소 http://127.0.0.1:<port>/ (기본 8765)")
    pw.add_argument("--no-open", action="store_true", help="브라우저를 자동으로 열지 않는다")
    pw.add_argument("--model", default=os.getenv("FLOW_SENTINEL_MODEL", DEFAULT_MODEL))

    ps = sub.add_parser("status", help="계획서 버전과 stale 여부를 본다")
    ps.add_argument("--owner")

    pm = sub.add_parser("manual", help="승인된 계획서와 판례를 가게 매뉴얼 한 장(마크다운)으로 내보낸다 (AI 안 부름)")
    who = pm.add_mutually_exclusive_group(required=True)
    who.add_argument("--owner", help="이 직원 매뉴얼만")
    who.add_argument("--shop", help="이 가게 직원 전부를 한 문서로")
    pm.add_argument("--out", type=Path, help="이 파일에 쓴다 (없으면 화면에 낸다)")

    pg = sub.add_parser("settings", help="직원 설정(말투 메모, 감사·후기 답장)을 보거나 바꾼다. 옵션 없이 부르면 지금 값")
    pg.add_argument("--owner", required=True, help="직원 폴더 이름 (flower, academy, 화면에서 만든 new1 ...)")
    pg.add_argument("--tone", help='말투 메모 (300자 이내). 지우려면 --tone ""')
    pg.add_argument("--thanks-reply", choices=["on", "off"], help="감사·후기 문자에 짧은 답장 초안을 쓸지 (기본 off)")

    pr = sub.add_parser("reset", help="실행 기록(state/)을 지운다")
    which = pr.add_mutually_exclusive_group()
    which.add_argument("--owner", help="이 직원 기록만 지운다 (가게 공유 기록은 남긴다)")
    which.add_argument("--shop", help="이 가게의 공유 기록과 그 가게 직원(data/owners) 기록을 지운다")

    args = p.parse_args(argv)
    cmds = {"plan": cmd_plan, "run": cmd_run, "eval": cmd_eval, "traces": cmd_traces, "web": cmd_web,
            "status": cmd_status, "manual": cmd_manual, "settings": cmd_settings, "reset": cmd_reset}
    return cmds[args.cmd](args, root)


if __name__ == "__main__":
    sys.exit(main())
