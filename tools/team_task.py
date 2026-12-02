#!/usr/bin/env python3
"""team_task — 작업 만들기·배정·시작·보고·검토·합치기 (표준 라이브러리).

PM:
  task new --title "…" [--to minsu] [--mode 안정적|의욕적] [--due 2026-12-10] [--needs "gpu>=12,상시,dataset:imagenet-mini"]
           [--after T-0003] --goal "…" --done "기준 1" --done "기준 2" [--outputs "공용 폴더에 올릴 것"] [--body-file spec.md]
  task set T-0012 [--to jiho] [--mode …] [--due …] [--needs …] [--after …] [--title …]
  task candidates [--needs "gpu,상시"]          누구에게 줄 수 있는지 (기기 사양·가동 형태·지금 일의 양)
  task accept T-0012 [--note …]                 보고서 검토 뒤: 작업 브랜치를 main 에 합치고 완료
  task rework T-0012 --note "무엇을 다시"       다시 요청 (회차 +1)
  task reassign T-0012 --to jiho --note "사람 결정: …"    회수·담당 변경 (사람이 정한 뒤에만)
  task cancel T-0012 --note "…"
캐릭터:
  task list [--mine] [--all] [--json] · task show T-0012
  task start T-0012 [--worktree [경로]] [--from 이어받을-브랜치]
  task report T-0012 --result "한 줄" --check "✓ 기준 1 …" … [--verified "…"] [--review "…"] [--assume "…"] [--propose "…"] [--no-branch]

작업물은 작업 브랜치 task/<작업>-<캐릭터> 에서만 하고, PM 이 검토한 뒤 main 에 합친다. 관리 파일은 이 도구가 main 에 쓴다.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import team_core as core
from team_core import say, die

BODY = """## 목표
{goal}

## 완료 기준
{done}

## 결과물
- 저장소: 작업 브랜치 `task/{tid}-<담당>` (PM 이 검토 뒤 main 에 합친다)
- 공용 폴더: {outputs}

## 메모
{note}
"""


def criteria(body: str) -> list[str]:
    m = re.search(r"^## 완료 기준\s*\n(.*?)(?=^## |\Z)", body or "", re.S | re.M)
    if not m:
        return []
    return [ln[2:].strip() for ln in m.group(1).splitlines() if ln.startswith("- ") and ln[2:].strip()]


def branch_of(tid: str, who: str) -> str:
    return f"task/{tid}-{who}"


def has_ref(ref: str) -> bool:
    return core.git_ok("rev-parse", "--verify", "--quiet", ref)


def base_ref() -> str:
    br = core.branch_name()
    return f"origin/{br}" if has_ref(f"refs/remotes/origin/{br}") else br


def worktree_of(branch: str) -> Path | None:
    cur = None
    for ln in core.git("worktree", "list", "--porcelain").splitlines():
        if ln.startswith("worktree "):
            cur = ln[9:]
        elif ln.startswith("branch ") and ln[7:] == f"refs/heads/{branch}":
            return Path(cur) if cur else None
    return None


def branch_files(ref: str) -> list[str]:
    base = core.git("merge-base", base_ref(), ref)
    return [f for f in core.git("diff", "--name-only", base, ref).splitlines() if f]


def forbidden(files: list[str]) -> list[str]:
    return [f for f in files if core.under(f, core.MANAGED) or core.under(f, core.PROTECTED)]


# ---------- 자원 조건 ----------
def check_need(tok: str, dev: dict) -> bool | None:
    t = tok.strip().lower()
    gl = dev.get("gpus") or []
    vram = max((g.get("vram_mb") or 0 for g in gl), default=0) / 1024
    free = ((dev.get("disks") or {}).get("outputs") or (dev.get("disks") or {}).get("repo") or {}).get("free_gb")
    m = re.fullmatch(r"(gpu|ram|disk)\s*>=\s*(\d+(?:\.\d+)?)", t)
    if m:
        n = float(m.group(2))
        if m.group(1) == "gpu":
            return (vram >= n) if vram else (None if gl else False)
        if m.group(1) == "ram":
            return None if dev.get("ram_gb") is None else dev["ram_gb"] >= n
        return None if free is None else free >= n
    if t == "gpu":
        return bool(gl)
    if t in ("상시", "간헐"):
        return dev.get("availability") == t
    if t.startswith("dataset:"):
        name = tok.split(":", 1)[1].strip()
        return any(d.get("name") == name and d.get("present", True) for d in dev.get("datasets") or [])
    return None  # 사람이 읽는 조건


def load_of(cid: str, all_tasks: list[dict]) -> list[str]:
    return [t["id"] for t in all_tasks if t["meta"].get("assignee") == cid
            and core.phase(t) in ("시작 전", "진행", "막힘", "재작업 대기")]


def fit_notes(cid: str, needs: list[str], all_tasks: list[dict] | None = None) -> list[str]:
    """배정할 때 PM 에게 보여 줄 주의 — 막지는 않는다(판단은 PM)."""
    chars, devs = core.characters(), core.devices()
    dev = devs.get(chars.get(cid, {}).get("device", ""), {})
    out = []
    for n in needs:
        r = check_need(n, dev)
        if r is False:
            out.append(f"이 기기({dev.get('id', '?')})가 조건({n})을 채우지 못한다")
    all_tasks = all_tasks if all_tasks is not None else core.tasks()
    mates = [c for c, p in chars.items() if p.get("device") == dev.get("id") and c != cid]
    busy = [f"{m}:{','.join(load_of(m, all_tasks))}" for m in mates if load_of(m, all_tasks)]
    if busy:
        out.append(f"같은 기기({dev.get('id')})의 다른 캐릭터가 일하는 중이다({'; '.join(busy)}) — CPU·GPU·사용 한도를 나눠 쓴다")
    if dev.get("availability") == "간헐":
        out.append("간헐 기기다 — 한 번 켜져 있는 동안 끝낼 크기인지, 급한 일이 아닌지 확인" + (f" (주로 {dev['hours']})" if dev.get("hours") else ""))
    if core.team().get("pm") == cid:
        out.append("PM 자신에게 배정했다 — PM 은 계획·배정·검토를 맡고 무거운 일은 넘긴다")
    return out


def cmd_candidates(a) -> int:
    core.refresh()
    needs = core.split_list(a.needs)
    chars, devs, ts = core.characters(), core.devices(), core.tasks()
    rows = []
    for cid, c in chars.items():
        dev = devs.get(c.get("device", ""), {})
        st = core.status_of(cid)
        g = dev.get("gpus") or []
        gtxt = ", ".join((x["name"].replace("NVIDIA ", "").replace("GeForce ", "")
                          + (f" {round(x['vram_mb'] / 1024)}GB" if x.get("vram_mb") else "")) for x in g) or "-"
        free = ((dev.get("disks") or {}).get("outputs") or (dev.get("disks") or {}).get("repo") or {}).get("free_gb")
        marks = " ".join({True: "✓", False: "✗", None: "?"}[check_need(n, dev)] + n for n in needs)
        rows.append([f"{c.get('name', cid)}({cid})" + (" PM" if core.team().get("pm") == cid else ""), c.get("role", ""),
                     f"{c.get('device', '?')}·{dev.get('availability', '?')}", gtxt, f"{dev.get('ram_gb', '?')}GB",
                     f"{free if free is not None else '?'}GB", ",".join(d["name"] for d in dev.get("datasets") or []) or "-",
                     ",".join(load_of(cid, ts)) or "-", f"{st.get('state', '?')} · {core.ago(st.get('updated'))}", marks])
    head = ["캐릭터", "역할", "기기·가동", "GPU", "RAM", "남은 공간", "데이터셋", "맡은 일", "상태 · 갱신"] + (["조건"] if needs else [])
    print(core.table([r if needs else r[:-1] for r in rows], head))
    print("\n· ✓ 채움  ✗ 못 채움  ? 사람이 판단 · 같은 기기의 캐릭터는 자원과 사용 한도를 나눠 쓴다 · 간헐 기기에는 짧고 급하지 않은 일을")
    return core.OK


# ---------- PM ----------
def _next_id() -> str:
    n = max([int(t["id"][2:]) for t in core.tasks()] or [0]) + 1
    return f"T-{n:04d}"


def _valid_common(a, chars: dict) -> None:
    if getattr(a, "to", None) and a.to not in chars:
        die(f"캐릭터 '{a.to}' 가 없다 → python tools/team.py task candidates")
    if getattr(a, "mode", None) and a.mode not in core.MODES:
        die("--mode 는 안정적 또는 의욕적")
    if getattr(a, "due", None) and not core.parse_dt(a.due):
        die("--due 는 YYYY-MM-DD")
    for dep in core.split_list(getattr(a, "after", None)):
        core.task(dep)


def cmd_new(a) -> int:
    core.need_pm()
    core.pull()
    chars = core.characters()
    _valid_common(a, chars)
    tid = _next_id()
    if a.body_file:
        body = Path(a.body_file).read_text(encoding="utf-8")
        if not criteria(body):
            die("--body-file 에는 '## 완료 기준' 과 그 아래 '- ' 항목이 있어야 한다")
    else:
        if not a.goal or not a.done:
            die("--goal 과 --done(하나 이상)이 필요하다 — 완료 기준이 없는 작업은 검토할 수 없다", core.NEED_INPUT)
        body = BODY.format(goal=a.goal.strip(), done="\n".join(f"- {core.one_line(d)}" for d in a.done), tid=tid,
                           outputs=a.outputs or "(없음 — 올릴 것이 있으면 작업 지시를 고친다)", note=a.note or "-")
    meta = {"id": tid, "title": core.one_line(a.title), "assignee": a.to or "", "mode": a.mode or core.DEFAULT_MODE,
            "state": "배정" if a.to else "미배정", "round": "1", "due": a.due or "",
            "needs": ", ".join(core.split_list(a.needs)), "after": ", ".join(core.norm_tid(x) for x in core.split_list(a.after)),
            "created": core.now()}
    t = {"id": tid, "path": core.main_root() / "tasks" / f"{tid}.md", "meta": meta, "body": body}
    core.save_task(t)
    core.add_project_log("배정" if a.to else "작업 생성", f"{meta['title']}" + (f" → {a.to}" if a.to else "")
                         + f" · {meta['mode']}" + (f" · 기한 {a.due}" if a.due else ""), tid)
    core.publish(f"작업 {tid} {meta['title']}" + (f" → {a.to}" if a.to else ""))
    say("✓", f"{tid} {meta['title']} · {meta['mode']}" + (f" → {a.to}" if a.to else " (미배정)"))
    if not a.mode:
        say("·", "모드를 적지 않아 안정적으로 둔다")
    for n in (fit_notes(a.to, core.split_list(a.needs)) if a.to else []):
        say("⚠", n)
    return core.OK


def cmd_set(a) -> int:
    core.need_pm()
    core.pull()
    t = core.task(a.task)
    m = t["meta"]
    if m["state"] in ("완료", "취소"):
        die(f"{t['id']} 은 이미 {m['state']} 이다")
    _valid_common(a, core.characters())
    ch = []
    if a.to and a.to != m.get("assignee"):
        if m.get("assignee"):
            die(f"{t['id']} 은 이미 {m['assignee']} 에게 있다 — 담당을 바꾸는 것은 회수다: 사람이 정한 뒤 task reassign", core.NEED_INPUT)
        m["assignee"], m["state"] = a.to, "배정"
        ch.append(f"담당 {a.to}")
    for key, val in (("mode", a.mode), ("due", a.due), ("title", a.title)):
        if val and val != m.get(key):
            m[key] = core.one_line(val)
            ch.append(f"{key} {val}")
    if a.needs is not None:
        m["needs"] = ", ".join(core.split_list(a.needs))
        ch.append(f"needs {m['needs'] or '-'}")
    if a.after is not None:
        m["after"] = ", ".join(core.norm_tid(x) for x in core.split_list(a.after))
        ch.append(f"after {m['after'] or '-'}")
    if not ch:
        say("·", "바뀐 것이 없다")
        return core.OK
    core.save_task(t)
    core.add_project_log("배정" if a.to else "작업 변경", "; ".join(ch), t["id"])
    core.publish(f"작업 {t['id']} 변경: {'; '.join(ch)}")
    say("✓", f"{t['id']}: {'; '.join(ch)}")
    for n in (fit_notes(m["assignee"], core.split_list(m.get("needs"))) if a.to else []):
        say("⚠", n)
    return core.OK


def _memo(t: dict, line: str) -> None:
    body = t["body"].rstrip()
    if "## 메모" not in body:
        body += "\n\n## 메모"
    t["body"] = body + f"\n- {core.now()} {core.one_line(line)}\n"


def cmd_accept(a) -> int:
    core.need_pm()
    core.pull()
    t = core.task(a.task)
    m = t["meta"]
    who = m.get("assignee")
    if m["state"] in ("완료", "취소"):
        die(f"{t['id']} 은 이미 {m['state']} 이다")
    rep = core.report_of(who, t["id"]) if who else None
    if not rep or rep["meta"].get("round") != m.get("round", "1"):
        die(f"{t['id']} 의 이번 회차({m.get('round', '1')}) 보고서가 아직 없다 — 보고 없이 완료 처리하지 않는다")
    br = rep["meta"].get("branch", "-")
    merged = "작업 브랜치 없음"
    if br and br != "-":
        ref = f"origin/{br}" if core.has_remote() else br
        if not has_ref(ref):
            die(f"보고서의 브랜치 {br} 를 찾지 못했다 — 담당 캐릭터가 올렸는지 확인(task rework 로 돌려보낼 수 있다)")
        bad = forbidden(branch_files(ref))
        if bad:
            die(f"작업 브랜치가 관리·보호 경로를 고쳤다: {', '.join(bad[:6])} → task rework {t['id']} --note \"관리·보호 경로 변경을 되돌려라\"")
        if core.git("rev-list", "--count", f"HEAD..{ref}") == "0":
            merged = f"{br} 은 이미 main 에 들어 있다"
        else:
            with core.lock():
                core.ensure_main()
                r = core.git_run(["merge", "--no-ff", "--no-edit", "-m", f"합치기: {t['id']} {m.get('title', '')} ({who})", ref],
                                 check=False, env_extra=core._ident_env(core.me()))
                if r.returncode != 0:
                    core.git_run(["merge", "--abort"], check=False)
                    die(f"합치다 충돌이 났다(되돌렸다) → task rework {t['id']} --note \"main 을 작업 브랜치에 병합해 충돌을 해결하라\"")
            merged = f"{br} 을 main 에 합쳤다"
    m["state"], m["done"] = "완료", core.now()
    if a.note:
        _memo(t, f"완료 메모: {a.note}")
    core.save_task(t)
    core.add_project_log("완료", f"{m.get('title', '')} ({who}) · {merged}" + (f" · {a.note}" if a.note else ""), t["id"])
    ok = core.publish(f"작업 {t['id']} 완료 ({who})")
    say("✓", f"{t['id']} 완료 — {merged}" + ("" if ok or not core.has_remote() else " (아직 올리지 못했다 → sync)"))
    waiting = [x["id"] for x in core.tasks() if t["id"] in core.split_list(x["meta"].get("after")) and x["meta"]["state"] in core.OPEN_STATES]
    if waiting:
        say("→", f"이 작업을 기다리던 작업이 시작할 수 있다: {', '.join(waiting)}")
    return core.OK


def cmd_rework(a) -> int:
    core.need_pm()
    core.pull()
    t = core.task(a.task)
    m = t["meta"]
    if m["state"] in ("완료", "취소", "미배정"):
        die(f"{t['id']} 은 {m['state']} 상태라 다시 요청할 수 없다")
    if not a.note:
        die("--note 로 무엇을 다시 해야 하는지 적는다", core.NEED_INPUT)
    m["round"] = str(int(m.get("round", "1")) + 1)
    m["state"] = "재작업"
    _memo(t, f"재작업 {m['round']}회차: {a.note}")
    core.save_task(t)
    core.add_project_log("재작업", f"{m['round']}회차 · {a.note}", t["id"])
    core.publish(f"작업 {t['id']} 재작업 {m['round']}회차")
    say("✓", f"{t['id']} 재작업 요청({m['round']}회차) → {m.get('assignee')}")
    return core.OK


def cmd_reassign(a) -> int:
    core.need_pm()
    core.pull()
    t = core.task(a.task)
    m = t["meta"]
    if m["state"] in ("완료", "취소"):
        die(f"{t['id']} 은 이미 {m['state']} 이다")
    if not a.note:
        die("회수·담당 변경은 사람이 정한다 — --note 에 사람의 결정을 그대로 적는다(예: \"사람 결정: 지호에게 넘긴다\")", core.NEED_INPUT)
    _valid_common(a, core.characters())
    old = m.get("assignee") or "-"
    if a.to == old:
        die("같은 캐릭터다")
    m["assignee"], m["state"] = a.to, "배정"
    _memo(t, f"담당 변경 {old} → {a.to} ({a.note}). 이전 브랜치: {branch_of(t['id'], old)} — 이어받으려면 task start {t['id']} --from {branch_of(t['id'], old)}")
    core.save_task(t)
    core.add_project_log("회수", f"{old} → {a.to} · {a.note}", t["id"])
    core.publish(f"작업 {t['id']} 담당 변경 {old} → {a.to}")
    say("✓", f"{t['id']} 담당 변경: {old} → {a.to}")
    for n in fit_notes(a.to, core.split_list(m.get("needs"))):
        say("⚠", n)
    return core.OK


def cmd_cancel(a) -> int:
    core.need_pm()
    core.pull()
    t = core.task(a.task)
    if t["meta"]["state"] in ("완료", "취소"):
        die(f"{t['id']} 은 이미 {t['meta']['state']} 이다")
    t["meta"]["state"] = "취소"
    _memo(t, f"취소: {a.note or '-'}")
    core.save_task(t)
    core.add_project_log("취소", a.note or "-", t["id"])
    core.publish(f"작업 {t['id']} 취소")
    say("✓", f"{t['id']} 취소")
    return core.OK


# ---------- 보기 ----------
def cmd_list(a) -> int:
    core.refresh()
    ts = core.tasks()
    who = core.me(required=False)
    rows, js = [], []
    for t in ts:
        m, ph = t["meta"], core.phase(t)
        if a.mine and m.get("assignee") != who:
            continue
        if not a.all and ph in ("완료", "취소"):
            continue
        flag = " ⚠기한 지남" if core.overdue(t) else ""
        rows.append([t["id"], m.get("title", ""), m.get("assignee") or "-", m.get("mode", ""), m.get("due") or "-",
                     ph + (f" {m.get('round')}회차" if m.get("round", "1") != "1" and ph not in ("완료", "취소") else "") + flag,
                     m.get("after") or "-"])
        js.append({**m, "phase": ph, "overdue": core.overdue(t)})
    if a.json:
        print(json.dumps(js, ensure_ascii=False, indent=1))
        return core.OK
    if not rows:
        say("·", "작업이 없다" + ("" if a.all else " (끝난 것까지 보려면 --all)"))
        return core.OK
    print(core.table(rows, ["작업", "제목", "담당", "모드", "기한", "단계", "선행"]))
    return core.OK


def cmd_show(a) -> int:
    core.refresh()
    t = core.task(a.task)
    m = t["meta"]
    print(f"■ {t['id']} {m.get('title', '')}")
    print(f"  담당 {m.get('assignee') or '-'} · 모드 {m.get('mode')} · 단계 {core.phase(t)} · 회차 {m.get('round', '1')}"
          f" · 기한 {m.get('due') or '-'} · 조건 {m.get('needs') or '-'} · 선행 {m.get('after') or '-'}")
    print()
    print(t["body"].rstrip())
    rep = core.report_of(m.get("assignee", ""), t["id"]) if m.get("assignee") else None
    if rep:
        print(f"\n----- 보고서 ({rep['meta'].get('round')}회차 · {rep['meta'].get('at')}) : {core.rel(rep['path'])} -----")
        print(rep["body"].rstrip())
    return core.OK


# ---------- 캐릭터 ----------
def _mine(tid: str) -> dict:
    t = core.task(tid)
    who = core.me()
    if t["meta"].get("assignee") != who:
        die(f"{t['id']} 의 담당은 {t['meta'].get('assignee') or '없음'} 이다 (나: {who})")
    if t["meta"]["state"] not in ("배정", "재작업"):
        die(f"{t['id']} 은 {t['meta']['state']} 상태다")
    return t


def print_mode(mode: str) -> None:
    print(f"\n[{mode} 모드]")
    for r in core.MODE_RULES.get(mode, []):
        print(f"  - {r}")
    print("  - 어느 모드든 사람에게 묻는다: " + " · ".join(core.ASK_HUMAN))


def cmd_start(a) -> int:
    core.pull()
    t = _mine(a.task)
    m, who, tid = t["meta"], core.me(), t["id"]
    for dep in core.split_list(m.get("after")):
        if core.task(dep)["meta"]["state"] != "완료":
            die(f"선행 작업 {dep} 이 아직 main 에 합쳐지지 않았다 — 다른 작업을 먼저 한다(python tools/team.py brief)")
    br = branch_of(tid, who)
    with core.lock():
        if not has_ref(f"refs/heads/{br}"):
            if has_ref(f"refs/remotes/origin/{br}"):
                core.git("branch", "--track", br, f"origin/{br}")
            else:
                src = base_ref()
                if a.from_branch:
                    src = f"origin/{a.from_branch}" if has_ref(f"refs/remotes/origin/{a.from_branch}") else a.from_branch
                    if not has_ref(src):
                        die(f"이어받을 브랜치 {a.from_branch} 를 찾지 못했다")
                core.git("branch", "--no-track", br, src)
        if core.has_remote():
            p = core.git_run(["push", "--quiet", "-u", "origin", br], check=False)
            if p.returncode != 0:
                say("⚠", "작업 브랜치를 아직 올리지 못했다(오프라인?) — 보고할 때 다시 올린다")
        wt = worktree_of(br)
        if a.worktree is not None and not wt:
            wt = Path(a.worktree) if a.worktree else core.main_root().parent / f"{core.main_root().name}-wt" / tid
            wt.parent.mkdir(parents=True, exist_ok=True)
            core.git("worktree", "add", str(wt), br)
    core.set_status(who, state="진행", task=tid, note=m.get("title", ""), next="", blocked="")
    core.add_log(who, "한일", f"시작: {m.get('title', '')} · {m.get('mode')} · {m.get('round', '1')}회차 · 브랜치 {br}", tid)
    core.publish(f"{tid} 시작")
    say("✓", f"{tid} 시작 — {m.get('title', '')} ({m.get('round', '1')}회차)")
    print(f"  작업 브랜치: {br}")
    print(f"  작업 폴더: {wt}" if wt else "  작업 폴더: 아직 없다 — Orca 에서 이 브랜치의 워크트리를 만들거나 task start --worktree")
    print("  작업물은 이 브랜치에서만 고친다. main 워크트리에서는 작업물을 고치지 않는다")
    print_mode(m.get("mode", core.DEFAULT_MODE))
    dev = core.devices().get(core.cfg("orca.device"), {})
    if dev.get("availability") == "간헐":
        print("\n[간헐 기기] 작업 단위가 끝날 때마다 커밋하고 log·status 를 남긴다 — 언제 꺼져도 다음 세션이 이어갈 수 있게")
    say("→", f"python tools/team.py task show {tid}  (목표·완료 기준)")
    return core.OK


def _outputs_for(who: str, tid: str) -> tuple[int, int, list[str]]:
    o = core.read_json(core.char_dir(who) / "outputs.json", {}) or {}
    files = {k: v for k, v in (o.get("files") or {}).items() if v.get("task") == tid}
    return len(files), sum(v.get("size", 0) for v in files.values()), sorted(files)


def cmd_report(a) -> int:
    core.pull()
    t = _mine(a.task)
    m, who, tid = t["meta"], core.me(), t["id"]
    mode = m.get("mode", core.DEFAULT_MODE)
    crit = criteria(t["body"])
    checks = [core.one_line(c) for c in (a.check or [])]
    if crit and len(checks) != len(crit):
        print("완료 기준:")
        for i, c in enumerate(crit, 1):
            print(f"  {i}. {c}")
        die(f"완료 기준 {len(crit)}개를 하나씩 점검해서 --check 로 적는다(지금 {len(checks)}개). 예: --check \"✓ {crit[0][:30]} — 어떻게 확인했나\"", core.NEED_INPUT)
    if any(not c.startswith(("✓", "✗", "⚠")) for c in checks):
        die("--check 는 ✓(충족) · ✗(미충족) · ⚠(부분) 중 하나로 시작한다", core.NEED_INPUT)
    if mode == "안정적" and not (a.verified and a.review):
        die("안정적 모드의 보고에는 --verified(어떻게 검증했나)와 --review(반대 벤더의 교차 검토 결과)가 필요하다. "
            "검토를 받지 못했으면 받고 나서 보고한다", core.NEED_INPUT)
    br = branch_of(tid, who)
    info, files = "-", []
    if a.no_branch:
        br = "-"
    else:
        if not has_ref(f"refs/heads/{br}"):
            die(f"작업 브랜치 {br} 가 없다 — task start 를 먼저. 작업물이 저장소 밖 결과물뿐이면 --no-branch", core.NEED_INPUT)
        wt = worktree_of(br)
        if wt and core.git_run(["status", "--porcelain"], cwd=wt).stdout.strip():
            die(f"작업 폴더({wt})에 커밋하지 않은 변경이 있다 — 커밋하고 다시")
        files = branch_files(br)
        bad = forbidden(files)
        if bad:
            die(f"작업 브랜치가 관리·보호 경로를 고쳤다: {', '.join(bad[:6])} — 되돌린다(관리 파일은 도구로만, 보호 경로는 사람 승인)")
        n = core.git("rev-list", "--count", f"{base_ref()}..{br}")
        if n == "0":
            die(f"작업 브랜치 {br} 에 새 커밋이 없다 — 작업물이 저장소 밖 결과물뿐이면 --no-branch", core.NEED_INPUT)
        if core.has_remote():
            p = core.git_run(["push", "--quiet", "-u", "origin", br], check=False)
            if p.returncode != 0:
                die(f"작업 브랜치를 올리지 못했다 — PM 이 볼 수 없다. 연결을 확인하고 다시\n{core.one_line(p.stderr)[-200:]}")
        info = f"브랜치 `{br}` · 커밋 {n}개 · 바뀐 파일 {len(files)}개"
    on, osz, ofiles = _outputs_for(who, tid)
    decisions = core.my_logs(who, tid, "결정")
    bad_n = sum(1 for c in checks if c.startswith("✗"))
    part_n = sum(1 for c in checks if c.startswith("⚠"))
    L = ["## 한눈에",
         f"- 무엇: {tid} {m.get('title', '')} ({mode} · {m.get('round', '1')}회차)",
         f"- 결과: {core.one_line(a.result)}",
         f"- 다음: PM 검토 — 완료 기준 {len(checks)}개 중 ✓ {len(checks) - bad_n - part_n} · ⚠ {part_n} · ✗ {bad_n}",
         "", "## 완료 기준 점검"] + ([f"- {c}" for c in checks] or ["- (작업 지시에 완료 기준이 없다)"])
    L += ["", "## 검증", f"- {core.one_line(a.verified) if a.verified else '미확인 — 빠른 확인만 했다' if mode == '의욕적' else '-'}"]
    L += ["", "## 교차 검토", f"- {core.one_line(a.review) if a.review else '받지 않음'}"]
    L += ["", "## 작업물", f"- {info}"] + [f"  - {f}" for f in files[:40]] + (["  - …"] if len(files) > 40 else [])
    L += ["", "## 결과물 (공용 폴더)", f"- 파일 {on}개 · {core.human(osz)} (내 폴더 {who}/ 기준)" if on else "- 없음"]
    L += [f"  - {f}" for f in ofiles[:20]] + (["  - …"] if len(ofiles) > 20 else [])
    L += ["", "## 스스로 내린 결정"] + ([f"- {d['at']} {d['text']}" for d in decisions] or ["- 없음"])
    L += ["", "## 가정 · 남은 문제"] + ([f"- {core.one_line(x)}" for x in (a.assume or [])] or ["- 없음"])
    L += ["", "## 제안"] + ([f"- {core.one_line(x)}" for x in (a.propose or [])] or ["- 없음"])
    meta = {"task": tid, "round": m.get("round", "1"), "character": who, "mode": mode, "branch": br, "at": core.now(),
            "result": core.one_line(a.result)}
    core.write_text(core.char_dir(who) / "reports" / f"{tid}.md", core.fm_dump(meta, "\n".join(L)))
    core.set_status(who, state="보고함", task="", note=f"{tid} 보고 — PM 검토 대기", next="", blocked="")
    core.add_log(who, "결과", f"보고: {core.one_line(a.result)} · {info}", tid)
    ok = core.publish(f"{tid} 보고 ({m.get('round', '1')}회차)")
    say("✓", f"{tid} 보고서를 올렸다 — PM 검토를 기다린다" + ("" if ok or not core.has_remote() else " (아직 올리지 못했다 → sync)"))
    if bad_n:
        say("⚠", f"미충족 기준 {bad_n}개가 있다 — PM 이 재작업을 요청할 수 있다")
    say("→", "기다리는 동안 다른 작업을 한다: python tools/team.py brief · 작업 폴더는 PM 이 합친 뒤에 지운다")
    return core.OK
