#!/usr/bin/env python3
"""team — orca-team 팀 도구 입구 (표준 라이브러리, 모델 호출 없음).

여러 기기의 캐릭터(= 복제본 하나)가 GitHub 저장소 하나로 함께 일하기 위한 도구다.
관리 파일(로그·상태·보고서·질문·작업 지시)은 이 도구가 main 에 쓰고 올린다 — 한 파일은 한 캐릭터만 쓴다.

  세션 시작      brief · check · whoami · wait (할 일이 생길 때까지 기다리기)
  등록           join · device show|update|set|dataset add|rm
  작업(PM)       task new|set|candidates|accept|rework|reassign|cancel
  작업(캐릭터)   task list|show|start|report
  기록           log · log show · status · ask · answer · questions · save · sync
  확인 간격      interval [--minutes N] [--to ID | --team] [--clear]
  결과물         out push|status|list|verify
  상태판         board [--write|--line|--json]
  시험           selftest

각 명령의 인자: python tools/team.py <명령> -h      사람에게 보이는 출력: ✓ 성공 · ✗ 실패 · ⚠ 경고 · · 참고 · → 다음 행동
종료 코드: 0 성공 · 1 오류·거부 · 2 사람 입력·결정 필요
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys

sys.dont_write_bytecode = True  # tools/ 에 __pycache__ 를 만들지 않는다(작업 폴더가 '바뀜'으로 보이지 않게)

import team_core as core  # noqa: E402


def build() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="team.py", description="orca-team 팀 도구", formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=__doc__)
    sp = ap.add_subparsers(dest="cmd")

    p = sp.add_parser("join", help="이 복제본을 캐릭터로 등록한다")
    p.add_argument("--id", required=True, help="영문 소문자 ID (브랜치 이름에 쓰인다)")
    p.add_argument("--name", help="표시 이름(한글 가능)")
    p.add_argument("--role", help="역할 한 줄")
    p.add_argument("--traits", help="성격 한 줄")
    p.add_argument("--can", action="append", help="할 수 있는 일 (여러 번)")
    p.add_argument("--cannot", action="append", help="못 하는 일·하지 않는 일 (여러 번)")
    p.add_argument("--pm", action="store_true", help="PM 캐릭터로 등록")
    p.add_argument("--outputs", help="이 기기에서의 프로젝트 공용 동기화 폴더 경로")
    p.add_argument("--device", help="기기 ID (기본: 호스트 이름)")
    p.add_argument("--availability", choices=core.AVAIL, help="기기 가동 형태")
    p.add_argument("--hours", help="주로 켜지는 시간대 (예: 평일 저녁)")
    p.add_argument("--adopt", action="store_true", help="이미 등록된 캐릭터를 이 복제본으로 옮긴다(사람 결정)")

    sp.add_parser("whoami", help="이 복제본의 캐릭터")

    p = sp.add_parser("device", help="기기 등록 정보")
    p.add_argument("action", choices=["show", "update", "set", "dataset"])
    p.add_argument("op", nargs="?", choices=["add", "rm"])
    p.add_argument("--availability", choices=core.AVAIL)
    p.add_argument("--hours")
    p.add_argument("--name")
    p.add_argument("--path")
    p.add_argument("--note")

    p = sp.add_parser("task", help="작업")
    ts = p.add_subparsers(dest="sub")
    q = ts.add_parser("new")
    q.add_argument("--title", required=True)
    q.add_argument("--to")
    q.add_argument("--mode", choices=core.MODES)
    q.add_argument("--due")
    q.add_argument("--needs", help='쉼표로: gpu, gpu>=12, ram>=32, disk>=100, 상시, dataset:이름')
    q.add_argument("--after", help="선행 작업 ID (쉼표로)")
    q.add_argument("--goal")
    q.add_argument("--done", action="append", help="완료 기준 (여러 번)")
    q.add_argument("--outputs", help="공용 폴더에 올릴 것·올리지 않을 것")
    q.add_argument("--note")
    q.add_argument("--body-file", help="직접 쓴 작업 지시 본문(.md) — '## 완료 기준' 필수")
    q = ts.add_parser("set")
    q.add_argument("task")
    for f in ("--to", "--due", "--title", "--needs", "--after"):
        q.add_argument(f)
    q.add_argument("--mode", choices=core.MODES)
    q = ts.add_parser("candidates")
    q.add_argument("--needs")
    for name in ("accept", "rework", "cancel"):
        q = ts.add_parser(name)
        q.add_argument("task")
        q.add_argument("--note")
    q = ts.add_parser("reassign")
    q.add_argument("task")
    q.add_argument("--to", required=True)
    q.add_argument("--note")
    q = ts.add_parser("list")
    q.add_argument("--mine", action="store_true")
    q.add_argument("--all", action="store_true")
    q.add_argument("--json", action="store_true")
    q = ts.add_parser("show")
    q.add_argument("task")
    q = ts.add_parser("start")
    q.add_argument("task")
    q.add_argument("--worktree", nargs="?", const="", default=None, help="작업 브랜치의 워크트리를 만든다(경로 생략 시 <저장소>-wt/<작업>)")
    q.add_argument("--from", dest="from_branch", help="이어받을 브랜치(담당이 바뀐 작업)")
    q = ts.add_parser("report")
    q.add_argument("task")
    q.add_argument("--result", required=True, help="결과 한 줄")
    q.add_argument("--check", action="append", help="완료 기준마다 하나: ✓|✗|⚠ 로 시작")
    q.add_argument("--verified", help="어떻게 검증했나 (안정적 모드 필수)")
    q.add_argument("--review", help="반대 벤더 교차 검토: 누가·무엇을 지적·어떻게 반영 (안정적 모드 필수)")
    q.add_argument("--assume", action="append", help="가정·남은 문제 (여러 번)")
    q.add_argument("--propose", action="append", help="제안 (여러 번)")
    q.add_argument("--no-branch", action="store_true", help="작업물이 저장소 밖 결과물뿐일 때")

    p = sp.add_parser("log", help="작업 로그")
    p.add_argument("action", nargs="?", choices=["add", "show"], default="add")
    p.add_argument("--kind")
    p.add_argument("--text")
    p.add_argument("--task")
    p.add_argument("--project", action="store_true", help="프로젝트 로그 (PM)")
    p.add_argument("--who", help="show: 다른 캐릭터의 로그")
    p.add_argument("-n", type=int)
    p.add_argument("--local", action="store_true", help="커밋만 하고 올리지 않는다")

    p = sp.add_parser("status", help="현재 상태")
    p.add_argument("--state", choices=core.CHAR_STATES)
    p.add_argument("--task")
    p.add_argument("--note")
    p.add_argument("--next")
    p.add_argument("--blocked")
    p.add_argument("--local", action="store_true")

    p = sp.add_parser("ask", help="사람에게 묻는 질문을 올린다")
    p.add_argument("--text", required=True)
    p.add_argument("--task")
    p.add_argument("--option", action="append")
    p.add_argument("--why")

    p = sp.add_parser("answer", help="사람이 이 세션에서 한 답을 기록한다")
    p.add_argument("qid")
    p.add_argument("--text", required=True)

    p = sp.add_parser("questions", help="질문 목록")
    p.add_argument("--all", action="store_true")
    p.add_argument("--mine", action="store_true")

    p = sp.add_parser("interval", help="확인 간격(wait 가 origin 을 보는 간격) 보기·정하기")
    p.add_argument("--minutes", type=float, help="분 (1~1440)")
    p.add_argument("--to", help="PM: 이 캐릭터의 간격")
    p.add_argument("--team", action="store_true", help="PM: 팀 기본값")
    p.add_argument("--clear", action="store_true", help="정한 값을 지운다")
    p.add_argument("--note", help="왜 바꿨나")

    p = sp.add_parser("save", help="손으로 고친 내 관리 파일을 올린다")
    p.add_argument("-m", "--message")
    sp.add_parser("sync", help="받아 오고 올린다")

    p = sp.add_parser("out", help="결과물(공용 폴더)")
    p.add_argument("action", choices=["push", "status", "list", "verify"])
    p.add_argument("--task")
    p.add_argument("--src")
    p.add_argument("--dest")
    p.add_argument("--include", action="append")
    p.add_argument("--exclude", action="append")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--who")

    sp.add_parser("brief", help="세션 시작 안내")
    p = sp.add_parser("board", help="상태판")
    p.add_argument("--write", action="store_true")
    p.add_argument("--line", action="store_true")
    p.add_argument("--json", action="store_true")
    sp.add_parser("check", help="이 복제본 점검")
    p = sp.add_parser("wait", help="할 일이 생길 때까지 기다린다(모델 호출 없음)")
    p.add_argument("--minutes", type=float, help="이번 호출이 최대로 기다릴 시간(기본 25분) — Bash 제한 시간보다 짧게")
    p.add_argument("--every", type=float, help="origin 을 확인하는 간격(분)을 이번 실행에만 바꾼다. 생략하면 정해 둔 값(기본 60분)")
    p.add_argument("--skip", help="깨우지 않을 작업 ID(쉼표로) — 막혀서 건너뛴 작업")
    p = sp.add_parser("selftest", help="임시 저장소로 전체 흐름 시험")
    p.add_argument("--keep", action="store_true")
    sp.add_parser("version")
    return ap


def main(argv=None) -> int:
    ap = build()
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return core.OK
    if a.cmd == "version":
        print(core.VERSION)
        return core.OK
    if a.cmd == "selftest":
        import team_selftest
        return team_selftest.run(keep=a.keep)
    # 작업 브랜치의 워크트리에 든 도구는 갈라진 때의 것이다 — 언제나 main 워크트리의 도구로 실행한다
    main_tools = core.main_root() / "tools"
    if (main_tools / "team.py").exists() and main_tools.resolve() != core.TOOLS.resolve() and not os.environ.get("ORCA_TEAM_REEXEC"):
        return subprocess.call([sys.executable, str(main_tools / "team.py"), *(argv if argv is not None else sys.argv[1:])],
                               env=dict(os.environ, ORCA_TEAM_REEXEC="1"))
    try:
        if a.cmd in ("join", "whoami", "device"):
            import team_reg as m
            return {"join": m.cmd_join, "whoami": m.cmd_whoami, "device": m.cmd_device}[a.cmd](a)
        if a.cmd == "task":
            import team_task as m
            if not a.sub:
                core.die("task new|set|candidates|accept|rework|reassign|cancel|list|show|start|report", core.NEED_INPUT)
            return getattr(m, f"cmd_{a.sub}")(a)
        if a.cmd in ("log", "status", "ask", "answer", "questions", "save", "sync", "interval"):
            import team_log as m
            return getattr(m, f"cmd_{a.cmd}")(a)
        if a.cmd == "out":
            import team_out as m
            if a.action in ("push", "status"):
                if not a.task or not a.src:
                    core.die("out push|status 는 --task 와 --src 가 필요하다", core.NEED_INPUT)
                return m.cmd_push(a, dry=a.action == "status")
            return {"list": m.cmd_list, "verify": m.cmd_verify}[a.action](a)
        if a.cmd in ("brief", "board", "check", "wait"):
            import team_board as m
            return getattr(m, f"cmd_{a.cmd}")(a)
    except core.GitError as e:
        core.say("✗", str(e))
        return core.ERROR
    return core.ERROR


if __name__ == "__main__":
    try:
        code = main()
        sys.stdout.flush()
    except BrokenPipeError:  # 출력을 head 등으로 잘랐을 때 — 일은 이미 끝났다
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        code = core.OK
    sys.exit(code)
