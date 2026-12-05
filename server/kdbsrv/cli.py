"""python -m kdbsrv <command>

    serve                         run the web server (participant pages on the LAN, /admin on 127.0.0.1)
    daily [--date D] [--force]    the 08:00 job; a second run on the same date repeats nothing
    generate --max N              make problems now
    poll                          look at open pull requests now
    add-person NAME [--github L] [--role approver] [--consent] [--n N]
    people                        list people
    seed-repo PATH --approver L   create a new guideline repository from the seed rules
    seed-proposals                queue the branch prescriptions korean-editor.md had, as pull requests
    publish-dist                  compile main and push dist
    client-zip OUT                write the client package served at /download/client.zip
    status                        counts, pool, budget, automation levels
"""
import argparse
import datetime
import json
import os
import sys

from . import config, db


def _log_to_file(cfg, name):
    """A process started without a console (pythonw, Task Scheduler) has no stdout: write to a log file."""
    os.makedirs(cfg["paths"]["logs"], exist_ok=True)
    path = os.path.join(cfg["paths"]["logs"], name)
    f = open(path, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = f
    return path


def _say(msg):
    print("%s %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg), flush=True)


def cmd_serve(a, cfg):
    import uvicorn
    from .app import create_app
    if sys.stdout is None or a.log:
        _log_to_file(cfg, "server.log")
    _say("server starting on %s:%s" % (cfg["server"]["host"], cfg["server"]["port"]))
    uvicorn.run(create_app(cfg), host=a.host or cfg["server"]["host"], port=a.port or cfg["server"]["port"],
                log_config=None, access_log=False)


def cmd_daily(a, cfg):
    from . import daily
    if sys.stdout is None or a.log:
        _log_to_file(cfg, "daily.log")
    _say("daily job for %s" % (a.date or "today"))
    res = daily.run(cfg, day=a.date, force=a.force, skip_llm=a.skip_llm, log=_say, only=a.only)
    failed = [k for k, v in res.items() if isinstance(v, dict) and v.get("error")]
    _say("daily job finished%s" % (": failed steps %s" % failed if failed else ""))
    return 1 if failed else 0


def cmd_generate(a, cfg):
    from . import generate, ingest
    conn = db.connect(config.db_path(cfg))
    day = a.date or datetime.date.today().isoformat()
    g = ingest.current_guidelines(cfg)
    print(json.dumps(ingest.clean_inbox(conn, cfg, g), ensure_ascii=False))
    print(json.dumps(generate.generate(conn, cfg, g, a.max, day), ensure_ascii=False))


def cmd_poll(a, cfg):
    from . import ghbot, gitrepo
    conn = db.connect(config.db_path(cfg))
    repo = gitrepo.GuidelinesRepo.from_config(cfg)
    gh = ghbot.from_config(cfg, config.github_token(cfg))
    for e in ghbot.poll(conn, cfg, repo, gh):
        print(json.dumps(e, ensure_ascii=False))


def cmd_add_person(a, cfg):
    conn = db.connect(config.db_path(cfg))
    pid, token = db.add_person(conn, a.name, a.role, a.github or "", a.consent, a.n)
    print("id %d  %s" % (pid, a.name))
    print("개인 링크: %s/p/%s" % (cfg["server"]["public_url"].rstrip("/"), token))
    print("토큰(다시 볼 수 없음): %s" % token)


def cmd_people(a, cfg):
    conn = db.connect(config.db_path(cfg))
    for p in conn.execute("SELECT * FROM people ORDER BY id"):
        print("%3d %-16s %-11s github=%-16s consent=%s active=%d" % (
            p["id"], p["name"], p["role"], p["github"] or "-", (p["consent_at"] or "-")[:10], p["active"]))


def cmd_seed_repo(a, cfg):
    sys.path.insert(0, os.path.join(cfg["root"], "seed"))
    import build_seed
    from . import gitrepo
    repo = gitrepo.create_seed_repo(a.path, build_seed.build(a.approver))
    print("main %s, dist %s at %s" % (repo.main_sha()[:7], repo.sha("refs/heads/dist")[:7], a.path))


def cmd_seed_proposals(a, cfg):
    sys.path.insert(0, os.path.join(cfg["root"], "seed"))
    import build_seed
    from . import distill, gitrepo, ingest
    conn = db.connect(config.db_path(cfg))
    repo = gitrepo.GuidelinesRepo.from_config(cfg)
    repo.sync()
    ids = distill.enqueue_seeds(conn, ingest.current_guidelines(cfg, repo), repo.approvers(), build_seed.BRANCH_SEEDS)
    print("queued %d seed proposals: %s" % (len(ids), ids))


def cmd_publish_dist(a, cfg):
    from . import gitrepo
    repo = gitrepo.GuidelinesRepo.from_config(cfg)
    repo.sync()
    print(repo.publish_dist(force=a.force))


def cmd_client_zip(a, cfg):
    from .app import client_zip
    data = client_zip(cfg)
    with open(a.out, "wb") as f:
        f.write(data)
    print("%s (%d bytes)" % (a.out, len(data)))


def cmd_status(a, cfg):
    from . import autonomy, evidence, llm
    conn = db.connect(config.db_path(cfg))
    day = datetime.date.today().isoformat()
    one = lambda sql, *args: conn.execute(sql, args).fetchone()[0]
    print("사람 %d명 (수집 동의 %d명)" % (one("SELECT COUNT(*) FROM people WHERE active=1"),
                                    one("SELECT COUNT(*) FROM people WHERE active=1 AND consent_at IS NOT NULL")))
    print("발췌: " + ", ".join("%s %d" % (r[0], r[1]) for r in conn.execute("SELECT status, COUNT(*) FROM segments GROUP BY 1")))
    print("문제: " + ", ".join("%s/%s %d" % (r[0], r[1], r[2]) for r in conn.execute("SELECT kind, status, COUNT(*) FROM problems GROUP BY 1,2")))
    print("칸 %d개 (채택 구간 %d개)" % (one("SELECT COUNT(*) FROM cells"), one("SELECT COUNT(*) FROM cells WHERE state!=''")))
    print("제안: " + ", ".join("%s %d" % (r[0], r[1]) for r in conn.execute("SELECT state, COUNT(*) FROM proposals GROUP BY 1")))
    w, t = evidence.measure_winrate(conn)
    print("측정용 문제 승률(30일): %d/%d" % (w, t))
    print("오늘 LLM 비용: $%.3f / $%.2f" % (llm.spent(conn, day), cfg["llm"]["daily_budget_usd"]))
    for s in autonomy.summary(conn, cfg):
        print("자동화 %-9s %d단계 (최근 %d건 중 수정 없이 승인 %d건)%s" % (
            s["kind"], s["level"], s["reviewed"], s["clean"], " 보류 ~%s" % s["hold_until"][:10] if s["hold_until"] else ""))
    for r in conn.execute("SELECT * FROM daily_steps WHERE day=(SELECT MAX(day) FROM daily_steps) ORDER BY at"):
        print("일일 작업 %s %-9s %s" % (r["day"], r["step"], r["status"]))


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="python -m kdbsrv", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("serve"); p.add_argument("--host"); p.add_argument("--port", type=int); p.add_argument("--log", action="store_true"); p.set_defaults(fn=cmd_serve)
    p = sub.add_parser("daily"); p.add_argument("--date"); p.add_argument("--force", action="store_true")
    p.add_argument("--skip-llm", action="store_true"); p.add_argument("--log", action="store_true")
    p.add_argument("--only", action="append", help="run only this step (repeatable)"); p.set_defaults(fn=cmd_daily)
    p = sub.add_parser("generate"); p.add_argument("--max", type=int, default=6); p.add_argument("--date"); p.set_defaults(fn=cmd_generate)
    p = sub.add_parser("poll"); p.set_defaults(fn=cmd_poll)
    p = sub.add_parser("add-person"); p.add_argument("name"); p.add_argument("--github"); p.add_argument("--role", default="participant")
    p.add_argument("--consent", action="store_true"); p.add_argument("--n", type=int); p.set_defaults(fn=cmd_add_person)
    p = sub.add_parser("people"); p.set_defaults(fn=cmd_people)
    p = sub.add_parser("seed-repo"); p.add_argument("path"); p.add_argument("--approver", action="append", default=[]); p.set_defaults(fn=cmd_seed_repo)
    p = sub.add_parser("seed-proposals"); p.set_defaults(fn=cmd_seed_proposals)
    p = sub.add_parser("publish-dist"); p.add_argument("--force", action="store_true"); p.set_defaults(fn=cmd_publish_dist)
    p = sub.add_parser("client-zip"); p.add_argument("out"); p.set_defaults(fn=cmd_client_zip)
    p = sub.add_parser("status"); p.set_defaults(fn=cmd_status)
    a = ap.parse_args(argv)
    return a.fn(a, config.load()) or 0
