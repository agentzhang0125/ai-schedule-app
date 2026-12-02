#!/usr/bin/env python3
"""orca-team 공통 모듈 (표준 라이브러리만).

모든 팀 도구가 같은 규칙을 쓰도록 한곳에 모은다: 저장소·main 워크트리 찾기, 캐릭터 이름표(git 로컬 설정),
파일 소유 규칙, 잠금, 관리 파일 올리기(커밋 → rebase → 소유 확인 → push), 팀 자료 읽기.
규약 문서는 orca-team 스킬의 references/contracts.md.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

VERSION = "0.1.2"

try:  # Windows 한국어 콘솔(cp949)에서도 ✓·✗ 를 찍는다
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

TOOLS = Path(__file__).resolve().parent
HERE = TOOLS.parent  # 이 도구가 들어 있는 워크트리

# 종료 코드: 0 성공 · 1 오류·거부 · 2 사람 입력·결정 필요
OK, ERROR, NEED_INPUT = 0, 1, 2

MODES = ("안정적", "의욕적")
DEFAULT_MODE = "안정적"
OPEN_STATES = ("미배정", "배정", "재작업")
TASK_STATES = OPEN_STATES + ("완료", "취소")
CHAR_STATES = ("대기", "진행", "막힘", "보고함", "쉼")
AVAIL = ("상시", "간헐")
LOG_KINDS = ("한일", "결정", "실패", "결과", "메모")

# 관리 경로(주인이 정해져 있다)와 보호 경로(사람 승인 없이는 고치지 않는다)
MANAGED = ("team/", "tasks/", "PROJECT_LOG.md", "docs/BOARD.md", "docs/PROJECT.md")
PROTECTED = ("tools/", "CLAUDE.md", "AGENTS.md", ".claude/")

# 작업 모드별 행동 규칙 — 결과를 바꾸는 것은 '의욕'이라는 말이 아니라 이 규칙이다
MODE_RULES = {
    "안정적": [
        "범위: 요청한 범위만 한다. 더 좋은 생각은 고치지 말고 보고서의 '제안'에 적는다",
        "불확실하면: 멈추고 묻는다(python tools/team.py ask …). 추측으로 진행하지 않는다",
        "변경: 최소한만 바꾼다. 되돌릴 방법(커밋·백업)을 먼저 확보한다",
        "검증: 테스트나 재현으로 확인하고, 작성 벤더의 반대 벤더(Claude↔Codex)에게 교차 검토를 받는다 — 보고에 필수",
        "결과물: 검증된 결과 하나",
    ],
    "의욕적": [
        "범위: 목표에 도움이 되면 요청을 넘는 개선·추가 시도를 해도 된다. 무엇을 더 했는지 보고서에 적는다",
        "불확실하면: 가장 그럴듯한 쪽으로 진행하고 log --kind 결정 으로 남긴다",
        "변경: 작업 브랜치와 자기 결과물 폴더 안에서 자유롭게 실험한다",
        "검증: 빠른 확인이면 된다. 확인하지 못한 것은 '미확인'이라고 적는다",
        "결과물: 후보 여러 개와 초안도 좋다. 어느 것이 나은지 의견을 붙인다",
    ],
}
ASK_HUMAN = ("되돌릴 수 없는 일(데이터 삭제·기존 결과물 덮어쓰기·강제 푸시)", "비용이 드는 일(유료 API·크레딧·장시간 GPU 점유)",
             "작업의 목표나 범위를 바꾸는 일", "다른 캐릭터의 영역을 건드리는 일")

ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
TASK_RE = re.compile(r"^T-\d{4}$")


def say(sym: str, msg: str) -> None:
    print(f"{sym} {msg}", flush=True)


def die(msg: str, code: int = ERROR):
    say("✗", msg)
    sys.exit(code)


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def now_s() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def parse_dt(s: str | None):
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s.strip(), fmt)
        except ValueError:
            pass
    return None


def ago(s: str | None) -> str:
    d = parse_dt(s)
    if not d:
        return "-"
    m = int((datetime.now() - d).total_seconds() // 60)
    if m < 60:
        return f"{max(m, 0)}분 전"
    if m < 60 * 48:
        return f"{m // 60}시간 전"
    return f"{m // (60 * 24)}일 전"


def days_since(s: str | None) -> float | None:
    d = parse_dt(s)
    return None if not d else (datetime.now() - d).total_seconds() / 86400


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}TB"


def one_line(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip())


# ---------- 파일 IO ----------
def read_text(p: Path, default: str | None = None) -> str | None:
    try:
        return Path(p).read_text(encoding="utf-8")
    except FileNotFoundError:
        return default


def write_text(p: Path, text: str) -> None:
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".tmp{os.getpid()}")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    for i in range(20):  # Windows: 다른 프로세스가 잠깐 열고 있으면 다시
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            time.sleep(0.2 * (i + 1))
    os.replace(tmp, p)


def append_text(p: Path, text: str) -> None:
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8", newline="\n") as f:
        f.write(text)


def read_json(p: Path, default=None):
    t = read_text(p)
    if t is None:
        return default
    try:
        return json.loads(t)
    except json.JSONDecodeError as e:
        die(f"{p}: JSON 오류 {e}")


def write_json(p: Path, obj) -> None:
    write_text(p, json.dumps(obj, ensure_ascii=False, indent=1) + "\n")


def read_jsonl(p: Path) -> list:
    out = []
    for n, line in enumerate((read_text(p, "") or "").splitlines(), 1):
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as e:
                die(f"{p}:{n}: JSON 오류 {e}")
    return out


def append_jsonl(p: Path, row: dict) -> None:
    append_text(p, json.dumps(row, ensure_ascii=False) + "\n")


# ---------- 머리말(front matter): `키: 값` 한 줄씩, 값은 한 줄 문자열 ----------
def fm_parse(text: str) -> tuple[dict, str]:
    lines = (text or "").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text or ""
    meta, i = {}, 1
    while i < len(lines) and lines[i].strip() != "---":
        ln = lines[i]
        if ":" in ln and not ln.lstrip().startswith("#"):
            k, v = ln.split(":", 1)
            meta[k.strip()] = v.strip()
        i += 1
    return meta, "\n".join(lines[i + 1:]).lstrip("\n")


def fm_dump(meta: dict, body: str) -> str:
    head = "\n".join(f"{k}: {one_line(str(v))}" for k, v in meta.items() if v not in (None, ""))
    return f"---\n{head}\n---\n\n{(body or '').rstrip()}\n"


def split_list(v: str | None) -> list[str]:
    return [x.strip() for x in (v or "").split(",") if x.strip()]


# ---------- git ----------
class GitError(RuntimeError):
    pass


def git_run(args: list[str], cwd: Path | None = None, check: bool = True, env_extra: dict | None = None):
    env = dict(os.environ)
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    if env_extra:
        env.update(env_extra)
    r = subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=str(cwd or main_root()),
                       capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    if check and r.returncode != 0:
        raise GitError(f"git {' '.join(args)} → {r.returncode}: {(r.stderr or r.stdout).strip()[-600:]}")
    return r


def git(*args: str, cwd: Path | None = None) -> str:
    return git_run(list(args), cwd=cwd).stdout.strip()


def git_ok(*args: str, cwd: Path | None = None) -> bool:
    return git_run(list(args), cwd=cwd, check=False).returncode == 0


_MAIN: Path | None = None


def main_root() -> Path:
    """관리 파일은 언제나 main 워크트리에 쓴다 — 어느 워크트리에서 불러도 같은 곳을 가리킨다."""
    global _MAIN
    if _MAIN is None:
        r = subprocess.run(["git", "-c", "core.quotepath=false", "worktree", "list", "--porcelain"], cwd=str(HERE),
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            die("git 저장소가 아니다 — 저장소 안의 tools/ 에서 실행한다")
        first = next((ln[9:] for ln in r.stdout.splitlines() if ln.startswith("worktree ")), None)
        if not first:
            die("main 워크트리를 찾지 못했다")
        _MAIN = Path(first)
    return _MAIN


def rel(p: Path) -> str:
    try:
        return Path(p).resolve().relative_to(main_root().resolve()).as_posix()
    except ValueError:
        return str(p)


def cfg(key: str) -> str:
    return git_run(["config", "--local", "--get", key], check=False).stdout.strip()


def set_cfg(key: str, value: str) -> None:
    git("config", "--local", key, value)


def has_remote() -> bool:
    return "origin" in git("remote").split()


def team() -> dict:
    return read_json(main_root() / "team" / "team.json", {}) or {}


def branch_name() -> str:
    return team().get("branch") or "main"


def ensure_main() -> None:
    cur = git_run(["symbolic-ref", "--short", "HEAD"], check=False).stdout.strip()
    if cur != branch_name():
        die(f"main 워크트리({main_root()})가 '{cur or '분리된 HEAD'}' 에 있다 — '{branch_name()}' 로 돌려놓는다. "
            "작업물은 작업 브랜치의 워크트리에서 한다")


# ---------- 캐릭터 이름표 ----------
def me(required: bool = True) -> str:
    v = cfg("orca.character")
    if not v and required:
        die("이 복제본에는 캐릭터 이름표가 없다 → /join (python tools/team.py join …)", NEED_INPUT)
    return v


def is_pm(who: str | None = None) -> bool:
    return bool(team().get("pm")) and team().get("pm") == (who or me())


def need_pm() -> None:
    if not is_pm():
        die(f"PM 만 할 수 있는 일이다 (PM: {team().get('pm') or '아직 없음'}, 나: {me()})")


def outputs_root(required: bool = True) -> Path | None:
    v = cfg("orca.outputs")
    if not v:
        if required:
            die("공용 결과물 폴더가 설정되지 않았다 → python tools/team.py join --outputs (경로) 또는 "
                "git config --local orca.outputs (경로)", NEED_INPUT)
        return None
    return Path(os.path.expandvars(os.path.expanduser(v)))


# ---------- 팀 자료 읽기 ----------
def char_dir(cid: str) -> Path:
    return main_root() / "team" / "characters" / cid


def characters() -> dict:
    out = {}
    base = main_root() / "team" / "characters"
    if base.exists():
        for d in sorted(base.iterdir()):
            t = read_text(d / "profile.md")
            if t is None:
                continue
            meta, body = fm_parse(t)
            meta.setdefault("id", d.name)
            meta["_body"] = body
            out[d.name] = meta
    return out


def status_of(cid: str) -> dict:
    return read_json(char_dir(cid) / "status.json", {}) or {}


def devices() -> dict:
    out = {}
    base = main_root() / "team" / "devices"
    if base.exists():
        for p in sorted(base.glob("*.json")):
            out[p.stem] = read_json(p, {}) or {}
    return out


def tasks() -> list[dict]:
    out = []
    base = main_root() / "tasks"
    if base.exists():
        for p in sorted(base.glob("T-*.md")):
            meta, body = fm_parse(read_text(p, ""))
            meta.setdefault("id", p.stem)
            meta.setdefault("state", "미배정")
            meta.setdefault("mode", DEFAULT_MODE)
            meta.setdefault("round", "1")
            out.append({"id": p.stem, "path": p, "meta": meta, "body": body})
    return out


def task(tid: str) -> dict:
    tid = norm_tid(tid)
    for t in tasks():
        if t["id"] == tid:
            return t
    die(f"작업 {tid} 이 없다 → python tools/team.py task list")


def norm_tid(tid: str) -> str:
    tid = (tid or "").strip().upper()
    if re.fullmatch(r"\d{1,4}", tid):
        tid = f"T-{int(tid):04d}"
    if not TASK_RE.match(tid):
        die(f"작업 ID 모양이 아니다: {tid} (예: T-0012)")
    return tid


def save_task(t: dict) -> None:
    write_text(t["path"], fm_dump(t["meta"], t["body"]))


def report_of(cid: str, tid: str) -> dict | None:
    p = char_dir(cid) / "reports" / f"{tid}.md"
    t = read_text(p)
    if t is None:
        return None
    meta, body = fm_parse(t)
    return {"path": p, "meta": meta, "body": body}


def phase(t: dict) -> str:
    """작업이 지금 어디에 있는지 — PM 이 쓴 상태와 담당 캐릭터의 파일을 합쳐서 본다."""
    m = t["meta"]
    st = m.get("state", "미배정")
    if st in ("완료", "취소"):
        return st
    who = m.get("assignee")
    if not who or st == "미배정":
        return "미배정"
    rep = report_of(who, t["id"])
    if rep and rep["meta"].get("round") == m.get("round", "1"):
        return "검토 대기"
    s = status_of(who)
    if s.get("task") == t["id"] and s.get("state") in ("진행", "막힘"):
        return "막힘" if s.get("state") == "막힘" else "진행"
    return "재작업 대기" if st == "재작업" else "시작 전"


def overdue(t: dict) -> bool:
    due = parse_dt(t["meta"].get("due"))
    return bool(due) and phase(t) in ("시작 전", "진행", "막힘", "재작업 대기") and due.date() < datetime.now().date()


def questions() -> list[dict]:
    """모든 캐릭터의 질문과, 누가 기록했든 그 답을 합친다."""
    qs, ans = [], {}
    for cid in characters():
        for a in read_jsonl(char_dir(cid) / "answers.jsonl"):
            ans.setdefault(a.get("q"), []).append({**a, "recorded_by": cid})
    for cid in characters():
        for q in read_jsonl(char_dir(cid) / "questions.jsonl"):
            a = sorted(ans.get(q.get("id"), []), key=lambda x: x.get("at", ""))
            qs.append({**q, "asker": cid, "answers": a})
    return sorted(qs, key=lambda q: q.get("at", ""))


# ---------- 로그와 상태 (쓰는 쪽은 언제나 자기 것만) ----------
def log_file(who: str) -> Path:
    return char_dir(who) / "log" / f"{datetime.now():%Y-%m}.md"


def add_log(who: str, kind: str, text: str, tid: str | None = None) -> None:
    p = log_file(who)
    if not p.exists():
        write_text(p, f"# {who} 작업 로그 {datetime.now():%Y-%m}\n\n> 추가만 한다. 한 줄 = 시각 · 작업 · 종류 · 내용\n\n")
    append_text(p, f"- {now()} · {tid or '-'} · {kind} · {one_line(text)}\n")


def add_project_log(kind: str, text: str, tid: str | None = None) -> None:
    p = main_root() / "PROJECT_LOG.md"
    if not p.exists():
        write_text(p, "# 프로젝트 로그\n\n> PM 만 쓴다. 추가만 한다. 한 줄 = 시각 · 작업 · 종류 · 내용\n\n")
    append_text(p, f"- {now()} · {tid or '-'} · {kind} · {one_line(text)}\n")


def read_log(p: Path) -> list[dict]:
    out = []
    for ln in (read_text(p, "") or "").splitlines():
        if ln.startswith("- "):
            parts = ln[2:].split(" · ", 3)
            if len(parts) == 4:
                out.append({"at": parts[0], "task": parts[1], "kind": parts[2], "text": parts[3]})
    return out


def my_logs(who: str, tid: str | None = None, kind: str | None = None) -> list[dict]:
    rows = []
    d = char_dir(who) / "log"
    if d.exists():
        for p in sorted(d.glob("*.md")):
            rows += read_log(p)
    return [r for r in rows if (not tid or r["task"] == tid) and (not kind or r["kind"] == kind)]


def set_status(who: str, **fields) -> dict:
    s = status_of(who) or {"character": who}
    s.update({k: v for k, v in fields.items() if v is not None})
    s["character"] = who
    s["updated"] = now()
    write_json(char_dir(who) / "status.json", s)
    return s


# ---------- 확인 간격 (wait 가 origin 을 얼마나 자주 보는가) ----------
DEFAULT_CHECK_MINUTES = 60.0
MIN_CHECK_MINUTES, MAX_CHECK_MINUTES = 1.0, 1440.0


def check_minutes(who: str) -> tuple[float, str]:
    """(분, 어디서 온 값인가). 캐릭터에게 직접 정한 값과 PM 이 그 캐릭터에게 정한 값은 나중에 정한 쪽이 이긴다.
    둘 다 없으면 PM 이 정한 팀 기본값, 그것도 없으면 60분."""
    tm = team()
    own = read_json(char_dir(who) / "settings.json", {}) or {}
    by_pm = (tm.get("check_minutes_by") or {}).get(who) or {}
    cands = []  # (정한 시각, 같은 시각이면 PM 쪽, 분, 출처)
    if own.get("check_minutes"):
        cands.append((own.get("check_at", ""), 0, float(own["check_minutes"]), "이 캐릭터에게 직접 정함"))
    if by_pm.get("minutes"):
        cands.append((by_pm.get("at", ""), 1, float(by_pm["minutes"]), "PM 이 이 캐릭터에게 정함"))
    if cands:
        at, _, m, src = max(cands, key=lambda x: (x[0], x[1]))
        return m, f"{src}, {at[:16]}"
    if tm.get("check_minutes"):
        return float(tm["check_minutes"]), "PM 이 정한 팀 기본값"
    return DEFAULT_CHECK_MINUTES, "기본값"


def fmt_minutes(m: float) -> str:
    return f"{m:g}분" if m < 60 or m % 60 else f"{m / 60:g}시간"


def last_synced() -> float:
    """origin 을 마지막으로 받아 온 시각(초). 어떤 명령이 받았든 '확인'으로 친다."""
    try:
        return (_common_dir() / "orca-team.synced").stat().st_mtime
    except FileNotFoundError:
        return 0.0


# ---------- 소유 규칙 ----------
def owned_prefixes(who: str | None = None) -> list[str]:
    who = who or me()
    own = [f"team/characters/{who}/"]
    for did, d in devices().items():
        if d.get("keeper") == who:
            own.append(f"team/devices/{did}.json")
    tm = team()
    if tm.get("pm") == who or not tm.get("pm"):
        # PM 이 정해지기 전에는 첫 PM 이 team.json 을 쓸 수 있어야 한다
        own.append("team/team.json")
    if tm.get("pm") == who:
        own += ["tasks/", "PROJECT_LOG.md", "docs/BOARD.md", "docs/PROJECT.md"]
    return own


def is_owned(path: str, own: list[str]) -> bool:
    return any(path == o or (o.endswith("/") and path.startswith(o)) for o in own)


def under(path: str, prefixes) -> bool:
    return any(path == o or (o.endswith("/") and path.startswith(o)) for o in prefixes)


def changed_files() -> list[str]:
    out = git_run(["status", "--porcelain", "-z", "--untracked-files=all"]).stdout
    parts, files, i = out.split("\0"), [], 0
    while i < len(parts):
        e = parts[i]
        if len(e) > 3:
            files.append(e[3:])
            if e[0] in "RC":  # 이름 바꿈: 다음 토큰은 옛 경로
                i += 1
        i += 1
    return files


# ---------- 잠금 (같은 복제본의 여러 워크트리·워커가 동시에 부를 때) ----------
_LOCK_DEPTH = 0


@contextmanager
def lock(timeout: float = 240.0):
    global _LOCK_DEPTH
    if _LOCK_DEPTH:
        _LOCK_DEPTH += 1
        try:
            yield
        finally:
            _LOCK_DEPTH -= 1
        return
    lp = _common_dir() / "orca-team.lock"
    t0 = time.time()
    while True:
        try:
            fd = os.open(lp, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()} {now()}".encode())
            os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - lp.stat().st_mtime > 180:  # 죽은 프로세스가 남긴 잠금
                    lp.unlink()
                    continue
            except FileNotFoundError:
                continue
            if time.time() - t0 > timeout:
                die(f"다른 팀 도구가 실행 중이다(잠금 {lp}) — 잠시 뒤 다시")
            time.sleep(0.3)
    _LOCK_DEPTH = 1
    try:
        yield
    finally:
        _LOCK_DEPTH = 0
        try:
            lp.unlink()
        except FileNotFoundError:
            pass


# ---------- 관리 파일 올리기 ----------
def _ident_env(who: str) -> dict:
    name = characters().get(who, {}).get("name") or who
    env = {"GIT_AUTHOR_NAME": f"{name} ({who})", "GIT_AUTHOR_EMAIL": f"{who}@orca-team.local"}
    if not git_run(["config", "--get", "user.email"], check=False).stdout.strip():
        env.update({"GIT_COMMITTER_NAME": f"{name} ({who})", "GIT_COMMITTER_EMAIL": f"{who}@orca-team.local"})
    return env


def guard_push(who: str) -> None:
    """올리려는 커밋이 남의 관리 파일을 건드리면 막는다 (한 파일은 한 캐릭터만 쓴다)."""
    br = branch_name()
    if not git_ok("rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{br}"):
        return
    files = [f for f in git("diff", "--name-only", f"origin/{br}", "HEAD").splitlines() if f]
    own = owned_prefixes(who)
    if is_pm(who):
        # PM 은 작업물을 합치므로 관리 경로 밖은 올릴 수 있다. 남의 캐릭터·기기 파일만 막는다.
        bad = [f for f in files if under(f, ("team/characters/", "team/devices/")) and not is_owned(f, own)]
        prot = [f for f in files if under(f, PROTECTED)]
        if prot:
            say("⚠", "보호 경로가 바뀐 커밋을 올린다(사람 승인 사항): " + ", ".join(prot[:5]))
    else:
        bad = [f for f in files if not is_owned(f, own)]
    if bad:
        die("내 것이 아닌 파일을 고친 커밋이 main 에 있어 올리지 않았다: " + ", ".join(bad[:8]) + (" …" if len(bad) > 8 else "")
            + f"\n→ 작업물은 작업 브랜치에서, 관리 파일은 자기 것만. 되돌린 뒤 python tools/team.py sync"
            + f"\n  (올리지 않은 커밋 보기: git log origin/{br}..HEAD --stat)")


_OFFLINE = False  # 한 번 닿지 못했으면 같은 실행 안에서는 다시 시도하지 않는다
QUIET_OFFLINE = False  # wait 처럼 오래 도는 명령이 켠다 — 닿지 못할 때마다 경고하지 않는다


def sync_remote(who: str | None = None, quiet: bool = False, push: bool = True) -> bool:
    """origin 의 main 을 받아 그 위에 내 커밋을 다시 얹고(rebase) 올린다. 오프라인이면 False.
    push=False 면 받기만 한다(이름표가 없는 복제본)."""
    who = who or me()
    if not has_remote():
        if not quiet:
            say("⚠", "원격(origin)이 없다 — 커밋만 했다. GitHub 저장소를 연결하면 sync 로 올라간다")
        return False
    global _OFFLINE
    if _OFFLINE:
        return False
    br = branch_name()
    for attempt in range(4):
        f = git_run(["fetch", "--quiet", "origin"], check=False)
        if f.returncode != 0:
            _OFFLINE = True
            if not QUIET_OFFLINE:
                say("⚠", "원격에 닿지 못했다 — 커밋은 남아 있고 다음 sync 때 올라간다 (" + one_line(f.stderr)[-120:] + ")")
            return False
        if not git_ok("rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{br}"):
            if not push:
                return True
            p = git_run(["push", "--quiet", "-u", "origin", f"HEAD:{br}"], check=False)  # 빈 원격에 처음 올리기
            if p.returncode == 0:
                return True
            say("⚠", "처음 올리기 실패: " + one_line(p.stderr)[-160:])
            return False
        r = git_run(["rebase", "--autostash", "--rebase-merges", f"origin/{br}"], check=False)
        if r.returncode != 0:
            git_run(["rebase", "--abort"], check=False)
            die("origin 의 변경과 내 변경이 부딪혔다 — 같은 파일을 두 캐릭터가 고쳤다는 뜻이다. "
                f"git status 로 확인하고 사람에게 알린다\n{one_line(r.stderr or r.stdout)[-300:]}")
        if git("rev-list", "--count", f"origin/{br}..HEAD") == "0" or not push:
            return True
        guard_push(who)
        p = git_run(["push", "--quiet", "origin", f"HEAD:{br}"], check=False)
        if p.returncode == 0:
            return True
        time.sleep(1 + attempt)  # 다른 캐릭터가 먼저 올렸다 — 다시 받아서 얹는다
    say("⚠", "올리지 못했다(계속 밀림) — 잠시 뒤 python tools/team.py sync")
    return False


def publish(msg: str, push: bool = True, who: str | None = None) -> bool:
    """내 관리 파일 중 바뀐 것만 커밋하고 올린다. 남의 파일이 고쳐져 있으면 건드리지 않고 알린다."""
    who = who or me()
    with lock():
        ensure_main()
        own = owned_prefixes(who)
        ch = changed_files()
        mine = [f for f in ch if is_owned(f, own)]
        foreign = [f for f in ch if under(f, MANAGED) and not is_owned(f, own)]
        if foreign:
            say("⚠", "내 것이 아닌 관리 파일이 고쳐져 있다(올리지 않는다, 되돌릴 것): " + ", ".join(foreign[:6]))
        if mine:
            git("add", "--", *mine)
            git_run(["commit", "--quiet", "-m", f"team({who}): {one_line(msg)}", "--", *mine], env_extra=_ident_env(who))
        if push:
            return sync_remote(who)
        return False


def _common_dir() -> Path:
    common = Path(git("rev-parse", "--git-common-dir"))
    return common if common.is_absolute() else main_root() / common


def pull(quiet: bool = True, fresh: float = 0) -> bool:
    """남들이 올린 것을 받고, 내가 못 올린 커밋이 있으면 올린다.
    fresh 초 안에 이미 받았으면 건너뛴다(읽기 명령이 연달아 불릴 때)."""
    mark = _common_dir() / "orca-team.synced"
    if fresh:
        try:
            if time.time() - mark.stat().st_mtime < fresh:
                return True
        except FileNotFoundError:
            pass
    with lock():
        ensure_main()
        if not has_remote():
            return False
        who = me(required=False)
        ok = sync_remote(who or "-", quiet=quiet, push=bool(who))
        if ok:
            mark.write_text(now(), encoding="utf-8")
        return ok


def refresh() -> bool:
    """읽기 명령용: 방금(20초 안) 받았으면 다시 받지 않는다."""
    return pull(fresh=20)


# ---------- 표 ----------
def width(s: str) -> int:
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in s)


def table(rows: list[list[str]], head: list[str]) -> str:
    rows = [[str(c) if c is not None else "" for c in r] for r in rows]
    w = [max(width(h), *(width(r[i]) for r in rows)) if rows else width(h) for i, h in enumerate(head)]
    def fmt(r):
        return "  ".join(c + " " * (w[i] - width(c)) for i, c in enumerate(r)).rstrip()
    return "\n".join([fmt(head), "  ".join("-" * x for x in w)] + [fmt(r) for r in rows])


def md_table(rows: list[list[str]], head: list[str]) -> str:
    esc = lambda c: str(c if c is not None else "").replace("|", "/")
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "|".join(" --- " for _ in head) + "|"]
                     + ["| " + " | ".join(esc(c) for c in r) + " |" for r in rows])
