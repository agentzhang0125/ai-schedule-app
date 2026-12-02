#!/usr/bin/env python3
"""team_selftest — 임시 폴더에 가짜 원격 하나와 복제본 셋(PM · 같은 기기의 캐릭터 둘)을 만들어 전체 흐름을 시험한다.

  python tools/team.py selftest [--keep]

등록 → 배정 → 시작(작업 브랜치·워크트리) → 로그·결과물(바뀐 파일만) → 보고(모드별 조건) → 합치기 → 질문·답 → 재작업
→ 남의 파일을 고친 커밋 막기 → 세 캐릭터가 동시에 올리기 → 기다리기(배정되면 깨어남). 모델 호출도 네트워크도 없다(git 과 파일만).
사용자의 git 전역 설정(서명 등)에 흔들리지 않도록 시험 동안만 임시 전역 설정을 쓴다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parent


class Fail(Exception):
    pass


class T:
    def __init__(self, base: Path):
        self.base = base
        self.env = dict(os.environ)
        gc = base / "gitconfig"
        gc.write_text("[user]\n\tname = Selftest\n\temail = selftest@example.com\n[init]\n\tdefaultBranch = main\n"
                      "[commit]\n\tgpgsign = false\n[core]\n\tautocrlf = false\n", encoding="utf-8")
        self.env.update({"GIT_CONFIG_GLOBAL": str(gc), "PYTHONIOENCODING": "utf-8", "GIT_TERMINAL_PROMPT": "0"})
        self.env.pop("ORCA_TEAM_REEXEC", None)
        self.n = 0

    def git(self, cwd: Path, *args: str) -> str:
        r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace", env=self.env)
        if r.returncode != 0:
            raise Fail(f"git {' '.join(args)} ({cwd.name}): {r.stderr.strip()[-300:]}")
        return r.stdout.strip()

    def team(self, cwd: Path, *args: str, expect: int = 0) -> str:
        r = subprocess.run([sys.executable, str(cwd / "tools" / "team.py"), *args], cwd=str(cwd), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=self.env)
        out = (r.stdout or "") + (r.stderr or "")
        if r.returncode != expect:
            raise Fail(f"team.py {' '.join(args)} ({cwd.name}) → 종료 {r.returncode}, 기대 {expect}\n{out[-900:]}")
        return out

    def ok(self, cond: bool, what: str) -> None:
        if not cond:
            raise Fail(what)
        self.n += 1
        print(f"✓ {what}", flush=True)


def run(keep: bool = False) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    base = Path(tempfile.mkdtemp(prefix="orca-team-selftest-"))
    t = T(base)
    try:
        _flow(t)
    except Fail as e:
        print(f"✗ selftest 실패: {e}")
        print(f"· 남겨 둔 폴더: {base}")
        return 1
    print(f"✓ selftest 통과 — 확인 {t.n}개")
    if keep:
        print(f"· 폴더: {base}")
    else:
        shutil.rmtree(base, ignore_errors=True)
    return 0


def _flow(t: T) -> None:
    b = t.base
    shared = b / "shared"
    shared.mkdir()
    t.git(b, "init", "-q", "--bare", "-b", "main", "origin.git")
    seed = b / "seed"
    (seed / "tools").mkdir(parents=True)
    for p in TOOLS.glob("team*.py"):
        shutil.copyfile(p, seed / "tools" / p.name)
    (seed / "team").mkdir()
    (seed / "team" / "team.json").write_text(json.dumps({"schema": 1, "project": "selftest", "title": "시험 프로젝트", "branch": "main",
                                                           "pm": "", "stale_days": 3}, ensure_ascii=False) + "\n", encoding="utf-8")
    (seed / "tasks").mkdir()
    (seed / "tasks" / ".gitkeep").write_text("", encoding="utf-8")
    (seed / "CLAUDE.md").write_text("# 규범\n", encoding="utf-8")
    (seed / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
    (seed / "src").mkdir()
    (seed / "src" / "app.py").write_text("print('hi')\n", encoding="utf-8")
    t.git(seed, "init", "-q", "-b", "main")
    t.git(seed, "add", "-A")
    t.git(seed, "commit", "-q", "-m", "L0")
    t.git(seed, "remote", "add", "origin", str(b / "origin.git"))
    t.git(seed, "push", "-q", "-u", "origin", "main")
    pm, a, c = b / "pm", b / "alpha", b / "beta"
    for d in (pm, a, c):
        t.git(b, "clone", "-q", str(b / "origin.git"), d.name)

    # 등록
    t.team(pm, "brief", expect=2)
    t.team(pm, "join", "--id", "pm", "--name", "피엠", "--pm", "--outputs", str(shared), "--device", "laptop", "--availability", "간헐")
    t.team(a, "join", "--id", "alpha", "--name", "알파", "--role", "학습", "--outputs", str(shared), "--device", "box", "--availability", "상시")
    out = t.team(c, "join", "--id", "beta", "--name", "베타", "--outputs", str(shared), "--device", "box")
    t.ok("자원을 나눠 쓴다" in out, "등록: PM · 캐릭터 둘(같은 기기는 한 기기 파일을 함께 쓴다)")
    t.team(c, "join", "--id", "gamma", "--outputs", str(shared), expect=1)
    t.team(b / "seed", "join", "--id", "alpha", "--outputs", str(shared), "--device", "box", expect=2)
    t.ok(True, "한 복제본은 한 캐릭터 · 쓰이는 ID 는 --adopt 없이 다시 못 쓴다")

    # 배정
    out = t.team(pm, "task", "new", "--title", "전처리", "--to", "alpha", "--needs", "상시", "--goal", "정리한다",
                 "--done", "스크립트가 돈다", "--done", "결과를 올린다")
    t.ok("안정적" in out, "작업 만들기: 모드를 적지 않으면 안정적")
    out = t.team(pm, "task", "new", "--title", "설명서", "--to", "beta", "--mode", "의욕적", "--after", "T-0001", "--goal", "초안", "--done", "초안이 있다")
    t.ok("같은 기기" in out, "배정 주의: 같은 기기의 다른 캐릭터가 일하는 중")
    t.team(c, "task", "start", "T-0002", expect=1)
    t.ok(True, "선행 작업이 합쳐지기 전에는 시작하지 못한다")
    t.team(a, "task", "new", "--title", "x", "--goal", "g", "--done", "d", expect=1)
    t.ok(True, "PM 이 아니면 작업을 만들지 못한다")

    # 시작 · 로그 · 결과물
    t.team(a, "task", "start", "T-0001", "--worktree")
    wt = b / "alpha-wt" / "T-0001"
    t.ok(wt.exists() and t.git(wt, "branch", "--show-current") == "task/T-0001-alpha", "시작: 작업 브랜치와 작업 폴더")
    (wt / "src" / "prep.py").write_text("print('prep')\n", encoding="utf-8")
    t.git(wt, "add", "-A")
    t.git(wt, "commit", "-q", "-m", "T-0001: prep")
    t.team(wt, "log", "--kind", "결정", "--task", "T-0001", "--text", "빈 행은 버린다")
    logs = list((a / "team" / "characters" / "alpha" / "log").glob("*.md"))
    stale = "".join(p.read_text(encoding="utf-8") for p in (wt / "team" / "characters" / "alpha" / "log").glob("*.md"))
    t.ok(bool(logs) and "빈 행은 버린다" in logs[0].read_text(encoding="utf-8") and "빈 행은 버린다" not in stale,
         "로그: 작업 폴더에서 불러도 main 워크트리에 쓴다")
    work = b / "work"
    (work / "sub").mkdir(parents=True)
    (work / "a.csv").write_text("1\n", encoding="utf-8")
    (work / "sub" / "b.csv").write_text("2\n", encoding="utf-8")
    (work / "junk.tmp").write_text("x", encoding="utf-8")
    t.team(wt, "out", "push", "--task", "T-0001", "--src", str(work))
    da, db = shared / "alpha" / "T-0001" / "a.csv", shared / "alpha" / "T-0001" / "sub" / "b.csv"
    t.ok(da.exists() and db.exists() and not (shared / "alpha" / "T-0001" / "junk.tmp").exists(), "결과물: 내 하위 폴더에 반영(임시 파일 제외)")
    man = shared / "alpha" / "MANIFEST.json"
    m0, b0 = man.stat().st_mtime_ns, db.stat().st_mtime_ns
    time.sleep(1.1)
    out = t.team(wt, "out", "push", "--task", "T-0001", "--src", str(work))
    t.ok("새 파일 0 · 바뀐 파일 0 · 그대로 2" in out and man.stat().st_mtime_ns == m0, "결과물: 바뀐 것이 없으면 아무것도 다시 쓰지 않는다")
    (work / "a.csv").write_text("1\n3\n", encoding="utf-8")
    (work / "sub" / "b.csv").unlink()
    out = t.team(wt, "out", "push", "--task", "T-0001", "--src", str(work))
    t.ok("바뀐 파일 1" in out and da.read_text(encoding="utf-8") == "1\n3\n" and db.exists() and db.stat().st_mtime_ns == b0 and "사라진 파일 1" in out,
         "결과물: 바뀐 파일만 복사 · 사라진 파일은 지우지 않고 알린다")
    t.team(wt, "out", "verify")

    # 보고 · 합치기
    t.team(wt, "task", "report", "T-0001", "--result", "끝", expect=2)
    t.team(wt, "task", "report", "T-0001", "--result", "끝", "--check", "✓ 돈다", "--check", "✓ 올렸다", expect=2)
    t.ok(True, "보고: 완료 기준마다 점검 · 안정적 모드는 검증과 교차 검토 없이는 못 올린다")
    t.team(wt, "task", "report", "T-0001", "--result", "끝", "--check", "✓ 돈다", "--check", "✓ 올렸다", "--verified", "실행 확인", "--review", "Codex: 지적 없음")
    rep = (a / "team" / "characters" / "alpha" / "reports" / "T-0001.md").read_text(encoding="utf-8")
    t.ok("빈 행은 버린다" in rep and "task/T-0001-alpha" in rep, "보고서: 스스로 내린 결정과 작업물이 자동으로 들어간다")
    out = t.team(pm, "brief")
    t.ok("검토 대기" in out and "T-0001" in out, "PM 안내: 검토 대기 보고서")
    t.team(pm, "task", "accept", "T-0001")
    t.ok((pm / "src" / "prep.py").exists() and "완료" in (pm / "tasks" / "T-0001.md").read_text(encoding="utf-8"), "합치기: PM 이 작업 브랜치를 main 에 합치고 완료")

    # 질문 · 재작업
    t.team(c, "task", "start", "T-0002", "--worktree")
    wt2 = b / "beta-wt" / "T-0002"
    (wt2 / "usage.md").write_text("# 초안\n", encoding="utf-8")
    t.git(wt2, "add", "-A")
    t.git(wt2, "commit", "-q", "-m", "T-0002: 초안")
    t.team(wt2, "ask", "--task", "T-0002", "--text", "영어판도 만들까요?", "--option", "한국어만", "--option", "둘 다")
    t.team(wt2, "task", "report", "T-0002", "--result", "초안", "--check", "✓ 있다")
    t.ok(True, "보고: 의욕적 모드는 교차 검토 없이도 올린다")
    out = t.team(pm, "brief")
    t.ok("Q-beta-1" in out, "PM 안내: 열린 질문")
    t.team(pm, "answer", "Q-beta-1", "--text", "한국어만")
    t.team(pm, "task", "rework", "T-0002", "--note", "예제를 넣어라")
    out = t.team(c, "brief")
    t.ok("한국어만" in out and "재작업" in out, "캐릭터 안내: 사람의 답과 재작업 요청")
    t.team(c, "task", "start", "T-0002")
    (wt2 / "usage.md").write_text("# 초안\n예제\n", encoding="utf-8")
    t.git(wt2, "commit", "-q", "-am", "T-0002: 예제")
    t.team(wt2, "task", "report", "T-0002", "--result", "예제 추가", "--check", "✓ 있다")
    t.team(pm, "task", "accept", "T-0002")
    t.ok("예제" in (pm / "usage.md").read_text(encoding="utf-8"), "재작업 뒤 다시 보고 → 합치기")

    # 소유 규칙
    t.team(c, "sync")
    with open(c / "tasks" / "T-0002.md", "a", encoding="utf-8", newline="\n") as f:
        f.write("- 캐릭터가 손으로 고침\n")
    t.git(c, "add", "-A")
    t.git(c, "commit", "-q", "-m", "남의 파일")
    out = t.team(c, "sync", expect=1)
    t.ok("내 것이 아닌 파일" in out, "남의 관리 파일을 고친 커밋은 올리지 못한다")
    t.git(c, "reset", "-q", "--hard", "origin/main")
    t.team(pm, "task", "new", "--title", "세 번째", "--to", "beta", "--mode", "의욕적", "--goal", "g", "--done", "d")
    t.team(c, "task", "start", "T-0003", "--from", "task/T-0002-beta", "--worktree")
    wt3 = b / "beta-wt" / "T-0003"
    (wt3 / "CLAUDE.md").write_text("# 고침\n", encoding="utf-8")
    t.git(wt3, "commit", "-q", "-am", "보호 경로")
    out = t.team(wt3, "task", "report", "T-0003", "--result", "r", "--check", "✓ d", expect=1)
    t.ok("보호 경로" in out, "작업 브랜치가 보호 경로를 고치면 보고하지 못한다")

    # 동시에 올리기
    procs = [subprocess.Popen([sys.executable, str(d / "tools" / "team.py"), "log", "--text", f"동시 {i}"] + (["--project", "--kind", "메모"] if d == pm else []),
                              cwd=str(d), env=t.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) for i, d in enumerate((pm, a, c))]
    codes = [p.wait() for p in procs]
    t.team(pm, "sync")
    log = t.git(pm, "log", "--format=%s", "-n", "12")
    t.ok(codes == [0, 0, 0] and all(f"동시 {i}" in log for i in range(3)), "세 캐릭터가 동시에 올려도 모두 들어간다")
    js = json.loads(t.team(pm, "board", "--json"))
    t.ok(len(js["tasks"]) == 3 and not js["open_questions"], "상태판 요약")
    t.team(a, "check")
    t.ok(True, "복제본 점검")

    # 기다리기
    out = t.team(a, "wait", "--minutes", "0.03", "--every", "0.01")
    t.ok("WAIT: timeout" in out, "기다리기: 할 일이 없으면 시간 초과로 돌아온다")
    out = t.team(a, "interval")
    t.ok("1시간" in out and "기본값" in out, "확인 간격: 기본 1시간")
    t.team(a, "interval", "--minutes", "30")
    time.sleep(1.1)
    t.team(pm, "interval", "--minutes", "10", "--to", "alpha")
    t.team(a, "interval", "--minutes", "5", "--to", "beta", expect=1)
    t.team(a, "sync")
    out = t.team(a, "interval")
    t.ok("10분" in out and "PM 이 이 캐릭터에게 정함" in out, "확인 간격: 캐릭터가 직접 정한 값과 PM 이 정한 값 중 나중 것이 적용된다 · PM 만 남의 간격을 정한다")
    out = t.team(a, "wait", "--minutes", "0.03")
    t.ok("WAIT: timeout" in out and "origin 확인 0번" in out, "기다리기: 확인 간격이 되기 전에는 origin 을 다시 받지 않는다")
    w = subprocess.Popen([sys.executable, str(a / "tools" / "team.py"), "wait", "--minutes", "2", "--every", "0.02"], cwd=str(a), env=t.env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    time.sleep(1.5)
    t.team(pm, "task", "new", "--title", "네 번째", "--to", "alpha", "--mode", "의욕적", "--goal", "g", "--done", "d")
    try:
        out, _ = w.communicate(timeout=90)
    except subprocess.TimeoutExpired:
        w.kill()
        raise Fail("기다리기가 돌아오지 않았다")
    t.ok("WAIT: work" in out and "T-0004" in out, "기다리기: PM 이 배정하면 깨어난다")
