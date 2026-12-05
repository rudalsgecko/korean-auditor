"""Turn cell scores into guideline proposals.

    adopt      a cell inside an adoption zone (8+ problems, 4+ people, theta >= 0.70 or <= 0.30,
               and still on that side without its busiest voter)
    specialize a branch gets its own prescription only when its conclusion is the opposite of
               the prescription it inherits; a node whose evidence comes from a single branch
               below it (over 80%) concludes nothing itself, and a branch is not proposed when
               an ancestor is being proposed with the same conclusion
    confirm    the cell agrees with the prescription written at that same node: the evidence
               line and the example are refreshed (kind 'wording')
    retract    a prescription adopted by votes whose theta has come back past 0.55 (고침) or
               0.45 (그대로): the file is removed and the branch inherits again

To keep the tree from flapping, a cell gets one proposal in 30 days, and after a rejected or
expired proposal a new one needs half as many problems again.
"""
import datetime
import json
import re

from . import compile as C
from . import config, db, evidence, llm

METHOD_SCHEMA = {"type": "object", "properties": {"method": {"type": "string"}},
                 "required": ["method"], "additionalProperties": False}
METHOD_SYSTEM = """너는 한국어 교정 지침을 쓰는 편집자다. 동료들의 투표 결과를 보고 교정 에이전트가 따를 '방법' 한 줄을 쓴다.
- 한 문장, 80자 이내, '~한다'로 끝낸다.
- 다음에 다른 글에서 같은 상황을 만났을 때 무엇을 어떻게 쓸지를 말한다. 예문의 낱말에 매이지 않는다.
- '그대로'로 결론이 났으면 무엇을 왜 고치지 않는지를 쓴다.
- 꾸밈말, 예고 문구, '~하는 것이 중요하다'를 쓰지 않는다."""
KIND_NAMES = {"exception": "가지 예외", "new": "새 처방", "wording": "문구 수정", "retract": "철회", "revert": "되돌리기"}
ACTION_OF = {"fix": "고침", "keep": "그대로"}


def prev_n(evidence_line):
    m = re.search(r"문제\s*(\d+)", evidence_line or "")
    return int(m.group(1)) if m else 0


def evidence_line(cell, action, day):
    share = cell["n_fix"] / cell["n"] if action == "고침" else 1 - cell["n_fix"] / cell["n"]
    return "문제 %d개, %d명, %s %d%% (θ %.2f, %s)" % (cell["n"], cell["people"], action, round(share * 100), cell["theta"], day)


def examples(conn, branch, symptom, verdict, limit=5):
    """Closed problems of the cell with that verdict, the most one-sided first. Each has the
    target sentence and the fix option people chose most."""
    rows = conn.execute(
        "SELECT p.*, v.verdict, v.fix_votes, v.keep_votes FROM problems p JOIN verdicts v ON v.problem_id=p.id "
        "WHERE p.kind='evidence' AND p.symptom=? AND p.status='closed' AND v.verdict=? AND p.target!=''",
        (symptom, verdict)).fetchall()
    rows = [r for r in rows if evidence.under(r["branch"], branch)]
    rows.sort(key=lambda r: (-abs(r["fix_votes"] - r["keep_votes"]), len(r["target"])))
    out = []
    for r in rows[:limit]:
        options = {o["key"]: o for o in json.loads(r["options"] or "[]")}
        picks = {}
        for v in conn.execute("SELECT choice FROM votes WHERE problem_id=? AND side='fix'", (r["id"],)):
            picks[v["choice"]] = picks.get(v["choice"], 0) + 1
        best = max((k for k in picks if k in options), key=lambda k: picks[k], default="a" if "a" in options else "")
        out.append({"id": r["id"], "target": r["target"], "fixed": options.get(best, {}).get("sentence", ""),
                    "fix_votes": r["fix_votes"], "keep_votes": r["keep_votes"], "heading": r["heading"] or ""})
    return out


def write_method(conn, cfg, g, day, branch, symptom, action, exs, fallback, runner=None, now=None):
    """One line of 방법, phrased from the winning examples. Falls back to a fixed sentence when
    the budget is spent or the model gives nothing usable."""
    runner = runner or llm.run_json
    if not exs or llm.budget_left(cfg, conn, day) <= 0:
        return fallback
    kdb, _ = config.client()
    sdef = g["symptoms"].get(symptom, {})
    lines = ["[가지] %s" % (" > ".join(kdb.path_names(g, branch)) or "모든 문서"),
             "[증상] %s: %s" % (sdef.get("name", symptom), sdef.get("desc", "")),
             "[결론] %s" % action, "[투표 결과]"]
    for e in exs:
        if action == "고침":
            lines.append("- 원문: %s\n  고른 문장: %s (고침 %d표, 원문 %d표)" % (e["target"], e["fixed"], e["fix_votes"], e["keep_votes"]))
        else:
            lines.append("- 그대로 둔 문장: %s (원문 %d표, 고침 %d표)" % (e["target"], e["keep_votes"], e["fix_votes"]))
    data, _ = runner(cfg, conn, day, "method", METHOD_SYSTEM, "\n".join(lines) + "\n\n방법 한 줄을 JSON의 method에 낸다.",
                     METHOD_SCHEMA, now=now)
    method = " ".join(str((data or {}).get("method", "")).split()).rstrip(".")
    return method if 8 <= len(method) <= 120 and "|" not in method else fallback


def candidates(conn, cfg, g):
    """Proposals the current cells call for, before the anti-flapping rules. Strongest first."""
    kdb, _ = config.client()
    ev = cfg["evidence"]
    out = []
    voted = {(r["branch"], r["symptom"]) for r in conn.execute(
        "SELECT DISTINCT branch, symptom FROM proposals WHERE state IN ('merged','auto-merged') AND source='votes' "
        "AND kind IN ('exception','new','wording')")}
    for c in conn.execute("SELECT * FROM cells ORDER BY branch, symptom").fetchall():
        branch, sym = c["branch"], c["symptom"]
        if branch not in g["nodes"] or sym not in g["symptoms"]:
            continue
        own = g["nodes"][branch].get("rx", {}).get(sym)
        inherited = kdb.effective(g, evidence.parent(branch)).get(sym) if branch else None
        enough = c["n"] >= ev["min_problems"] and c["people"] >= ev["min_people"]
        kind = action = ""
        if c["state"]:
            action = ACTION_OF[c["state"]]
            if own:
                if own["action"] == action:
                    if prev_n(own.get("evidence")) == 0 or c["n"] >= prev_n(own.get("evidence")) * (1 + ev["regrow_ratio"]):
                        kind = "wording"
                elif inherited and inherited["action"] == action:
                    kind, action = "retract", "삭제"  # the branch file now only repeats what it inherits
                else:
                    kind = "exception" if branch else "new"
            elif not branch:
                kind = "new"
            elif inherited and inherited["action"] != action:
                kind = "exception"
        elif own and enough and (branch, sym) in voted:
            came_back = (own["action"] == "고침" and c["theta"] < ev["retract_fix_below"]) or \
                        (own["action"] == "그대로" and c["theta"] > ev["retract_keep_above"])
            if came_back:
                kind, action = "retract", "삭제"
        if kind:
            out.append({"branch": branch, "symptom": sym, "kind": kind, "action": action, "cell": dict(c),
                        "own": own, "inherited": inherited,
                        "strength": round(abs(c["theta"] - 0.5) * 2 * min(1.0, c["n"] / 12.0), 4)})
    # A conclusion proposed for an ancestor covers the branches below it: drop the repeats.
    pending = [(r["branch"], r["symptom"], r["action"]) for r in conn.execute(
        "SELECT branch, symptom, action FROM proposals WHERE state IN ('queued','open')")]
    above = pending + [(c["branch"], c["symptom"], c["action"]) for c in out if c["kind"] in ("exception", "new")]
    out = [c for c in out if not (c["kind"] == "exception" and any(
        sym == c["symptom"] and act == c["action"] and b != c["branch"] and evidence.under(c["branch"], b)
        for b, sym, act in above))]
    out.sort(key=lambda x: (-x["strength"], x["branch"], x["symptom"]))
    return out


def allowed(conn, cfg, cand, now):
    """Anti-flapping: '' when the candidate may be proposed, else why not."""
    ev = cfg["evidence"]
    last = conn.execute("SELECT * FROM proposals WHERE branch=? AND symptom=? AND state!='failed' ORDER BY id DESC LIMIT 1",
                        (cand["branch"], cand["symptom"])).fetchone()
    if not last:
        return ""
    if last["state"] in ("queued", "open"):
        return "a proposal for this cell is already %s" % last["state"]
    age = (now - db.parse_stamp(last["created_at"])).days
    if age < ev["proposal_cooldown_days"]:
        return "last proposal for this cell was %d days ago" % age
    if last["state"] in ("rejected", "expired", "closed") and cand["cell"]["n"] < last["n"] * (1 + ev["regrow_ratio"]):
        return "the cell has %d problems; needs %d after the %s proposal" % (
            cand["cell"]["n"], int(last["n"] * (1 + ev["regrow_ratio"]) + 0.999), last["state"])
    return ""


def build(conn, cfg, g, cand, day, runner=None, now=None):
    """Fill in path, file content, title and body for a candidate."""
    kdb, _ = config.client()
    branch, sym, action, cell = cand["branch"], cand["symptom"], cand["action"], cand["cell"]
    sname = g["symptoms"][sym]["name"]
    path = C.rx_path(branch, sym)
    where = branch or "뿌리"
    names = " > ".join(kdb.path_names(g, branch)) or "모든 문서"
    if action == "삭제":
        content = None
        base = cand["inherited"]
        title = "[%s] %s 철회: θ %.2f, 문제 %d개, %d명" % (where, sym, cell["theta"], cell["n"], cell["people"])
        body = ["`%s`를 지웁니다. 이 가지(%s)는 다시 위 단계의 처방%s을 따릅니다." % (
            path, names, " [%s]" % base["action"] if base else "(없음)"),
            "", "이 칸의 점수가 채택 구간 밖으로 돌아왔습니다: θ %.2f, 문제 %d개, 참여 %d명." % (cell["theta"], cell["n"], cell["people"])]
        exs = []
    else:
        verdict = "fix" if action == "고침" else "keep"
        exs = examples(conn, branch, sym, verdict)
        own = cand["own"]
        if cand["kind"] == "wording" and own:
            method = own["method"]
        else:
            if action == "고침":
                hint = (cand["inherited"] or {}).get("method") or g["nodes"][""].get("rx", {}).get(sym, {}).get("method") \
                    or next((d["hint"] for d in g["symptoms"][sym].get("detect", []) if d.get("hint")), "증상을 없애고 뜻은 그대로 둔다")
                fallback = hint
            else:
                fallback = "%s에서는 이 증상을 고치지 않는다" % names
            method = write_method(conn, cfg, g, day, branch, sym, action, exs, fallback, runner, now)
        as_is = exs[0]["target"] if exs else (own or {}).get("as_is", "")
        to_be = (exs[0]["fixed"] if exs else (own or {}).get("to_be", "")) if action == "고침" else ""
        if action == "고침" and not to_be:
            as_is = ""
        content = C.format_rx(sname, action, method, as_is, to_be, evidence_line(cell, action, day))
        share = cell["n_fix"] / cell["n"] if action == "고침" else 1 - cell["n_fix"] / cell["n"]
        title = "[%s] %s %s: 문제 %d개, %d명, %s %d%%" % (where, sym, action, cell["n"], cell["people"], action, round(share * 100))
        inh = cand["inherited"]
        body = ["%s: `%s`" % (KIND_NAMES[cand["kind"]], path), "",
                "- 가지: %s (`%s`)" % (names, where),
                "- 증상: %s (`%s`)" % (sname, sym),
                "- 결론: **%s**. %s" % (action, method),
                "- 물려받는 처방: %s" % ("[%s] %s" % (inh["action"], inh["method"]) if inh else "없음"),
                "- 근거: 문제 %d개 중 고침 %d개, 참여 %d명, θ %.2f (부모 %.2f), 최다 투표자를 뺀 θ %s" % (
                    cell["n"], cell["n_fix"], cell["people"], cell["theta"], cell["prior"],
                    "%.2f" % cell["loo_theta"] if cell["loo_theta"] is not None else "-")]
    if exs:
        col = "가장 많이 고른 수정" if action == "고침" else "보기로 냈던 수정"
        body += ["", "| 원문 | %s | 고침 | 원문 유지 |" % col, "| :--- | :--- | ---: | ---: |"]
        body += ["| %s | %s | %d | %d |" % (e["target"].replace("|", "/"), (e["fixed"] or "-").replace("|", "/"),
                                           e["fix_votes"], e["keep_votes"]) for e in exs]
    body += ["", "승인 그룹 과반이 승인하면 서버가 병합합니다. 문구를 고치려면 이 브랜치에 직접 커밋하세요. "
             "고친 분은 찬성으로 세고, 다른 분들의 이전 찬성은 다시 받습니다."]
    return {"path": path, "content": content, "title": title, "body": "\n".join(body)}


def enqueue(conn, cfg, g, approvers, day, now=None, runner=None):
    """Daily step 3: queue a proposal for every allowed candidate. Returns what was queued and skipped."""
    now = now or datetime.datetime.now()
    queued, skipped = [], []
    for cand in candidates(conn, cfg, g):
        why = allowed(conn, cfg, cand, now)
        if why:
            skipped.append("%s/%s: %s" % (cand["branch"] or "뿌리", cand["symptom"], why))
            continue
        built = build(conn, cfg, g, cand, day, runner, now)
        grp, _ = C.approver_group(approvers, cand["branch"])
        cell = cand["cell"]
        pid = conn.execute(
            "INSERT INTO proposals(branch, symptom, kind, action, path, content, title, body, grp, n, theta, people, strength, "
            "source, state, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'votes','queued',?)",
            (cand["branch"], cand["symptom"], cand["kind"], cand["action"], built["path"], built["content"], built["title"],
             built["body"], grp, cell["n"], cell["theta"], cell["people"], cand["strength"], db.stamp(now))).lastrowid
        queued.append({"id": pid, "title": built["title"], "kind": cand["kind"]})
    return {"queued": queued, "skipped": skipped}


def enqueue_seeds(conn, g, approvers, seeds, now=None):
    """Queue the branch prescriptions that korean-editor.md already had, as proposals to review."""
    out = []
    for s in seeds:
        if conn.execute("SELECT 1 FROM proposals WHERE branch=? AND symptom=? AND source='seed'", (s["branch"], s["symptom"])).fetchone():
            continue
        if s["symptom"] in g["nodes"].get(s["branch"], {}).get("rx", {}):
            continue
        kdb, _ = config.client()
        sname = g["symptoms"][s["symptom"]]["name"]
        content = C.format_rx(sname, s["action"], s["method"], s["as_is"], s["to_be"], "시드 (korean-editor 규칙, 투표 전)")
        grp, _ = C.approver_group(approvers, s["branch"])
        title = "[%s] %s %s: 시드 (투표 전)" % (s["branch"], s["symptom"], s["action"])
        body = "\n".join([
            "시드 처방: `%s`" % C.rx_path(s["branch"], s["symptom"]), "",
            "- 가지: %s" % " > ".join(kdb.path_names(g, s["branch"])),
            "- 증상: %s (`%s`)" % (sname, s["symptom"]),
            "- 결론: **%s**. %s" % (s["action"], s["method"]),
            "", "투표 근거는 아직 없습니다. 개인 교정 규칙에 있던 것을 팀 지침으로 올릴지 묻는 PR입니다."])
        kind = "exception" if s["branch"] else "new"
        pid = conn.execute(
            "INSERT INTO proposals(branch, symptom, kind, action, path, content, title, body, grp, strength, source, state, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,'seed','queued',?)",
            (s["branch"], s["symptom"], kind, s["action"], C.rx_path(s["branch"], s["symptom"]), content, title, body, grp, 0.0,
             db.stamp(now))).lastrowid
        out.append(pid)
    return out
