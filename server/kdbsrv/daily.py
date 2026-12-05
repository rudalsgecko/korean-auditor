"""The 08:00 job. Seven steps, each recorded per day so a second run repeats nothing.

    1 inbox      filter collected excerpts, attach the branch
    2 prs        merge approved pull requests, close old ones, rebuild dist if main moved
    3 scores     verdicts -> cell scores -> queued proposals (adopt, specialize, confirm, retract)
    4 proposals  open pull requests, strongest first; merge at once where automation allows
    5 generate   refill the problem pool with `claude -p`, inside the daily budget
    6 assign     N problems for each person
    7 notice     comment on the pinned issue: today's problems are open, what was merged
"""
import datetime
import json
import traceback

from . import assign, autonomy, config, db, distill, evidence, generate, ghbot, gitrepo, ingest

STEPS = ("inbox", "prs", "scores", "proposals", "generate", "assign", "notice")


def github_ready(cfg):
    return bool(cfg["github"].get("repo") and config.github_token(cfg))


def run(cfg, day=None, now=None, force=False, skip_llm=False, runner=None, gh=None, repo=None, log=print, only=None):
    now = now or datetime.datetime.now()
    day = day or now.strftime("%Y-%m-%d")
    if day != now.strftime("%Y-%m-%d"):  # a run for another date behaves as if it were 08:00 that day
        now = datetime.datetime.strptime(day + " 08:00:00", "%Y-%m-%d %H:%M:%S")
    conn = db.connect(config.db_path(cfg))
    repo = repo or gitrepo.GuidelinesRepo.from_config(cfg)
    online = gh is not None or github_ready(cfg)
    if online and gh is None:
        gh = ghbot.from_config(cfg, config.github_token(cfg))
    try:
        repo.sync()
    except RuntimeError as e:
        log("guideline repository: %s" % e)
    state = {"g": ingest.current_guidelines(cfg, repo), "events": []}
    results = {}

    def step_inbox():
        return ingest.clean_inbox(conn, cfg, state["g"], now)

    def step_prs():
        if online:
            events = ghbot.poll(conn, cfg, repo, gh, now)
        else:
            status, detail = repo.publish_dist()
            events = [{"action": "dist-" + status, "note": detail}] if status != "current" else []
        state["events"] += events
        state["g"] = ingest.current_guidelines(cfg, repo)
        return events

    def step_scores():
        n = evidence.recompute_cells(conn, cfg, state["g"], now)
        q = distill.enqueue(conn, cfg, state["g"], repo.approvers(), day, now,
                            runner=(lambda *a, **k: (None, {"cost_usd": 0.0, "ok": False, "model": ""})) if skip_llm else runner)
        return {"cells": n, "queued": q["queued"], "skipped": q["skipped"]}

    def step_proposals():
        levels = autonomy.refresh(conn, cfg, now)
        events = ghbot.open_queued(conn, cfg, repo, gh, now) if online else []
        state["events"] += events
        if any(e["action"] == "auto-merged" for e in events):
            state["g"] = ingest.current_guidelines(cfg, repo)
        return {"levels": levels, "events": events}

    def step_generate():
        if skip_llm:
            return {"skipped": "no LLM in this run"}
        want = cfg["daily"]["pool_target"] - generate.open_pool(conn)
        if want <= 0:
            return {"pool": "full"}
        return generate.generate(conn, cfg, state["g"], want, day, now, runner)

    def step_assign():
        return assign.assign_day(conn, cfg, day, now)

    def step_notice():
        a = results.get("assign") or {}
        lines = ["**%s** 오늘 문제가 열렸습니다. %d명에게 %d문제를 배정했습니다. 각자 개인 링크에서 풀어 주세요." % (
            day, a.get("people", 0), a.get("assigned", 0))]
        names = {"merged": "병합", "auto-merged": "자동 병합", "rejected": "반대로 닫음", "expired": "기한이 지나 닫음",
                 "opened": "새 PR", "reverted": "되돌림"}
        for e in state["events"]:
            if e.get("action") in names and e.get("pr"):
                lines.append("- %s: #%d %s" % (names[e["action"]], e["pr"], e.get("title", "")))
        if not online:
            return {"skipped": "GitHub is not configured", "text": lines}
        if not a.get("assigned") and len(lines) == 1:
            return {"skipped": "nothing to announce: no problems assigned and no guideline changes"}
        number = ghbot.notice(conn, cfg, gh, day, lines)
        return {"issue": number, "lines": len(lines)}

    fns = {"inbox": step_inbox, "prs": step_prs, "scores": step_scores, "proposals": step_proposals,
           "generate": step_generate, "assign": step_assign, "notice": step_notice}
    for step in STEPS:
        if only and step not in only:
            continue
        if db.step_done(conn, day, step) and not force:
            log("%s %-9s already done" % (day, step))
            row = conn.execute("SELECT detail FROM daily_steps WHERE day=? AND step=?", (day, step)).fetchone()
            try:
                results[step] = json.loads(row["detail"])
            except (ValueError, TypeError):
                results[step] = {}
            continue
        try:
            detail = fns[step]()
            results[step] = detail
            db.mark_step(conn, day, step, "done", json.dumps(detail, ensure_ascii=False, default=str), now=datetime.datetime.now())
            log("%s %-9s %s" % (day, step, json.dumps(detail, ensure_ascii=False, default=str)[:600]))
        except Exception as e:  # one failed step must not stop the others; the next run retries it
            db.mark_step(conn, day, step, "failed", "%s: %s" % (type(e).__name__, e), now=datetime.datetime.now())
            log("%s %-9s FAILED %s: %s\n%s" % (day, step, type(e).__name__, e, traceback.format_exc(limit=4)))
            results[step] = {"error": str(e)}
    conn.close()
    return results
