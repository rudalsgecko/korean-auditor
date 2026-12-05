"""Web server. Participant pages and the client API are served on the LAN; /admin answers only
to requests from this PC (127.0.0.1)."""
import datetime
import io
import json
import os
import threading
import time
import zipfile
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import assign, autonomy, config, db, evidence, ingest, llm

HERE = os.path.dirname(os.path.abspath(__file__))
TAGS = ["더 짧고 분명함", "원문이 자연스러움", "뜻이 달라짐", "고친 문장이 어색함", "둘 다 어색함"]
LOOPBACK = ("127.0.0.1", "::1", "localhost")
CLIENT_FILES = ["korean/install.py", "korean/seed-guidelines.json", "korean/scripts/kdb.py", "korean/scripts/ko_lint.py",
                "korean/scripts/harvest.py", "korean/scripts/html_text.py", "korean/scripts/audit_report.py", "korean/scripts/html_apply.py", "korean/scripts/rebase_lines.py", "agents/korean-auditor.md", "README.ko.md"]


def client_zip(cfg):
    """The client package: the same files as the repository, for PCs that cannot reach it."""
    root = os.path.dirname(cfg["paths"]["client"])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in CLIENT_FILES:
            full = os.path.join(root, rel)
            if os.path.exists(full):
                z.write(full, "humanizer-ko/" + rel)
    return buf.getvalue()


def create_app(cfg=None):
    cfg = cfg or config.load()

    @asynccontextmanager
    async def lifespan(_app):
        if cfg["github"].get("poll_minutes", 0) > 0 and not os.environ.get("KDB_NO_POLLER"):
            threading.Thread(target=poller, daemon=True, name="pr-poller").start()
        yield

    app = FastAPI(title="humanizer-kdb", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    env = Environment(loader=FileSystemLoader(os.path.join(HERE, "templates")), autoescape=select_autoescape(["html"]))
    app.mount("/static", StaticFiles(directory=os.path.join(HERE, "static")), name="static")

    def conn():
        return db.connect(config.db_path(cfg))

    def page(name, **ctx):
        return HTMLResponse(env.get_template(name).render(**ctx))

    def person_or_404(c, token):
        person = db.person_by_token(c, token)
        if not person:
            raise HTTPException(404, "없는 링크입니다. 관리자에게 개인 링크를 다시 받으세요.")
        return person

    def bearer(c, request):
        auth = request.headers.get("authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else request.query_params.get("token", "")
        person = db.person_by_token(c, token)
        if not person:
            raise HTTPException(401, "invalid token")
        return person

    def today():
        return datetime.date.today().isoformat()

    def guidelines():
        return ingest.current_guidelines(cfg)

    def problem_view(g, kdb, row):
        options = {o["key"]: o for o in json.loads(row["options"] or "[]")}
        order = [k for k in json.loads(row["order_json"]) if k in options]
        return {
            "assignment_id": row["assignment_id"], "done": row["a_status"] != "assigned",
            "gone": row["status"] == "void" or not options,
            "kind": row["kind"],
            "doctype": " > ".join(kdb.path_names(g, row["branch"] or "")) or (row["doctype"] or "문서 유형 모름"),
            "heading": row["heading"] or "", "prev": row["prev"] or "",
            "options": [{"text": options[k]["text"], "sentence": options[k].get("sentence", "")} for k in order],
        }

    # ------------------------------------------------------------- participant pages
    @app.get("/", response_class=HTMLResponse)
    def index():
        return page("index.html")

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/p/{token}", response_class=HTMLResponse)
    def vote_page(token: str):
        c = conn()
        person = person_or_404(c, token)
        kdb, _ = config.client()
        g = guidelines()
        rows = assign.todays(c, person["id"], today())
        problems = [problem_view(g, kdb, r) for r in rows]
        problems = [p for p in problems if not (p["gone"] and not p["done"])]
        return page("vote.html", person=person, token=token, day=today(), tags=TAGS,
                    data={"problems": problems, "tags": TAGS, "vote_url": "/p/%s/vote" % token})

    @app.post("/p/{token}/vote")
    async def vote(token: str, request: Request):
        c = conn()
        person = person_or_404(c, token)
        body = await request.json()
        a = c.execute("SELECT * FROM assignments WHERE id=? AND person_id=?", (body.get("assignment_id"), person["id"])).fetchone()
        if not a:
            raise HTTPException(404, "배정되지 않은 문제입니다.")
        pick = body.get("pick")
        if pick in ("custom", "skip"):
            choice = pick
        else:
            order = json.loads(a["order_json"])
            if not isinstance(pick, int) or not 0 <= pick < len(order):
                raise HTTPException(400, "보기 번호가 잘못됐습니다.")
            choice = order[pick]
        tags = [t for t in (body.get("tags") or []) if t in TAGS]
        res = evidence.record_vote(c, cfg, guidelines(), person["id"], a["id"], choice, body.get("custom_text") or "", tags)
        if not res["ok"]:
            return JSONResponse(res, status_code=409)
        left = c.execute("SELECT COUNT(*) FROM assignments WHERE person_id=? AND day=? AND status='assigned'",
                         (person["id"], a["day"])).fetchone()[0]
        return {"ok": True, "left": left}

    @app.get("/p/{token}/me", response_class=HTMLResponse)
    def me(token: str):
        c = conn()
        person = person_or_404(c, token)
        segs = c.execute("SELECT id, doctype, heading, text, status, day FROM segments WHERE person_id=? AND status!='deleted' "
                         "AND source='harvest' ORDER BY id DESC LIMIT 300", (person["id"],)).fetchall()
        gh = cfg["github"]
        guide_url = gh.get("client_git_url") or gh.get("git_url") or "<지침 저장소 주소>"
        base = cfg["server"]["public_url"].rstrip("/")
        stats = c.execute("SELECT COUNT(*) n, COALESCE(SUM(side IS NULL),0) skipped FROM votes WHERE person_id=?", (person["id"],)).fetchone()
        return page("me.html", person=person, token=token, segments=segs, stats=stats,
                    install_basic='python korean/install.py --guidelines "%s"' % guide_url,
                    install_full='python korean/install.py --guidelines "%s" --server %s --token %s' % (guide_url, base, token),
                    zip_url="%s/download/client.zip?token=%s" % (base, token))

    @app.post("/p/{token}/consent")
    async def consent(token: str, request: Request):
        c = conn()
        person = person_or_404(c, token)
        agree = bool((await request.json()).get("agree"))
        c.execute("UPDATE people SET consent_at=? WHERE id=?", (db.stamp() if agree else None, person["id"]))
        return {"ok": True, "consent": agree}

    @app.post("/p/{token}/segments/{sid}/delete")
    def delete_segment(token: str, sid: int):
        c = conn()
        person = person_or_404(c, token)
        if not ingest.delete_segment(c, person["id"], sid):
            raise HTTPException(404, "내가 보낸 문장이 아닙니다.")
        return {"ok": True}

    # ------------------------------------------------------------- client API
    @app.post("/api/v1/segments")
    async def api_segments(request: Request):
        c = conn()
        person = bearer(c, request)
        body, status = ingest.accept_segments(c, cfg, person, await request.json())
        return JSONResponse(body, status_code=status)

    @app.post("/api/v1/feedback")
    async def api_feedback(request: Request):
        c = conn()
        person = bearer(c, request)
        body, status = ingest.accept_feedback(c, cfg, person, await request.json())
        return JSONResponse(body, status_code=status)

    @app.get("/download/client.zip")
    def download(request: Request):
        bearer(conn(), request)
        return Response(client_zip(cfg), media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="humanizer-ko.zip"'})

    # ------------------------------------------------------------- admin (this PC only)
    def local_only(request):
        if not request.client or request.client.host not in LOOPBACK:
            raise HTTPException(403, "관리 화면은 서버 PC에서만 열 수 있습니다.")

    @app.get("/admin", response_class=HTMLResponse)
    def admin(request: Request, new: str = ""):
        local_only(request)
        c = conn()
        day = today()
        people = c.execute(
            "SELECT p.*, (SELECT COUNT(*) FROM assignments a WHERE a.person_id=p.id AND a.day=?) assigned, "
            "(SELECT COUNT(*) FROM assignments a WHERE a.person_id=p.id AND a.day=? AND a.status IN ('voted','skipped')) answered, "
            "(SELECT COUNT(*) FROM votes v WHERE v.person_id=p.id AND v.side IS NOT NULL) votes, "
            "(SELECT COUNT(*) FROM segments s WHERE s.person_id=p.id AND s.source='harvest') sent "
            "FROM people p ORDER BY p.id", (day, day)).fetchall()
        w, t = evidence.measure_winrate(c)
        ctx = {
            "day": day, "people": people, "new": new, "base": cfg["server"]["public_url"].rstrip("/"),
            "segments": c.execute("SELECT status, COUNT(*) n FROM segments GROUP BY 1 ORDER BY 1").fetchall(),
            "problems": c.execute("SELECT kind, status, COUNT(*) n FROM problems GROUP BY 1,2 ORDER BY 1,2").fetchall(),
            "cells": c.execute("SELECT * FROM cells ORDER BY (state!='') DESC, n DESC, branch, symptom LIMIT 200").fetchall(),
            "proposals": c.execute("SELECT * FROM proposals ORDER BY id DESC LIMIT 60").fetchall(),
            "split": evidence.split_report(c, cfg),
            "autonomy": autonomy.summary(c, cfg),
            "ledger": c.execute("SELECT day, purpose, COUNT(*) calls, SUM(ok) ok, ROUND(SUM(cost_usd),4) cost FROM ledger "
                                "GROUP BY 1,2 ORDER BY 1 DESC, 2 LIMIT 40").fetchall(),
            "spent": llm.spent(c, day), "budget": cfg["llm"]["daily_budget_usd"],
            "steps": c.execute("SELECT * FROM daily_steps ORDER BY day DESC, at LIMIT 21").fetchall(),
            "win": (w, t), "kind_names": {"exception": "가지 예외", "new": "새 처방", "wording": "문구 수정"},
        }
        return page("admin.html", **ctx)

    @app.post("/admin/people")
    async def admin_add_person(request: Request):
        local_only(request)
        body = await request.json()
        name = str(body.get("name") or "").strip()
        if not name:
            raise HTTPException(400, "이름이 필요합니다.")
        role = body.get("role") if body.get("role") in ("participant", "approver", "admin") else "participant"
        _, token = db.add_person(conn(), name, role, str(body.get("github") or "").strip())
        return {"ok": True, "link": "%s/p/%s" % (cfg["server"]["public_url"].rstrip("/"), token)}

    @app.post("/admin/people/{pid}/active")
    async def admin_set_active(pid: int, request: Request):
        local_only(request)
        conn().execute("UPDATE people SET active=? WHERE id=?", (1 if (await request.json()).get("active") else 0, pid))
        return {"ok": True}

    # ------------------------------------------------------------- pull request poller
    def poller():
        from . import daily, ghbot, gitrepo
        minutes = cfg["github"]["poll_minutes"]
        while True:
            time.sleep(minutes * 60)
            try:
                if not daily.github_ready(cfg):
                    continue
                c = conn()
                repo = gitrepo.GuidelinesRepo.from_config(cfg)
                events = ghbot.poll(c, cfg, repo, ghbot.from_config(cfg, config.github_token(cfg)))
                for e in events:
                    print("%s poll %s" % (db.stamp(), json.dumps(e, ensure_ascii=False)), flush=True)
                c.close()
            except Exception as e:  # keep the loop alive; the next round tries again
                print("%s poll failed: %s: %s" % (db.stamp(), type(e).__name__, e), flush=True)

    return app
