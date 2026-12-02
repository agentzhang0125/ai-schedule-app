#!/usr/bin/env python3
"""team_board — 세션 시작 안내(brief)·상태판(board)·점검(check) (표준 라이브러리, 읽기 위주).

  brief              세션을 시작할 때: 내가 누구이고, 무엇을 해야 하나 (먼저 origin 을 받아 온다)
  board              팀 상태판: 캐릭터·작업·주의·열린 질문·기기
  board --write      docs/BOARD.md 다시 쓰고 올린다 (PM)
  board --line       한 줄 요약 (상태줄용)
  board --json       기계가 읽는 요약
  check              이 복제본 점검: 이름표·main 워크트리·남의 파일을 고쳤는지·공용 폴더·못 올린 커밋
  wait [--minutes 25] [--every 분] [--skip T-0003,…]
                     할 일이 없을 때: 모델을 부르지 않고 origin 을 주기적으로 받아 보다가, 내가 할 일이 생기면 돌아온다.
                     확인 간격은 정해 둔 값(기본 60분 — python tools/team.py interval)이고 --every 는 이번 실행에만 바꾼다.
                     --minutes 는 이번 호출이 기다리는 최대 시간이다(확인 시각은 호출이 바뀌어도 이어진다).
                     마지막 줄이 결과다 — WAIT: work(할 일이 생겼다) · WAIT: timeout(없었다, 다시 기다리면 된다) · WAIT: stopped
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time

import team_core as core
import team_reg
import team_task as tk
from team_core import say


def stale_days() -> float:
    try:
        return float(core.team().get("stale_days", 3))
    except (TypeError, ValueError):
        return 3.0


def attention(ts: list[dict], chars: dict, devs: dict) -> list[str]:
    out = []
    for t in ts:
        m = t["meta"]
        if core.overdue(t):
            out.append(f"{t['id']} 기한 지남({m.get('due')}, 담당 {m.get('assignee')}, {core.phase(t)}) → 회수할지 사람에게 묻는다(자동 회수 없음)")
    for cid in chars:
        s = core.status_of(cid)
        d = core.days_since(s.get("updated"))
        if s.get("state") in ("진행", "막힘") and d is not None and d > stale_days():
            out.append(f"{cid} 소식 없음 {int(d)}일({s.get('task') or '-'} {s.get('state')}) — 간헐 기기일 수 있다. 급하면 회수할지 사람에게 묻는다")
        if s.get("state") == "막힘":
            out.append(f"{cid} 막힘: {s.get('blocked') or s.get('note') or '-'} ({s.get('task') or '-'})")
        tid = s.get("task")
        if tid and s.get("state") == "진행":
            tt = next((x for x in ts if x["id"] == tid), None)
            if tt and tt["meta"].get("assignee") != cid:
                out.append(f"{cid} 는 {tid} 을 진행 중이라고 하지만 담당은 {tt['meta'].get('assignee')} 다 — 담당이 바뀌었다")
    for did, dev in devs.items():
        mates = [c for c, p in chars.items() if p.get("device") == did]
        gpu_jobs = []
        for t in ts:
            if t["meta"].get("assignee") in mates and core.phase(t) == "진행" and any(
                    n.strip().lower().startswith("gpu") for n in core.split_list(t["meta"].get("needs"))):
                gpu_jobs.append(f"{t['id']}({t['meta'].get('assignee')})")
        if len(gpu_jobs) > 1:
            out.append(f"기기 {did} 에서 GPU 작업이 동시에 돈다: {', '.join(gpu_jobs)} — 한 기기의 GPU 는 나눠 쓴다")
    for t in ts:
        m = t["meta"]
        if m.get("assignee") and m["state"] in ("배정", "재작업"):
            dev = devs.get(chars.get(m["assignee"], {}).get("device", ""), {})
            miss = [n for n in core.split_list(m.get("needs")) if tk.check_need(n, dev) is False]
            if miss:
                out.append(f"{t['id']} 의 조건({', '.join(miss)})을 담당 {m['assignee']} 의 기기가 채우지 못한다")
    return out


def summarize() -> dict:
    ts, chars, devs = core.tasks(), core.characters(), core.devices()
    qs = [q for q in core.questions() if not q["answers"]]
    by = {}
    for t in ts:
        by.setdefault(core.phase(t), []).append(t)
    return {"tasks": ts, "chars": chars, "devs": devs, "open_q": qs, "by": by, "attn": attention(ts, chars, devs)}


def brief_lines(x: dict) -> list[str]:
    tm = core.team()
    by = x["by"]
    n_open = sum(len(v) for k, v in by.items() if k not in ("완료", "취소"))
    nxt = ("검토 대기 보고서부터: /pm" if by.get("검토 대기") else
           "열린 질문을 사람에게 전한다: /pm" if x["open_q"] else
           "주의 항목 확인: /pm" if x["attn"] else
           "미배정 작업 배정: /pm" if by.get("미배정") else
           "진행 중인 작업을 기다린다" if n_open else "할 일이 없다 — 새 작업은 PM 세션에서 /pm")
    return [f"- 무엇: {tm.get('title') or tm.get('project') or '프로젝트'} — 캐릭터 {len(x['chars'])}명 · 기기 {len(x['devs'])}대 · 작업 {len(x['tasks'])}개",
            f"- 지금: 진행 {len(by.get('진행', []))} · 시작 전 {len(by.get('시작 전', [])) + len(by.get('재작업 대기', []))} · 검토 대기 {len(by.get('검토 대기', []))}"
            f" · 미배정 {len(by.get('미배정', []))} · 완료 {len(by.get('완료', []))} · 열린 질문 {len(x['open_q'])} · 주의 {len(x['attn'])}",
            f"- 다음: {nxt}"]


def waiting_review(cid: str, ts: list[dict]) -> list[str]:
    return [t["id"] for t in ts if t["meta"].get("assignee") == cid and core.phase(t) == "검토 대기"]


def char_rows(x: dict) -> list[list[str]]:
    rows = []
    for cid, c in x["chars"].items():
        s = core.status_of(cid)
        dev = x["devs"].get(c.get("device", ""), {})
        state, note = s.get("state", "?"), core.one_line(s.get("next") or s.get("note") or "")
        if state == "보고함":  # 상태 파일은 본인만 고친다 — PM 이 검토를 끝낸 뒤에는 화면에서만 바로잡아 보여 준다
            w = waiting_review(cid, x["tasks"])
            state, note = ("보고함", "검토 대기: " + ",".join(w)) if w else ("대기", "")
        rows.append([f"{c.get('name', cid)} ({cid})" + (" · PM" if core.team().get("pm") == cid else ""), c.get("role", ""),
                     f"{c.get('device', '?')} · {dev.get('availability', '?')}", state, s.get("task") or "-",
                     note[:40], core.ago(s.get("updated"))])
    return rows


def task_rows(x: dict, done: bool = False) -> list[list[str]]:
    rows = []
    for t in x["tasks"]:
        m, ph = t["meta"], core.phase(t)
        if (ph in ("완료", "취소")) != done:
            continue
        rows.append([t["id"], m.get("title", ""), m.get("assignee") or "-", m.get("mode", ""), m.get("due") or "-",
                     ph + (f" {m.get('round')}회차" if m.get("round", "1") != "1" and not done else "") + (" ⚠" if core.overdue(t) else "")])
    return rows


CH = ["캐릭터", "역할", "기기 · 가동", "상태", "작업", "다음 · 메모", "갱신"]
TH = ["작업", "제목", "담당", "모드", "기한", "단계"]


def cmd_board(a) -> int:
    if not a.line:  # 상태줄은 자주 불리므로 받지 않는다
        core.refresh()
    x = summarize()
    if a.json:
        print(json.dumps({"brief": brief_lines(x), "attention": x["attn"],
                          "tasks": [{**t["meta"], "phase": core.phase(t), "overdue": core.overdue(t)} for t in x["tasks"]],
                          "characters": {c: core.status_of(c) for c in x["chars"]},
                          "open_questions": [{k: q[k] for k in ("id", "asker", "task", "text", "at")} for q in x["open_q"]]},
                         ensure_ascii=False, indent=1))
        return core.OK
    if a.line:
        who = core.me(required=False)
        by = x["by"]
        if who and not core.is_pm(who):
            s = core.status_of(who)
            mine = [t for t in x["tasks"] if t["meta"].get("assignee") == who and core.phase(t) in ("시작 전", "재작업 대기")]
            print(f"{who}: {s.get('state', '?')} {s.get('task') or ''} · 대기 {len(mine)}".strip())
        else:
            print(f"팀: 진행 {len(by.get('진행', []))} · 검토 대기 {len(by.get('검토 대기', []))} · 질문 {len(x['open_q'])} · 주의 {len(x['attn'])}")
        return core.OK
    if a.write:
        core.need_pm()
        core.pull()
        x = summarize()
        L = ["# 상태판", "", f"> {core.now()} 에 PM 이 도구로 다시 썼다(python tools/team.py board --write). 손으로 고치지 않는다.", "",
             "## 한눈에"] + brief_lines(x) + ["", "## 주의"] + ([f"- {s}" for s in x["attn"]] or ["- 없음"])
        L += ["", "## 열린 질문 (답은 사람이 한다)"] + ([f"- {q['id']} · {q['asker']} · {q.get('task') or '-'} · {q['text']}" for q in x["open_q"]] or ["- 없음"])
        L += ["", "## 캐릭터", core.md_table(char_rows(x), CH), "", "## 진행 중인 작업", core.md_table(task_rows(x), TH),
              "", "## 끝난 작업", core.md_table(task_rows(x, done=True), TH), "", "## 기기"]
        for did, d in x["devs"].items():
            L.append(f"- **{did}** · {d.get('availability', '?')}" + (f" · {d['hours']}" if d.get("hours") else "")
                     + f" · {team_reg.spec_line(d)} · 데이터셋: {', '.join(ds['name'] for ds in d.get('datasets') or []) or '-'}")
        core.write_text(core.main_root() / "docs" / "BOARD.md", "\n".join(L) + "\n")
        core.publish("상태판 갱신")
        say("✓", "docs/BOARD.md 를 다시 쓰고 올렸다")
        return core.OK
    print("\n".join(brief_lines(x)))
    if x["attn"]:
        print("\n[주의]")
        for s in x["attn"]:
            print(f"  ⚠ {s}")
    if x["open_q"]:
        print("\n[열린 질문 — 답은 사람이 한다]")
        for q in x["open_q"]:
            print(f"  ? {q['id']} · {q['asker']} · {q.get('task') or '-'} · {q['text']} ({core.ago(q['at'])})")
    print("\n[캐릭터]")
    print(core.table(char_rows(x), CH))
    rows = task_rows(x)
    print("\n[작업]")
    print(core.table(rows, TH) if rows else "  (열린 작업 없음)")
    return core.OK


def profile_items(body: str, head: str) -> list[str]:
    m = re.search(rf"^## {re.escape(head)}[^\n]*\n(.*?)(?=^## |\Z)", body or "", re.S | re.M)
    if not m:
        return []
    return [ln[2:].strip() for ln in m.group(1).splitlines() if ln.startswith("- ") and ln[2:].strip() and ln[2:].strip() != "(적지 않음)"]


def cmd_brief(a) -> int:
    who = core.me(required=False)
    if not who:
        say("✗", "이 복제본에는 캐릭터 이름표가 없다 → /join 으로 등록한다")
        return core.NEED_INPUT
    synced = core.pull()
    chars, devs = core.characters(), core.devices()
    c = chars.get(who)
    if not c:
        say("✗", f"이름표는 '{who}' 인데 team/characters/{who}/profile.md 가 없다 → /join 을 다시(같은 ID)")
        return core.NEED_INPUT
    dev = devs.get(c.get("device", ""), {})
    pm = core.is_pm(who)
    print(f"■ 나: {c.get('name', who)} ({who}) · {c.get('role', '')}" + (" · PM" if pm else "")
          + f" · 기기 {c.get('device', '?')}({dev.get('availability', '?')}" + (f", {dev['hours']}" if dev.get("hours") else "") + ")")
    print(f"  origin: {'받고 올렸다' if synced else ('연결 없음 — 로컬 기록으로 본다' if core.has_remote() else '원격 없음')}"
          f" · PM: {core.team().get('pm') or '아직 없음'}")
    ev, ev_src = core.check_minutes(who)
    print(f"  확인 간격(기다릴 때): {core.fmt_minutes(ev)} ({ev_src})")
    for head in ("성격", "할 수 있는 일", "못 하는 일"):
        items = profile_items(c.get("_body", ""), head)
        if items:
            print(f"  {head}: {' · '.join(items)}")
    ts = core.tasks()
    s = core.status_of(who)
    if s.get("state") == "보고함" and not waiting_review(who, ts):
        s = core.set_status(who, state="대기", note="", next="", blocked="")  # 검토가 끝났다
        core.publish("상태 대기")
    mine = [t for t in ts if t["meta"].get("assignee") == who and core.phase(t) not in ("완료", "취소")]
    done_new = [t for t in ts if t["meta"].get("assignee") == who and t["meta"].get("state") == "완료"
                and (core.days_since(t["meta"].get("done")) or 99) <= 7]
    nxt = None
    if mine:
        print("\n[내 작업]")
        rows = []
        for t in mine:
            m, ph = t["meta"], core.phase(t)
            wait = [d for d in core.split_list(m.get("after")) if core.task(d)["meta"]["state"] != "완료"]
            rows.append([t["id"], m.get("title", ""), m.get("mode", ""), m.get("due") or "-",
                         ph + (f" {m.get('round')}회차" if m.get("round", "1") != "1" else "") + (" ⚠기한 지남" if core.overdue(t) else ""),
                         ("선행 대기: " + ",".join(wait)) if wait else "-"])
        print(core.table(rows, ["작업", "제목", "모드", "기한", "단계", "선행"]))
        cur = next((t for t in mine if t["id"] == s.get("task") and core.phase(t) in ("진행", "막힘")), None)
        ready = [t for t in mine if core.phase(t) in ("재작업 대기", "시작 전")
                 and all(core.task(d)["meta"]["state"] == "완료" for d in core.split_list(t["meta"].get("after")))]
        ready.sort(key=lambda t: (core.phase(t) != "재작업 대기", t["meta"].get("due") or "9999", t["id"]))
        if cur:
            nxt = f"이어서 {cur['id']} — " + (s.get("next") or "python tools/team.py task show " + cur["id"])
            br = tk.branch_of(cur["id"], who)
            wt = tk.worktree_of(br)
            print(f"\n[하던 일] {cur['id']} · 브랜치 {br} · 작업 폴더 {wt or '없음'}")
            if s.get("blocked"):
                print(f"  막힌 것: {s['blocked']}")
            for r in core.my_logs(who, cur["id"])[-5:]:
                print(f"  {r['at']} · {r['kind']} · {r['text']}")
        elif ready:
            nxt = f"python tools/team.py task start {ready[0]['id']}" + (" (재작업 — 메모를 먼저 읽는다: task show)" if core.phase(ready[0]) == "재작업 대기" else "")
    if done_new:
        print("\n[최근 합쳐진 내 작업 — 작업 폴더(워크트리)를 지워도 된다]")
        for t in done_new:
            br = tk.branch_of(t["id"], who)
            wt = tk.worktree_of(br)
            print(f"  ✓ {t['id']} {t['meta'].get('title', '')} · {t['meta'].get('done')}" + (f" · 작업 폴더 {wt}" if wt else ""))
    my_q = [q for q in core.questions() if q["asker"] == who]
    open_q = [q for q in my_q if not q["answers"]]
    fresh = [q for q in my_q if q["answers"] and (core.days_since(q["answers"][-1].get("at")) or 99) <= 7]
    if open_q or fresh:
        print("\n[내 질문]")
        for q in open_q:
            print(f"  ? {q['id']} · 답 기다리는 중({core.ago(q['at'])}) · {q['text']}")
        for q in fresh:
            print(f"  ✓ {q['id']} · {q['text']} → 사람: {q['answers'][-1]['text']} ({core.ago(q['answers'][-1]['at'])})")
    if pm:
        x = summarize()
        print("\n[팀 한눈에]")
        print("\n".join(brief_lines(x)))
        if x["by"].get("검토 대기"):
            print("\n[검토 대기 — 보고서를 완료 기준과 대조한다]")
            for t in x["by"]["검토 대기"]:
                print(f"  {t['id']} {t['meta'].get('title', '')} ({t['meta'].get('assignee')}, {t['meta'].get('mode')}) → python tools/team.py task show {t['id']}")
        if x["open_q"]:
            print("\n[열린 질문 — 사람에게 그대로 전하고, 답을 answer 로 기록한다]")
            for q in x["open_q"]:
                print(f"  ? {q['id']} · {q['asker']} · {q.get('task') or '-'} · {q['text']} ({core.ago(q['at'])})")
        if x["attn"]:
            print("\n[주의]")
            for n in x["attn"]:
                print(f"  ⚠ {n}")
        if x["by"].get("미배정"):
            print("\n[미배정] " + ", ".join(f"{t['id']} {t['meta'].get('title', '')}" for t in x["by"]["미배정"]) + " → task candidates")
        nxt = nxt or brief_lines(x)[2][6:]
    if not nxt:
        nxt = "할 일이 없다 — status --state 대기 로 남기고 끝낸다" if not open_q else "질문의 답을 기다린다 — 다른 할 일이 없으면 끝낸다"
    print(f"\n→ 다음: {nxt}")
    return core.OK


def cmd_check(a) -> int:
    bad = 0
    who = core.me(required=False)
    if not who:
        say("✗", "캐릭터 이름표 없음 → /join")
        return core.NEED_INPUT
    chars = core.characters()
    say("✓" if who in chars else "✗", f"캐릭터 {who}" + ("" if who in chars else " — 프로필이 없다(/join 다시)"))
    bad += who not in chars
    cur = core.git_run(["symbolic-ref", "--short", "HEAD"], check=False).stdout.strip()
    ok = cur == core.branch_name()
    say("✓" if ok else "✗", f"main 워크트리 {core.main_root()} 의 브랜치: {cur or '분리된 HEAD'}" + ("" if ok else f" — {core.branch_name()} 로 돌린다"))
    bad += not ok
    own = core.owned_prefixes(who)
    ch = core.changed_files()
    foreign = [f for f in ch if core.under(f, core.MANAGED) and not core.is_owned(f, own)]
    prot = [f for f in ch if core.under(f, core.PROTECTED)]
    work = [f for f in ch if not core.under(f, core.MANAGED) and not core.under(f, core.PROTECTED)]
    if foreign:
        say("✗", "내 것이 아닌 관리 파일을 고쳤다(되돌린다: git checkout -- 경로): " + ", ".join(foreign[:6]))
        bad += 1
    if prot:
        say("⚠", "보호 경로가 고쳐져 있다(사람 승인 사항): " + ", ".join(prot[:6]))
    if work:
        say("⚠", "main 워크트리에 작업물 변경이 있다 — 작업물은 작업 브랜치의 워크트리에서: " + ", ".join(work[:6]))
    if not (foreign or prot or work):
        say("✓", "main 워크트리에 남의 파일·작업물 변경 없음")
    did = core.cfg("orca.device")
    dev = core.devices().get(did)
    say("✓" if dev else "✗", f"기기 {did or '(없음)'}" + (f" · {dev.get('availability')} · 담당 {dev.get('keeper')}" if dev else " — 등록 파일이 없다(/join 다시)"))
    bad += not dev
    root = core.outputs_root(required=False)
    if not root:
        say("✗", "공용 결과물 폴더 미설정 → git config --local orca.outputs (경로)")
        bad += 1
    else:
        mine = root / who
        try:
            mine.mkdir(parents=True, exist_ok=True)
            probe = mine / ".~probe.tmp"
            probe.write_text("x", encoding="utf-8")
            probe.unlink()
            free = shutil.disk_usage(mine).free // (1 << 30)
            say("✓", f"공용 폴더의 내 폴더 {mine} · 남은 공간 {free}GB")
        except OSError as e:
            say("✗", f"공용 폴더에 쓸 수 없다({mine}): {e}")
            bad += 1
    if core.has_remote():
        br = core.branch_name()
        if core.git_ok("rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{br}"):
            n = core.git("rev-list", "--count", f"origin/{br}..HEAD")
            say("✓" if n == "0" else "⚠", f"못 올린 커밋 {n}개" + ("" if n == "0" else " → python tools/team.py sync"))
    else:
        say("⚠", "원격(origin)이 없다 — GitHub 저장소를 연결해야 다른 기기와 공유된다")
    tools = {t: bool(shutil.which(t)) for t in ("orca", "claude", "codex")}
    say("✓" if all(tools.values()) else "⚠", "도구: " + " · ".join(f"{k} {'있음' if v else '없음'}" for k, v in tools.items()))
    keys = [k for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY") if os.environ.get(k)]
    if keys:
        say("⚠", f"셸에 {', '.join(keys)} 가 있다 — 구독이 아니라 API 로 과금될 수 있다. 비용이 드는 일은 사람에게 묻는다")
    if not core.team().get("pm"):
        say("⚠", "PM 이 아직 없다")
    return core.ERROR if bad else core.OK


# ---------- wait: 할 일이 생길 때까지 기다린다 (모델 호출 없음) ----------
def _snapshot(who: str, skip: set) -> dict:
    ts = core.tasks()
    state = {t["id"]: t["meta"].get("state") for t in ts}
    ready = {}
    for t in ts:
        m = t["meta"]
        ph = core.phase(t)
        if m.get("assignee") == who and t["id"] not in skip and ph in ("시작 전", "재작업 대기") \
                and all(state.get(d) == "완료" for d in core.split_list(m.get("after"))):
            ready[t["id"]] = f"{t['id']} {m.get('title', '')} ({ph}" + (f" {m.get('round')}회차" if m.get("round", "1") != "1" else "") + f", {m.get('mode')})"
    qs = core.questions()
    snap = {"ready": ready, "review": {}, "open_q": {}, "attn": [],
            "answered": {q["id"]: q["answers"][-1].get("text", "") for q in qs if q["asker"] == who and q["answers"]}}
    if core.is_pm(who):
        snap["review"] = {t["id"]: f"{t['id']} {t['meta'].get('title', '')} ({t['meta'].get('assignee')}, {t['meta'].get('round', '1')}회차)"
                          for t in ts if core.phase(t) == "검토 대기" and t["id"] not in skip}
        snap["open_q"] = {q["id"]: f"{q['id']} · {q['asker']} · {q['text']}" for q in qs if not q["answers"]}
        snap["attn"] = attention(ts, core.characters(), core.devices())
    return snap


def _reasons(base: dict, cur: dict) -> list[str]:
    """깨울 이유. 할 수 있는 작업과 검토 대기는 있기만 하면(--skip 제외), 답·질문·주의는 기다리기 시작한 뒤 새로 생긴 것만."""
    out = [f"할 수 있는 작업: {v}" for v in cur["ready"].values()]
    out += [f"검토 대기: {v}" for v in cur["review"].values()]
    out += [f"사람의 답: {k} → {v}" for k, v in cur["answered"].items() if base["answered"].get(k) != v]
    out += [f"새 질문: {v}" for k, v in cur["open_q"].items() if k not in base["open_q"]]
    out += [f"새 주의: {x}" for x in cur["attn"] if x not in base["attn"]]
    return out


def _clock(ts: float) -> str:
    return time.strftime("%H:%M", time.localtime(ts))


def _nap(until: float) -> None:
    while True:
        left = until - time.time()
        if left <= 0:
            return
        time.sleep(min(left, 5.0))  # 짧게 끊어 자서 멈춤 신호에 바로 반응한다


def cmd_wait(a) -> int:
    who = core.me(required=False)
    if not who:
        say("✗", "이 복제본에는 캐릭터 이름표가 없다 → /join")
        return core.NEED_INPUT
    skip = {core.norm_tid(x) for x in core.split_list(a.skip)}
    minutes = min(max(a.minutes if a.minutes is not None else 25.0, 0.0), 720.0)
    core.QUIET_OFFLINE = True

    def every() -> tuple[float, str]:
        if a.every is not None:
            return max(a.every, 0.01), "이번 실행에만"
        return core.check_minutes(who)

    polls, offline, retry_at = 0, False, 0.0

    def check() -> None:
        nonlocal polls, offline, retry_at
        core._OFFLINE = False
        ok = core.pull()
        polls += 1
        if core.has_remote() and not ok:
            retry_at = time.time() + min(every()[0] * 60, 300)  # 닿지 못하면 5분 안에 다시 본다
            if not offline:
                offline = True
                say("⚠", "원격에 닿지 못한다 — 닿을 때까지 계속 다시 본다")
        else:
            retry_at = 0.0
            if offline:
                offline = False
                say("·", "원격에 다시 닿았다")

    t0 = time.time()
    deadline = t0 + minutes * 60
    if time.time() - core.last_synced() >= every()[0] * 60:
        check()
    base = _snapshot(who, skip)
    reasons = _reasons(base, base)
    nxt = 0.0
    if not reasons:
        s = core.status_of(who)
        note = "새 일을 기다리는 중"
        if s.get("state") in ("대기", "쉼", None) and s.get("note") != note:  # 막힘·보고함은 그대로 둔다(그 자체가 정보다)
            core.set_status(who, state="대기", task="", note=note, next="", blocked="")
            core.publish("상태 대기(기다리는 중)")
        ev, src = every()
        say("·", f"기다린다 — origin 확인은 {core.fmt_minutes(ev)}마다({src}) · 이번 호출은 최대 {minutes:g}분"
            + (f" · 건너뜀 {', '.join(sorted(skip))}" if skip else ""))
        try:
            while True:
                nxt = retry_at or (core.last_synced() + every()[0] * 60)
                if nxt > deadline:  # 이번 호출 안에는 확인할 때가 오지 않는다
                    _nap(deadline)
                    break
                _nap(nxt)
                check()
                reasons = _reasons(base, _snapshot(who, skip))
                if reasons:
                    break
        except KeyboardInterrupt:
            say("·", "멈췄다")
            print("WAIT: stopped")
            return core.OK
    waited = int((time.time() - t0) // 60)
    if reasons:
        say("✓", "할 일이 있다" + (f" ({waited}분 기다림)" if waited else ""))
        for r in reasons:
            print(f"  · {r}")
        say("→", "python tools/team.py brief")
        print("WAIT: work")
    else:
        say("·", f"새 일이 없었다 — {minutes:g}분 기다림, origin 확인 {polls}번 · 다음 확인 {_clock(nxt) if nxt else '-'}"
            + (" · 원격에 닿지 못하는 중" if offline else ""))
        print("WAIT: timeout")
    return core.OK
