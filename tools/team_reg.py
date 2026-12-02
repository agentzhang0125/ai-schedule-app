#!/usr/bin/env python3
"""team_reg — 캐릭터 등록과 기기 등록 (표준 라이브러리).

  python tools/team.py join --id minsu --name 민수 --role "학습 담당" --outputs D:/Sync/프로젝트 --availability 상시 [--pm]
  python tools/team.py whoami
  python tools/team.py device show | update | set --availability 간헐 --hours "평일 저녁"
  python tools/team.py device dataset add --name imagenet-mini --path D:/data/imagenet-mini [--note …]
  python tools/team.py device dataset rm --name imagenet-mini

캐릭터 = 이 복제본(Orca 프로젝트) 하나. 이름표는 git 로컬 설정(orca.character·orca.outputs·orca.device)에 둔다 —
GitHub 에 올라가지 않고, 같은 복제본의 모든 워크트리에서 보인다.
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import socket
import subprocess
from pathlib import Path

import team_core as core
from team_core import say, die


# ---------- 기기 사양 수집 ----------
def _run(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=20, encoding="utf-8", errors="replace").stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def cpu_name() -> str:
    s = platform.system()
    try:
        if s == "Windows":
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
        if s == "Linux":
            for ln in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
                if ln.lower().startswith(("model name", "hardware")):
                    return ln.split(":", 1)[1].strip()
        if s == "Darwin":
            v = _run(["sysctl", "-n", "machdep.cpu.brand_string"])
            if v:
                return v
    except Exception:  # noqa: BLE001
        pass
    return platform.processor() or platform.machine() or "?"


def ram_gb() -> float | None:
    s = platform.system()
    try:
        if s == "Windows":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return round(m.ullTotalPhys / (1 << 30), 1)
        if s == "Linux":
            for ln in Path("/proc/meminfo").read_text().splitlines():
                if ln.startswith("MemTotal"):
                    return round(int(ln.split()[1]) / (1 << 20), 1)
        if s == "Darwin":
            v = _run(["sysctl", "-n", "hw.memsize"])
            if v:
                return round(int(v) / (1 << 30), 1)
    except Exception:  # noqa: BLE001
        pass
    return None


def gpus() -> list[dict]:
    smi = shutil.which("nvidia-smi")
    out = []
    if smi:
        for ln in _run([smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"]).splitlines():
            parts = [x.strip() for x in ln.split(",")]
            if len(parts) >= 2 and parts[1].isdigit():
                out.append({"name": parts[0], "vram_mb": int(parts[1])})
    if not out and platform.system() == "Darwin" and platform.machine() == "arm64":
        out.append({"name": "Apple Silicon (통합 메모리)", "vram_mb": None})
    return out


def disk(path: Path | None) -> dict | None:
    if not path:
        return None
    try:
        p = Path(path)
        while not p.exists() and p != p.parent:
            p = p.parent
        u = shutil.disk_usage(p)
        return {"path": str(path).replace("\\", "/"), "free_gb": round(u.free / (1 << 30)), "total_gb": round(u.total / (1 << 30))}
    except OSError:
        return None


def dir_size_gb(path: Path) -> float | None:
    try:
        total = 0
        for root, _dirs, files in os.walk(path):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
        return round(total / (1 << 30), 2)
    except OSError:
        return None


def collect() -> dict:
    return {
        "hostname": socket.gethostname(),
        "os": f"{platform.system()} {platform.release()}",
        "cpu": cpu_name(),
        "cores": os.cpu_count(),
        "ram_gb": ram_gb(),
        "gpus": gpus(),
        "disks": {"repo": disk(core.main_root()), "outputs": disk(core.outputs_root(required=False))},
        "tools": {t: bool(shutil.which(t)) for t in ("git", "orca", "claude", "codex", "uv", "nvidia-smi")},
    }


def default_device_id() -> str:
    s = re.sub(r"[^a-z0-9-]+", "-", socket.gethostname().lower()).strip("-")
    return (s or "device")[:31] if re.match(r"^[a-z]", s or "") else ("d-" + (s or "device"))[:31]


def dev_path(did: str) -> Path:
    return core.main_root() / "team" / "devices" / f"{did}.json"


def spec_line(d: dict) -> str:
    g = d.get("gpus") or []
    gtxt = ", ".join(f"{x['name']}" + (f" {round(x['vram_mb'] / 1024)}GB" if x.get("vram_mb") else "") for x in g) or "GPU 없음"
    free = ((d.get("disks") or {}).get("outputs") or (d.get("disks") or {}).get("repo") or {}).get("free_gb")
    return f"{d.get('cpu', '?')} · {d.get('cores', '?')}코어 · RAM {d.get('ram_gb', '?')}GB · {gtxt} · 남은 저장공간 {free if free is not None else '?'}GB"


# ---------- join ----------
PROFILE_BODY = """## 한눈에
- 누구: {name} ({cid}) — {role}
- 기기: {device}
- PM: {pm}

## 성격
{traits}

## 할 수 있는 일
{can}

## 못 하는 일 · 하지 않는 일
{cannot}
"""


def _bullets(items: list[str] | None, empty: str) -> str:
    items = [core.one_line(x) for x in (items or []) if core.one_line(x)]
    return "\n".join(f"- {x}" for x in items) if items else f"- {empty}"


def cmd_join(a) -> int:
    cid = (a.id or "").strip()
    if not core.ID_RE.match(cid):
        die("캐릭터 ID 는 영문 소문자로 시작하고 소문자·숫자·하이픈만 쓴다(2~31자). 예: minsu, gpu-box-1 — 한글 이름은 --name 으로", core.NEED_INPUT)
    core.ensure_main()
    core.pull()
    cur = core.cfg("orca.character")
    if cur and cur != cid:
        die(f"이 복제본은 이미 '{cur}' 다. 한 복제본은 한 캐릭터다 — 다른 캐릭터를 두려면 저장소를 다른 폴더에 한 번 더 복제해서 "
            "Orca 에 따로 추가한다")
    exists = (core.char_dir(cid) / "profile.md").exists()
    if exists and cur != cid and not a.adopt:
        die(f"'{cid}' 는 이미 등록된 캐릭터다. 다른 ID 를 쓰거나, 그 캐릭터를 이 복제본으로 옮기는 것이면(사람 결정) --adopt", core.NEED_INPUT)
    tm = core.team()
    if a.pm and tm.get("pm") and tm.get("pm") != cid:
        die(f"PM 은 이미 '{tm['pm']}' 다. PM 은 한 명이다")
    if not a.outputs and not core.cfg("orca.outputs"):
        die("공용 결과물 폴더 경로가 필요하다: --outputs (이 기기에서의 프로젝트 공용 동기화 폴더 경로)", core.NEED_INPUT)
    did = (a.device or core.cfg("orca.device") or default_device_id()).strip().lower()
    if not core.ID_RE.match(did):
        die(f"기기 ID 모양이 아니다: {did} (영문 소문자·숫자·하이픈) → --device 로 정한다", core.NEED_INPUT)
    dp = dev_path(did)
    dev = core.read_json(dp)
    if dev is None and a.availability not in core.AVAIL:
        die(f"새 기기 '{did}' 의 가동 형태가 필요하다: --availability 상시|간헐 (24시간 켜 두는 기기면 상시, 가끔 켜는 PC·랩탑이면 간헐)", core.NEED_INPUT)

    core.set_cfg("orca.character", cid)
    core.set_cfg("orca.device", did)
    if a.outputs:
        core.set_cfg("orca.outputs", str(Path(os.path.expandvars(os.path.expanduser(a.outputs)))).replace("\\", "/"))

    # 기기: 처음 등록하는 캐릭터가 그 기기 파일의 담당이 된다
    if dev is None:
        dev = {"schema": 1, "id": did, "keeper": cid, "availability": a.availability, "hours": a.hours or "",
               "datasets": [], **collect(), "updated": core.now()}
        core.write_json(dp, dev)
        say("✓", f"기기 등록: {did} ({a.availability}) — {spec_line(dev)}")
    elif dev.get("keeper") == cid:
        dev.update(collect())
        if a.availability in core.AVAIL:
            dev["availability"] = a.availability
        if a.hours is not None:
            dev["hours"] = a.hours
        dev["updated"] = core.now()
        core.write_json(dp, dev)
        say("✓", f"기기 갱신: {did} — {spec_line(dev)}")
    else:
        say("·", f"기기 {did} 는 '{dev.get('keeper')}' 가 담당한다 — 같은 기기의 캐릭터로 등록한다(자원을 나눠 쓴다)")

    if a.pm:
        tm = core.team()
        tm["pm"] = cid
        core.write_json(core.main_root() / "team" / "team.json", tm)

    # 프로필
    pp = core.char_dir(cid) / "profile.md"
    old_meta, _ = core.fm_parse(core.read_text(pp, "") or "")
    name = a.name or old_meta.get("name") or cid
    role = a.role or old_meta.get("role") or ("프로젝트 관리" if a.pm else "작업 캐릭터")
    pm_flag = "예" if (a.pm or core.team().get("pm") == cid) else "아니오"
    meta = {"id": cid, "name": name, "role": role, "device": did, "pm": pm_flag,
            "joined": old_meta.get("joined") or core.now()}
    _, old_body = core.fm_parse(core.read_text(pp, "") or "")
    if not exists or a.traits or a.can or a.cannot or a.name or a.role:
        body = PROFILE_BODY.format(name=name, cid=cid, role=role, device=did, pm=pm_flag,
                                   traits=_bullets([a.traits] if a.traits else None, "(적지 않음)"),
                                   can=_bullets(a.can, "(적지 않음)"), cannot=_bullets(a.cannot, "(적지 않음)"))
    else:
        body = old_body  # 다시 등록(기기 이동 등): 머리말만 고친다
    core.write_text(pp, core.fm_dump(meta, body))
    if not (core.char_dir(cid) / "status.json").exists():
        core.set_status(cid, state="대기", task="", note="등록")
    core.add_log(cid, "메모", f"등록: {name} ({cid}) · 역할 {role} · 기기 {did}" + (" · PM" if pm_flag == "예" else ""))
    if pm_flag == "예":
        core.add_project_log("등록", f"PM {name} ({cid}) · 기기 {did}")

    # 공용 폴더의 내 하위 폴더
    root = core.outputs_root(required=False)
    if root:
        try:
            (root / cid).mkdir(parents=True, exist_ok=True)
            say("✓", f"결과물 폴더: {root / cid}")
        except OSError as e:
            say("⚠", f"결과물 폴더를 만들지 못했다({root / cid}): {e} — 경로를 확인한다")
    core.publish(f"등록 {cid} ({name})")
    say("✓", f"캐릭터 등록: {name} ({cid}) · {role} · 기기 {did}" + (" · PM" if pm_flag == "예" else ""))
    if not core.team().get("pm"):
        say("⚠", "PM 이 아직 없다 — PM 캐릭터의 복제본에서 join --pm")
    say("→", "다음: python tools/team.py brief")
    return core.OK


def cmd_whoami(a) -> int:
    cid = core.me(required=False)
    if not cid:
        say("·", "이름표 없음 — 이 복제본은 아직 캐릭터가 아니다 → /join")
        return core.NEED_INPUT
    c = core.characters().get(cid, {})
    did = core.cfg("orca.device")
    d = core.devices().get(did, {})
    print(f"캐릭터: {c.get('name', cid)} ({cid}) · {c.get('role', '?')}" + (" · PM" if core.is_pm(cid) else ""))
    print(f"기기: {did} ({d.get('availability', '?')}" + (f", {d['hours']}" if d.get("hours") else "") + f") — {spec_line(d) if d else '등록 없음'}")
    print(f"저장소(main 워크트리): {core.main_root()}")
    print(f"공용 결과물 폴더: {core.cfg('orca.outputs') or '(없음)'} → 내 폴더: {cid}/")
    return core.OK


# ---------- device ----------
def _my_device(write: bool = False) -> tuple[str, dict]:
    did = core.cfg("orca.device")
    if not did:
        die("기기 이름표가 없다 → /join", core.NEED_INPUT)
    dev = core.read_json(dev_path(did))
    if dev is None:
        die(f"기기 {did} 의 등록 파일이 없다 → python tools/team.py join … 을 다시")
    if write and dev.get("keeper") != core.me():
        die(f"기기 {did} 파일은 '{dev.get('keeper')}' 가 담당한다 — 그 캐릭터의 세션에서 고친다")
    return did, dev


def cmd_device(a) -> int:
    if a.action == "show":
        devs = core.devices()
        if not devs:
            say("·", "등록된 기기가 없다")
            return core.OK
        chars = core.characters()
        for did, d in devs.items():
            who = [f"{c.get('name', cid)}({cid})" for cid, c in chars.items() if c.get("device") == did]
            print(f"■ {did} · {d.get('availability', '?')}" + (f" · {d['hours']}" if d.get("hours") else "")
                  + f" · 담당 {d.get('keeper')} · 갱신 {core.ago(d.get('updated'))}")
            print(f"  {spec_line(d)}")
            print(f"  캐릭터: {', '.join(who) or '-'}")
            for ds in d.get("datasets") or []:
                print(f"  데이터셋: {ds['name']} · {ds.get('size_gb', '?')}GB · {ds.get('path')}" + (f" · {ds['note']}" if ds.get("note") else ""))
        return core.OK
    core.pull()
    did, dev = _my_device(write=True)
    if a.action == "update":
        dev.update(collect())
        for ds in dev.get("datasets") or []:
            p = Path(ds.get("path", ""))
            ds["present"] = p.exists()
        msg = f"기기 {did} 사양 갱신"
    elif a.action == "set":
        if a.availability:
            if a.availability not in core.AVAIL:
                die("--availability 는 상시 또는 간헐")
            dev["availability"] = a.availability
        if a.hours is not None:
            dev["hours"] = a.hours
        msg = f"기기 {did} 가동 형태: {dev.get('availability')}" + (f" ({dev.get('hours')})" if dev.get("hours") else "")
    elif a.action == "dataset":
        ds = dev.setdefault("datasets", [])
        if a.op == "add":
            if not a.name or not a.path:
                die("dataset add 는 --name 과 --path 가 필요하다")
            p = Path(os.path.expandvars(os.path.expanduser(a.path)))
            if not p.exists():
                die(f"데이터셋 경로가 없다: {p}")
            ds[:] = [x for x in ds if x.get("name") != a.name]
            ds.append({"name": a.name, "path": str(p).replace("\\", "/"),
                       "size_gb": dir_size_gb(p) if p.is_dir() else round(p.stat().st_size / (1 << 30), 2),
                       "note": a.note or "", "present": True, "checked": core.now()})
            ds.sort(key=lambda x: x["name"])
            msg = f"기기 {did} 데이터셋 추가: {a.name}"
        elif a.op == "rm":
            n = len(ds)
            ds[:] = [x for x in ds if x.get("name") != a.name]
            if len(ds) == n:
                die(f"데이터셋 {a.name} 이 등록되어 있지 않다")
            msg = f"기기 {did} 데이터셋 등록 해제: {a.name} (파일은 지우지 않는다)"
        else:
            die("dataset add | rm")
    else:
        die("device show | update | set | dataset")
    dev["updated"] = core.now()
    core.write_json(dev_path(did), dev)
    core.add_log(core.me(), "메모", msg)
    core.publish(msg)
    say("✓", msg)
    return core.OK
