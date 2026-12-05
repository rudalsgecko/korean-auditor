"""The daily job from inbox to a merged guideline that the agent's client then reads, the web
pages, and the tree compiler."""
import json
import os
import subprocess
import sys

from fastapi.testclient import TestClient

from conftest import APPROVERS, T0, add_people, decide, git, make_problem
from kdbsrv import assign, config, daily, db, ghbot
from kdbsrv import compile as C

SCRIPTS = os.path.join(config.load()["paths"]["client"], "scripts")


def llm_answer(purpose, prompt):
    if purpose == "method":
        return {"method": "PR의 변경 내용에서는 '진행하다'를 고치지 않는다"}
    if purpose == "measure":
        original = prompt.split("[원문]\n")[1].split("\n\n교정본")[0]
        return {"corrected": original.replace("을 진행했습니다", "을 했습니다")}
    target = prompt.split("[대상 문장] ")[1].split("\n")[0]
    return {"a": target.replace("을 진행했습니다", "을 했습니다"), "b": target.replace("시험을 진행했습니다", "시험을 마쳤습니다")}


def client_show(home, remote, *args):
    """Run the real client script the agent runs, against the test remote."""
    os.makedirs(home, exist_ok=True)
    with open(os.path.join(home, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"guidelines": str(remote)}, f)
    env = dict(os.environ, HUMANIZER_KO_HOME=str(home))
    out = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "kdb.py"), "show", "--refresh", "--json"] + list(args),
                         capture_output=True, env=env, check=True).stdout.decode("utf-8")
    return json.loads(out)


def test_from_collected_text_to_a_guideline_the_agent_reads(conn, cfg, repo, gh, remote, fake_llm, tmp_path):
    people = add_people(conn, 5)
    sender = conn.execute("SELECT * FROM people WHERE id=?", (people[0],)).fetchone()
    from kdbsrv import ingest
    segs = [{"doctype": "pr", "route": "pr", "heading": "변경 사항", "prev": "", "text": "%d번 모듈의 부하 시험을 진행했습니다." % i}
            for i in range(10)]
    assert ingest.accept_segments(conn, cfg, sender, {"segments": segs}, now=T0)[0]["accepted"] == 10
    cfg["daily"]["pool_target"] = 6
    llm = fake_llm(llm_answer)
    logs = []

    # day 1: inbox -> problems -> assignment
    r1 = daily.run(cfg, day="2026-12-06", runner=llm, gh=gh, repo=repo, log=logs.append)
    assert r1["inbox"] == {"ready": 10, "rejected": 0}
    assert r1["generate"]["evidence"] == 5 and r1["generate"]["measure"] == 1
    assert r1["assign"]["people"] == 5 and r1["assign"]["assigned"] > 0
    assert r1["notice"]["issue"] and "오늘 문제가 열렸습니다" in gh.issues[r1["notice"]["issue"]]["comments"][0]["body"]
    mine = conn.execute("SELECT COUNT(*) FROM assignments WHERE person_id=?", (people[0],)).fetchone()[0]
    assert mine == 0  # the sender never gets problems made from their own text

    # people answer: in the 변경 내용 paragraphs of PR descriptions they keep '진행하다'
    g, _, _ = repo.guidelines()
    decide(conn, cfg, g, people, "pr/change", "light-verb", "keep", n=8)

    # day 2: scores -> proposal -> pull request
    r2 = daily.run(cfg, day="2026-12-07", runner=llm, gh=gh, repo=repo, log=logs.append)
    assert [q["kind"] for q in r2["scores"]["queued"]] == ["exception"]
    opened = [e for e in r2["proposals"]["events"] if e["action"] == "opened"]
    assert len(opened) == 1
    n = opened[0]["pr"]
    assert gh.prs[n]["title"] == "[pr/change] light-verb 그대로: 문제 8개, 5명, 그대로 100%"
    assert any("새 PR: #%d" % n in c["body"] for c in gh.issues[r1["notice"]["issue"]]["comments"])

    # the agent does not see it before the merge
    before = client_show(tmp_path / "agent-home", remote, "--doctype", "pr", "--heading", "변경 사항")
    assert before["deeper"]["pr/change"] == []

    # a second run of the same day repeats nothing
    r2b = daily.run(cfg, day="2026-12-07", runner=llm, gh=gh, repo=repo, log=logs.append)
    assert len(gh.prs) == 1 and conn.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 1
    assert r2b["assign"] == r2["assign"] and sum("already done" in line for line in logs[-7:]) == 7

    # two of three approvers approve; the ten-minute poll merges and rebuilds dist
    gh.review(n, "a1")
    gh.review(n, "a3")
    events = ghbot.poll(conn, cfg, repo, gh, T0)
    assert [e["action"] for e in events] == ["merged", "dist-published"]

    # the agent now gets the branch prescription for that paragraph of a PR, and nowhere else
    after = client_show(tmp_path / "agent-home", remote, "--doctype", "pr", "--heading", "변경 사항", "--heading", "테스트")
    assert [(x["id"], x["action"]) for x in after["deeper"]["pr/change"]] == [("pr/change/light-verb", "그대로")]
    assert after["deeper"]["pr/test"] == []
    assert [x["action"] for x in after["rx"] if x["id"] == "light-verb"] == ["고침"]
    other = client_show(tmp_path / "agent-home", remote, "--doctype", "design")
    assert "pr/change/light-verb" not in json.dumps(other)

    # day 3: the merged prescription is not proposed again
    r3 = daily.run(cfg, day="2026-12-08", runner=llm, gh=gh, repo=repo, log=logs.append)
    assert r3["scores"]["queued"] == [] and len(gh.prs) == 1


def test_a_failed_step_does_not_stop_the_rest_and_is_retried(conn, cfg, repo, gh, fake_llm):
    add_people(conn, 3)
    make_problem(conn)
    boom = {"on": True}

    def flaky(*a, **k):
        if boom["on"]:
            raise OSError("claude is not reachable")
        return fake_llm(llm_answer)(*a, **k)

    from kdbsrv import ingest
    sender = conn.execute("SELECT * FROM people LIMIT 1").fetchone()
    ingest.accept_segments(conn, cfg, sender, {"segments": [
        {"doctype": "pr", "route": "pr", "heading": "", "prev": "", "text": "%d번 부하 시험을 진행했습니다." % i} for i in range(4)]}, now=T0)
    r = daily.run(cfg, day="2026-12-07", runner=flaky, gh=gh, repo=repo, log=lambda m: None)
    assert "error" in r["generate"] and r["assign"]["assigned"] == 3  # later steps still ran
    assert conn.execute("SELECT status FROM daily_steps WHERE step='generate'").fetchone()[0] == "failed"
    boom["on"] = False
    r = daily.run(cfg, day="2026-12-07", runner=flaky, gh=gh, repo=repo, log=lambda m: None)
    assert r["generate"]["evidence"] >= 1  # only the failed step runs again
    assert conn.execute("SELECT status FROM daily_steps WHERE step='generate'").fetchone()[0] == "done"


# ----------------------------------------------------------------- web

def make_app(cfg, host="10.0.0.7"):
    from kdbsrv.app import create_app
    return TestClient(create_app(cfg), client=(host, 50000))


def test_vote_page_hides_which_option_is_the_original(conn, cfg):
    (pid,) = add_people(conn, 1)
    token = db.new_token()
    conn.execute("UPDATE people SET token_hash=? WHERE id=?", (db.token_hash(token), pid))
    problem = make_problem(conn)
    today = __import__("datetime").date.today().isoformat()
    assign.assign_day(conn, cfg, today)
    web = make_app(cfg)
    html = web.get("/p/" + token).text
    data = json.loads(html.split('<script id="data" type="application/json">')[1].split("</script>")[0])
    opts = data["problems"][0]["options"]
    assert len(opts) == 3 and all(set(o) == {"text", "sentence"} for o in opts)  # no key, no side
    assert '"orig"' not in html and '"side"' not in html
    order = json.loads(conn.execute("SELECT order_json FROM assignments").fetchone()[0])
    aid = data["problems"][0]["assignment_id"]
    assert web.post("/p/%s/vote" % token, json={"assignment_id": aid, "pick": 7}).status_code == 400
    r = web.post("/p/%s/vote" % token, json={"assignment_id": aid, "pick": order.index("orig"), "tags": ["원문이 자연스러움", "지어낸 태그"]})
    assert r.json() == {"ok": True, "left": 0}
    v = conn.execute("SELECT * FROM votes").fetchone()
    assert (v["choice"], v["side"], json.loads(v["tags"])) == ("orig", "keep", ["원문이 자연스러움"])
    assert web.post("/p/%s/vote" % token, json={"assignment_id": aid, "pick": 0}).status_code == 409
    assert web.get("/p/wrong-token").status_code == 404
    assert problem


def test_consent_delete_api_and_admin_access(conn, cfg):
    pid, token = db.add_person(conn, "참여자")
    web = make_app(cfg)
    seg = {"doctype": "pr", "route": "pr", "heading": "", "prev": "", "text": "부하 시험을 진행했습니다."}
    auth = {"Authorization": "Bearer " + token}
    assert web.post("/api/v1/segments", json={"segments": [seg]}, headers=auth).status_code == 403  # no consent yet
    assert web.post("/p/%s/consent" % token, json={"agree": True}).json()["consent"] is True
    assert web.post("/api/v1/segments", json={"segments": [seg]}, headers=auth).json()["accepted"] == 1
    assert web.post("/api/v1/segments", json={"segments": [seg]}).status_code == 401
    page = web.get("/p/%s/me" % token).text
    assert "부하 시험을 진행했습니다." in page and "--token " + token in page
    sid = conn.execute("SELECT id FROM segments").fetchone()[0]
    assert web.post("/p/%s/segments/%d/delete" % (token, sid)).json() == {"ok": True}
    assert conn.execute("SELECT text, status FROM segments").fetchone()["status"] == "deleted"
    assert web.get("/download/client.zip?token=" + token).headers["content-type"] == "application/zip"
    assert web.get("/admin").status_code == 403  # from the LAN
    local = make_app(cfg, host="127.0.0.1")
    assert local.get("/admin").status_code == 200
    r = local.post("/admin/people", json={"name": "새 사람", "github": "u9", "role": "approver"})
    assert r.json()["link"].startswith(cfg["server"]["public_url"] + "/p/")
    assert conn.execute("SELECT COUNT(*) FROM people WHERE token_hash LIKE ?", ("%",)).fetchone()[0] == 2


# ----------------------------------------------------------------- compiler

def seed_files(repo):
    return repo.read(repo.main_sha())


def test_seed_tree_compiles_and_shows_in_tree_md(repo):
    g, errs = C.compile_tree(seed_files(repo), commit="abc")
    assert errs == []
    assert len(g["words"]) == 33 and len(g["symptoms"]) == 19 and len(g["nodes"][""]["guards"]) == 13
    assert "가운뎃점" in [w["title"] for w in g["words"]] and {"through", "stiff-word"} <= set(g["nodes"][""]["rx"])
    assert g["nodes"]["pr"]["by"] == "heading" and g["nodes"][""]["by"] == "doctype"
    md = C.tree_md(g)
    assert "## 지킬 것 (잠금)" in md and "### PR 설명 (`pr`)" in md and "| `comma` |" in md


def test_compiler_refuses_broken_trees(repo):
    base = seed_files(repo)

    def errors(**changes):
        files = dict(base)
        for k, v in changes.items():
            if v is None:
                files.pop(k, None)
            else:
                files[k] = v
        return C.compile_tree(files)[1]

    rx = C.format_rx("기능 동사", "고침", "동사로 쓴다", "테스트를 진행했습니다", "테스트했습니다", "")
    assert errors(**{"nodes/pr/change/light-verb.md": rx}) == []
    assert errors(**{"nodes/pr/test/light-verb.md": rx}) == []  # a listed branch needs no _node.md of its own
    assert "does not match AS-IS" in errors(**{"nodes/pr/light-verb.md": rx.replace("진행했습니다", "했습니다")})[0]
    assert "still matches TO-BE" in errors(**{"nodes/pr/light-verb.md": rx.replace("테스트했습니다", "테스트를 수행했습니다")})[0]
    assert "no symptom 'made-up'" in errors(**{"nodes/pr/made-up.md": rx})[0]
    assert "not listed as a 가지" in errors(**{"nodes/pr/nowhere/light-verb.md": rx})[0]
    assert "guard files live at the root only" in errors(**{"nodes/pr/guard-negation.md": base["nodes/guard-negation.md"]})[0]
    assert "has no TO-BE" in errors(**{"nodes/pr/light-verb.md": rx.replace("고침", "그대로")})[0]
    assert "bad regex" in errors(**{"symptoms/light-verb.md": "# 기능 동사\n\n- 탐지: `진행(`\n"})[0]
    assert "'default' group is required" in errors(**{"approvers.json": "{}"})[0]
    assert "is not a document type" in errors(**{"approvers.json": json.dumps({"default": ["a"], "novel": ["b"]})})[0]
    assert "words.md is missing" in errors(**{"words.md": None})


def test_approver_group_falls_back_to_default():
    approvers = {"default": APPROVERS, "pr": ["b1"]}
    assert C.approver_group(approvers, "pr/change") == ("pr", ["b1"])
    assert C.approver_group(approvers, "design/decision") == ("default", APPROVERS)
    assert C.approver_group(approvers, "") == ("default", APPROVERS)
