#!/usr/bin/env python3
"""team_log — 로그·상태·질문과 답·올리기 (표준 라이브러리).

  log --kind 한일|결정|실패|결과|메모 --text "…" [--task T-0012] [--project]     작업 로그 (--project 는 PM 의 프로젝트 로그)
  log show [--task T-0012] [--kind 결정] [--project] [-n 20]
  status --state 진행|대기|막힘|쉼 [--task T-0012] [--note …] [--next "다음 할 일"] [--blocked "막힌 것"]
  ask --text "질문" [--task T-0012] [--option "가" --option "나"] [--why "왜 사람이 정해야 하나"]
  answer Q-minsu-3 --text "사람이 한 말 그대로"        사람이 이 세션에서 답했을 때만 기록한다
  questions [--all] [--mine]
  interval                      확인 간격 보기 (wait 가 origin 을 얼마나 자주 보는가 — 기본 60분)
  interval --minutes 30         이 캐릭터의 간격을 정한다 (사람이 이 세션에서 정해 줬을 때)
  interval --minutes 10 --to minsu   PM: 그 캐릭터의 간격을 정한다 · interval --minutes 30 --team   PM: 팀 기본값
  interval --clear [--to minsu | --team]   정한 값을 지운다
  save -m "무엇을 고쳤나"      손으로 고친 내 관리 파일(프로필, PM 의 작업 지시 등)을 올린다
  sync                          받아 오고, 못 올린 커밋이 있으면 올린다

로그는 캐릭터의 기억이다. 세션이 끝나면 대화는 사라지므로, 다음 세션이 이어갈 수 있게 남긴다.
스스로 내린 결정은 --kind 결정 으로 남긴다 — 보고서에 자동으로 모인다.
"""
from __future__ import annotations

import team_core as core
from team_core import say, die


def cmd_log(a) -> int:
    if a.action == "show":
        return _log_show(a)
    who = core.me()
    if not a.text:
        die("--text 가 필요하다")
    kind = a.kind or "한일"
    tid = core.norm_tid(a.task) if a.task else None
    if a.project:
        core.need_pm()
        core.add_project_log(kind, a.text, tid)
        where = "프로젝트 로그"
    else:
        if kind not in core.LOG_KINDS:
            die(f"--kind 는 {' · '.join(core.LOG_KINDS)} 중 하나")
        core.add_log(who, kind, a.text, tid)
        where = "작업 로그"
        st = core.status_of(who)
        if st.get("state") == "진행":  # 로그를 남길 때마다 '살아 있음'도 갱신된다
            core.set_status(who)
    core.publish(f"로그 {kind}: {core.one_line(a.text)[:60]}", push=not a.local)
    say("✓", f"{where} · {tid or '-'} · {kind}")
    return core.OK


def _log_show(a) -> int:
    if a.project:
        rows = core.read_log(core.main_root() / "PROJECT_LOG.md")
    else:
        rows = core.my_logs(a.who or core.me())
    if a.task:
        rows = [r for r in rows if r["task"] == core.norm_tid(a.task)]
    if a.kind:
        rows = [r for r in rows if r["kind"] == a.kind]
    for r in rows[-(a.n or 20):]:
        print(f"{r['at']} · {r['task']} · {r['kind']} · {r['text']}")
    if not rows:
        say("·", "기록이 없다")
    return core.OK


def cmd_status(a) -> int:
    who = core.me()
    if not any([a.state, a.note, a.next, a.blocked, a.task]):
        s = core.status_of(who)
        print(f"{who}: {s.get('state', '?')} · 작업 {s.get('task') or '-'} · {s.get('note') or ''} · 갱신 {core.ago(s.get('updated'))}")
        if s.get("next"):
            print(f"  다음: {s['next']}")
        if s.get("blocked"):
            print(f"  막힌 것: {s['blocked']}")
        return core.OK
    if a.state and a.state not in core.CHAR_STATES:
        die(f"--state 는 {' · '.join(core.CHAR_STATES)} 중 하나")
    tid = core.norm_tid(a.task) if a.task else None
    s = core.set_status(who, state=a.state, task=tid, note=a.note, next=a.next, blocked=a.blocked)
    core.publish(f"상태 {s.get('state')}" + (f" {s.get('task')}" if s.get("task") else ""), push=not a.local)
    say("✓", f"상태: {s.get('state')} · 작업 {s.get('task') or '-'}" + (f" · 다음: {s['next']}" if s.get("next") else ""))
    return core.OK


def cmd_ask(a) -> int:
    who = core.me()
    core.pull()
    if not a.text:
        die("--text 가 필요하다")
    qf = core.char_dir(who) / "questions.jsonl"
    n = len(core.read_jsonl(qf)) + 1
    qid = f"Q-{who}-{n}"
    tid = core.norm_tid(a.task) if a.task else ""
    core.append_jsonl(qf, {"id": qid, "at": core.now(), "task": tid, "text": core.one_line(a.text),
                           "options": [core.one_line(o) for o in (a.option or [])], "why": core.one_line(a.why or "")})
    core.add_log(who, "메모", f"사람에게 질문 {qid}: {core.one_line(a.text)}", tid or None)
    core.publish(f"질문 {qid}")
    say("✓", f"{qid} 를 올렸다 — 답은 사람이 한다(PM 이 대신 답하지 않는다)")
    say("→", "답을 기다리는 동안 이 질문과 상관없는 일을 계속한다. 답은 brief 에 나타난다")
    return core.OK


def cmd_answer(a) -> int:
    who = core.me()
    core.pull()
    qs = {q["id"]: q for q in core.questions()}
    if a.qid not in qs:
        die(f"질문 {a.qid} 가 없다 → python tools/team.py questions")
    if not a.text:
        die("--text 에 사람이 한 말을 그대로 적는다", core.NEED_INPUT)
    core.append_jsonl(core.char_dir(who) / "answers.jsonl",
                      {"q": a.qid, "at": core.now(), "text": core.one_line(a.text), "by": "사람"})
    q = qs[a.qid]
    core.add_log(who, "메모", f"사람의 답 기록 {a.qid}: {core.one_line(a.text)}", q.get("task") or None)
    if core.is_pm(who):
        core.add_project_log("결정", f"{a.qid} ({q['asker']}) {q['text']} → 사람: {core.one_line(a.text)}", q.get("task") or None)
    core.publish(f"답 {a.qid}")
    say("✓", f"{a.qid} 의 답을 기록했다 — {q['asker']} 가 다음 brief 에서 본다")
    return core.OK


def cmd_questions(a) -> int:
    core.refresh()
    who = core.me(required=False)
    qs = core.questions()
    if a.mine:
        qs = [q for q in qs if q["asker"] == who]
    if not a.all:
        qs = [q for q in qs if not q["answers"]]
    if not qs:
        say("·", "열린 질문이 없다" if not a.all else "질문이 없다")
        return core.OK
    for q in qs:
        print(f"■ {q['id']} · {q['asker']} · {q.get('task') or '-'} · {q['at']} ({core.ago(q['at'])})")
        print(f"  {q['text']}")
        if q.get("why"):
            print(f"  왜 사람이 정해야 하나: {q['why']}")
        for i, o in enumerate(q.get("options") or [], 1):
            print(f"  {i}) {o}")
        for an in q["answers"]:
            print(f"  → 답({an['at']}, {an['recorded_by']} 가 기록): {an['text']}")
    return core.OK


def cmd_save(a) -> int:
    who = core.me()
    own = core.owned_prefixes(who)
    mine = [f for f in core.changed_files() if core.is_owned(f, own)]
    if not mine:
        say("·", "올릴 내 관리 파일이 없다")
        core.publish("저장", push=True)
        return core.OK
    msg = a.message or ("고침: " + ", ".join(mine[:3]) + (" …" if len(mine) > 3 else ""))
    core.publish(msg)
    say("✓", f"올렸다: {', '.join(mine[:6])}" + (" …" if len(mine) > 6 else ""))
    return core.OK


def cmd_sync(a) -> int:
    core.me()
    ok = core.pull(quiet=False)
    if ok:
        say("✓", "받고 올렸다 — main 은 origin 과 같다")
    return core.OK


_fmt_min = core.fmt_minutes


def cmd_interval(a) -> int:
    who = core.me()
    if a.minutes is None and not a.clear:
        core.refresh()
        rows = []
        for cid, c in core.characters().items():
            m, src = core.check_minutes(cid)
            rows.append([f"{c.get('name', cid)} ({cid})" + (" ← 나" if cid == who else ""), _fmt_min(m), src])
        print(core.table(rows, ["캐릭터", "확인 간격", "어디서 정했나"]))
        print("\n· 기다리는 캐릭터(wait)가 origin 을 받아 보는 간격이다. 바꾼 값은 그 캐릭터가 다음에 확인할 때부터 적용된다")
        return core.OK
    if a.minutes is not None and not (core.MIN_CHECK_MINUTES <= a.minutes <= core.MAX_CHECK_MINUTES):
        die(f"--minutes 는 {core.MIN_CHECK_MINUTES:g}~{core.MAX_CHECK_MINUTES:g}(분)")
    core.pull()
    if a.team or a.to:
        core.need_pm()
        tm = core.team()
        if a.team:
            if a.clear:
                tm.pop("check_minutes", None)
                msg = "팀 확인 간격을 기본값(1시간)으로 되돌림"
            else:
                tm["check_minutes"] = a.minutes
                msg = f"팀 기본 확인 간격 {_fmt_min(a.minutes)}"
        else:
            if a.to not in core.characters():
                die(f"캐릭터 '{a.to}' 가 없다")
            by = tm.setdefault("check_minutes_by", {})
            if a.clear:
                by.pop(a.to, None)
                msg = f"{a.to} 의 확인 간격 지정을 지움"
            else:
                by[a.to] = {"minutes": a.minutes, "at": core.now_s()}
                msg = f"{a.to} 의 확인 간격 {_fmt_min(a.minutes)}"
            if not by:
                tm.pop("check_minutes_by", None)
        core.write_json(core.main_root() / "team" / "team.json", tm)
        core.add_project_log("결정", msg + (f" — {a.note}" if a.note else ""))
        core.publish(msg)
        say("✓", msg + " — 기다리는 캐릭터가 다음에 확인할 때부터 적용된다")
        return core.OK
    sp = core.char_dir(who) / "settings.json"
    st = core.read_json(sp, {}) or {}
    if a.clear:
        st.pop("check_minutes", None)
        st.pop("check_at", None)
        msg = "내 확인 간격 지정을 지움"
    else:
        st.update({"check_minutes": a.minutes, "check_at": core.now_s()})
        msg = f"내 확인 간격 {_fmt_min(a.minutes)}"
    core.write_json(sp, st)
    core.add_log(who, "메모", msg + (f" — {a.note}" if a.note else ""))
    core.publish(msg)
    m, src = core.check_minutes(who)
    say("✓", f"{msg} → 지금 적용되는 값: {_fmt_min(m)} ({src})")
    return core.OK
