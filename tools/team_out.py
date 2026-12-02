#!/usr/bin/env python3
"""team_out — 결과물을 공용 폴더의 내 하위 폴더에 '바뀐 파일만' 반영한다 (표준 라이브러리).

  out push --task T-0012 --src (폴더나 파일) [--dest 하위경로] [--include "*.pt"] [--exclude "*.log"] [--dry-run]
  out status --task T-0012 --src … [--dest …]          무엇이 반영될지 보기만 한다 (= push --dry-run)
  out list [--task T-0012] [--who minsu]                 누가 어떤 결과물을 올렸나 (git 에 있는 요약)
  out verify [--task T-0012]                              공용 폴더의 내 파일을 목록과 대조한다 (동기화 중 깨짐 확인)

공용 폴더: <orca.outputs>/<내 ID>/…  — 자기 하위 폴더에만 쓴다. 다른 캐릭터의 폴더는 읽기만 한다.
파일 목록: <orca.outputs>/<내 ID>/MANIFEST.json (경로·크기·수정 시각·sha256·작업). 요약은 git 의 team/characters/<내 ID>/outputs.json.
전부 덮어쓰지 않는다: 크기와 수정 시각이 같으면 건너뛰고, 다르면 해시로 확인한 뒤 바뀐 파일만 복사한다.
사라진 파일은 지우지 않고 알리기만 한다 — 삭제는 사람에게 묻는 일이다.
"""
from __future__ import annotations

import fnmatch
import hashlib
import os
import shutil
import time
from pathlib import Path

import team_core as core
from team_core import say, die

SKIP_DIRS = {".git", "__pycache__", ".venv", "node_modules", ".ipynb_checkpoints"}
SKIP_FILES = ("*.tmp", "*.tmp~", ".~*", "~$*", ".DS_Store", "Thumbs.db", "desktop.ini", "MANIFEST.json")
SUMMARY_MAX = 5000  # git 요약에 파일 단위로 적는 상한 — 넘으면 폴더 단위로 줄인다


def sha256_file(p: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def my_root() -> Path:
    return core.outputs_root() / core.me()


def load_manifest(root: Path) -> dict:
    m = core.read_json(root / "MANIFEST.json")
    if m is None:
        m = {"schema": 1, "character": core.me(), "files": {}}
    m.setdefault("files", {})
    return m


def walk(src: Path, include: list[str], exclude: list[str]) -> list[tuple[Path, str]]:
    """(원본 경로, src 기준 상대 경로) 목록."""
    if src.is_file():
        return [(src, src.name)]
    out = []
    for root, dirs, files in os.walk(src):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for f in sorted(files):
            p = Path(root) / f
            r = p.relative_to(src).as_posix()
            if any(fnmatch.fnmatch(f, pat) for pat in SKIP_FILES):
                continue
            if include and not any(fnmatch.fnmatch(r, pat) or fnmatch.fnmatch(f, pat) for pat in include):
                continue
            if any(fnmatch.fnmatch(r, pat) or fnmatch.fnmatch(f, pat) for pat in exclude):
                continue
            out.append((p, r))
    return out


def copy_atomic(src: Path, dst: Path) -> None:
    """임시 이름으로 다 쓴 뒤 이름을 바꾼다 — 쓰다 만 파일이 동기화되지 않게."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".~{dst.name}.tmp")
    shutil.copyfile(src, tmp)
    st = src.stat()
    os.utime(tmp, (st.st_atime, st.st_mtime))
    for i in range(20):
        try:
            os.replace(tmp, dst)
            return
        except PermissionError:  # Windows: 동기화 프로그램이 잠깐 잡고 있을 때
            time.sleep(0.3 * (i + 1))
    os.replace(tmp, dst)


def write_summary(who: str, man: dict) -> None:
    files = man.get("files", {})
    out = {"schema": 1, "character": who, "updated": core.now(), "count": len(files),
           "size": sum(v.get("size", 0) for v in files.values())}
    if len(files) <= SUMMARY_MAX:
        out["files"] = {k: {"size": v.get("size", 0), "sha256": (v.get("sha256") or "")[:16], "task": v.get("task", ""),
                            "updated": v.get("updated", "")} for k, v in sorted(files.items())}
    else:
        dirs: dict = {}
        for k, v in files.items():
            d = dirs.setdefault(k.rsplit("/", 1)[0] if "/" in k else ".", {"count": 0, "size": 0, "tasks": set()})
            d["count"] += 1
            d["size"] += v.get("size", 0)
            d["tasks"].add(v.get("task", ""))
        out["dirs"] = {k: {"count": v["count"], "size": v["size"], "tasks": sorted(t for t in v["tasks"] if t)} for k, v in sorted(dirs.items())}
        out["note"] = f"파일이 {SUMMARY_MAX}개를 넘어 폴더 단위로 요약했다. 파일별 목록은 공용 폴더의 MANIFEST.json"
    core.write_json(core.char_dir(who) / "outputs.json", out)


human = core.human


def cmd_push(a, dry: bool = False) -> int:
    who = core.me()
    dry = dry or a.dry_run
    tid = core.norm_tid(a.task)
    t = core.task(tid)
    if t["meta"].get("assignee") != who and not core.is_pm(who):
        die(f"{tid} 의 담당은 {t['meta'].get('assignee') or '없음'} 이다 — 자기 작업의 결과물만 올린다")
    src = Path(os.path.expandvars(os.path.expanduser(a.src))).resolve()
    if not src.exists():
        die(f"원본이 없다: {src}")
    root = my_root()
    dest_rel = (a.dest or tid).strip("/").replace("\\", "/")
    if ".." in dest_rel.split("/"):
        die("--dest 는 내 폴더 안의 하위 경로여야 한다")
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        die(f"공용 폴더에 닿지 못했다({root}): {e} — 동기화 드라이브가 켜져 있는지 확인한다")
    if root.resolve() in src.parents or src == root.resolve():
        die("원본이 공용 폴더의 내 하위 폴더 안에 있다 — 작업은 다른 곳에서 하고, 필요한 것만 올린다")
    man = load_manifest(root)
    files = man["files"]
    items = walk(src, a.include or [], a.exclude or [])
    new, changed, same, nbytes, touched = [], [], 0, 0, False
    seen = set()
    for p, r in items:
        key = f"{dest_rel}/{r}"
        seen.add(key)
        st = p.stat()
        e = files.get(key)
        dst = root / key
        if e and e.get("src_size") == st.st_size and e.get("src_mtime") == int(st.st_mtime) and dst.exists() and dst.stat().st_size == st.st_size:
            same += 1
            continue
        digest = sha256_file(p)
        if e and e.get("sha256") == digest and dst.exists() and dst.stat().st_size == st.st_size:
            same += 1  # 내용은 같다 — 원본의 수정 시각만 달라졌다
            if not dry:
                e.update({"src_size": st.st_size, "src_mtime": int(st.st_mtime)})
                touched = True
            continue
        (changed if e else new).append(key)
        nbytes += st.st_size
        if not dry:
            copy_atomic(p, dst)
            files[key] = {"size": st.st_size, "mtime": int(st.st_mtime), "sha256": digest, "task": tid, "updated": core.now(),
                          "src_size": st.st_size, "src_mtime": int(st.st_mtime)}
    prefix = dest_rel + "/"
    gone = sorted(k for k in files if k.startswith(prefix) and k not in seen) if src.is_dir() and not (a.include or a.exclude) else []
    label = "반영하면" if dry else "반영"
    say("·" if dry else "✓", f"{label}: 새 파일 {len(new)} · 바뀐 파일 {len(changed)} · 그대로 {same} · 복사 {human(nbytes)} → {root / dest_rel}")
    for k in (new + changed)[:15]:
        print(f"  {'+' if k in new else '~'} {k}")
    if len(new) + len(changed) > 15:
        print(f"  … 외 {len(new) + len(changed) - 15}개")
    if gone:
        say("⚠", f"원본에서 사라진 파일 {len(gone)}개는 공용 폴더에 그대로 둔다(지우지 않는다). 지울지는 사람에게 묻는다:")
        for k in gone[:10]:
            print(f"  ? {k}")
    if dry:
        return core.OK
    if new or changed or touched or not (root / "MANIFEST.json").exists():
        if new or changed:
            man["updated"] = core.now()
        core.write_json(root / "MANIFEST.json", man)  # 바뀐 것이 없으면 목록 파일도 다시 쓰지 않는다
    if new or changed or not (core.char_dir(who) / "outputs.json").exists():
        write_summary(who, man)
    if new or changed or gone:
        core.add_log(who, "결과", f"결과물 반영 {dest_rel}/: 새 {len(new)} · 바뀜 {len(changed)} · 그대로 {same}"
                     + (f" · 원본에서 사라짐 {len(gone)}(지우지 않음)" if gone else ""), tid)
    core.publish(f"결과물 {tid}: 새 {len(new)} · 바뀜 {len(changed)}")
    return core.OK


def cmd_list(a) -> int:
    chars = core.characters()
    who = a.who or None
    tid = core.norm_tid(a.task) if a.task else None
    any_row = False
    for cid in chars:
        if who and cid != who:
            continue
        o = core.read_json(core.char_dir(cid) / "outputs.json", {}) or {}
        files = {k: v for k, v in (o.get("files") or {}).items() if not tid or v.get("task") == tid}
        if not files and not o.get("dirs"):
            continue
        any_row = True
        print(f"■ {cid}/ — 파일 {o.get('count', len(files))}개 · {human(o.get('size', 0))} · 갱신 {o.get('updated', '-')}")
        if o.get("dirs") and not tid:
            for d, v in list(o["dirs"].items())[:40]:
                print(f"  {d}/  {v['count']}개 · {human(v['size'])} · {','.join(v['tasks'])}")
        rows = [[k, human(v.get("size", 0)), v.get("task", ""), v.get("updated", "")] for k, v in files.items()]
        if rows:
            print("  " + core.table(rows[:60], ["경로", "크기", "작업", "반영"]).replace("\n", "\n  "))
            if len(rows) > 60:
                print(f"  … 외 {len(rows) - 60}개")
    if not any_row:
        say("·", "올라온 결과물이 없다")
    return core.OK


def cmd_verify(a) -> int:
    who = core.me()
    root = my_root()
    man = load_manifest(root)
    tid = core.norm_tid(a.task) if a.task else None
    bad, n = [], 0
    for k, v in sorted(man["files"].items()):
        if tid and v.get("task") != tid:
            continue
        n += 1
        p = root / k
        if not p.exists():
            bad.append(f"없음 {k}")
        elif p.stat().st_size != v.get("size") or sha256_file(p) != v.get("sha256"):
            bad.append(f"다름 {k}")
    if bad:
        for b in bad[:30]:
            say("✗", b)
        say("→", "원본이 있으면 out push 로 다시 반영한다. 원본이 없으면 사람에게 알린다")
        return core.ERROR
    say("✓", f"{who}/ 파일 {n}개가 목록과 같다")
    return core.OK
