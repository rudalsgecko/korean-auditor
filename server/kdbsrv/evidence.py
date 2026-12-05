"""From votes to verdicts to cell scores.

The unit of evidence is the problem, not the vote: a problem takes 3 votes, and 2 more when
they split 2:1. Its verdict is 'fix' when the fixed versions got more votes than the original.

A cell is a branch of the tree crossed with a symptom. Its score

    theta = (fix verdicts + 4 * parent theta) / (problems + 4)

pulls a cell with few problems toward its parent. The parent's theta is computed without the
cell's own problems, and above the root it is 0.5.
"""
import json

from . import config, db


# ----------------------------------------------------------------- votes

def vote_side(kdb, g, problem, choice, custom_text):
    """'fix', 'keep', 'other', or None for a skip."""
    if choice == "skip":
        return None
    if choice == "custom":
        text = (custom_text or "").strip()
        if not text or " ".join(text.split()) == " ".join(problem["original"].split()):
            return "keep"
        if problem["kind"] != "evidence":
            return "other"  # neither the original nor the agent's text
        # a rewrite by hand counts as a fix when the symptom is gone from it
        return "keep" if kdb.has_symptom(g, problem["symptom"], _changed_part(problem, text)) else "fix"
    for o in json.loads(problem["options"]):
        if o["key"] == choice:
            return o.get("side") or "other"
    raise ValueError("unknown choice %r" % choice)


def _changed_part(problem, text):
    """The part of a hand-edited text that replaced the target sentence (the whole text if the
    surroundings were edited too)."""
    original, target = problem["original"], problem["target"] or ""
    i = original.find(target) if target else -1
    if i < 0:
        return text
    head, tail = original[:i], original[i + len(target):]
    if text.startswith(head) and text.endswith(tail) and len(text) >= len(head) + len(tail):
        return text[len(head):len(text) - len(tail)] if tail else text[len(head):]
    return text


def record_vote(conn, cfg, g, person_id, assignment_id, choice, custom_text="", tags=None, now=None):
    """Store one answer and close the problem if it has enough votes. Returns a status dict."""
    kdb, _ = config.client()
    a = conn.execute("SELECT * FROM assignments WHERE id=? AND person_id=?", (assignment_id, person_id)).fetchone()
    if not a:
        return {"ok": False, "error": "not your assignment"}
    if a["status"] in ("voted", "skipped"):
        return {"ok": False, "error": "already answered"}
    problem = conn.execute("SELECT * FROM problems WHERE id=?", (a["problem_id"],)).fetchone()
    if a["status"] == "expired" or problem["status"] == "void":
        return {"ok": False, "error": "this problem was withdrawn"}
    side = vote_side(kdb, g, problem, choice, custom_text)
    with db.tx(conn):
        conn.execute("INSERT INTO votes(assignment_id, person_id, problem_id, choice, side, custom_text, tags, created_at) "
                     "VALUES (?,?,?,?,?,?,?,?)",
                     (assignment_id, person_id, problem["id"], choice, side, (custom_text or "")[:4000] if choice == "custom" else None,
                      json.dumps(tags or [], ensure_ascii=False), db.stamp(now)))
        conn.execute("UPDATE assignments SET status=? WHERE id=?", ("skipped" if side is None else "voted", assignment_id))
        settle(conn, cfg, problem["id"], now)
    return {"ok": True, "side": side}


def tally(conn, problem_id, without=None):
    """(fix votes, keep votes) of a problem; `without` leaves one person out."""
    fix = keep = 0
    for v in conn.execute("SELECT person_id, side FROM votes WHERE problem_id=? AND side IN ('fix','keep')", (problem_id,)):
        if v["person_id"] == without:
            continue
        if v["side"] == "fix":
            fix += 1
        else:
            keep += 1
    return fix, keep


def settle(conn, cfg, problem_id, now=None):
    """Close the problem when its votes allow a verdict; ask for a second round on a split."""
    p = conn.execute("SELECT * FROM problems WHERE id=?", (problem_id,)).fetchone()
    if p["status"] != "open":
        return None
    first, second = cfg["votes"]["first_round"], cfg["votes"]["second_round"]
    if p["kind"] != "evidence":  # measure, feedback: 'other' votes count toward closing
        n_all = conn.execute("SELECT COUNT(*) FROM votes WHERE problem_id=? AND side IS NOT NULL", (problem_id,)).fetchone()[0]
        if n_all < p["votes_needed"]:
            return None
    fix, keep = tally(conn, problem_id)
    n = fix + keep
    if p["kind"] == "evidence":
        if n < p["votes_needed"]:
            return None
        if p["votes_needed"] < second and abs(fix - keep) < first:  # 2:1 after the first round
            conn.execute("UPDATE problems SET votes_needed=? WHERE id=?", (second, problem_id))
            return None
        if fix == keep:  # cannot happen with odd rounds; wait for one more vote
            conn.execute("UPDATE problems SET votes_needed=votes_needed+1 WHERE id=?", (problem_id,))
            return None
    verdict = "fix" if fix > keep else "keep"
    conn.execute("INSERT OR REPLACE INTO verdicts(problem_id, verdict, fix_votes, keep_votes, decided_at) VALUES (?,?,?,?,?)",
                 (problem_id, verdict, fix, keep, db.stamp(now)))
    conn.execute("UPDATE problems SET status='closed', closed_at=? WHERE id=?", (db.stamp(now), problem_id))
    conn.execute("UPDATE assignments SET status='expired' WHERE problem_id=? AND status='assigned'", (problem_id,))
    return verdict


# ----------------------------------------------------------------- cells

def under(branch, node):
    """True when `branch` is `node` or below it."""
    return node == "" or branch == node or branch.startswith(node + "/")


def parent(node):
    return node.rsplit("/", 1)[0] if "/" in node else ""


def theta_of(n_fix, n, prior, weight):
    return (n_fix + weight * prior) / (n + weight)


def cell_scores(problems, nodes, weight):
    """Scores for one symptom. `problems` is [(branch, verdict)]; `nodes` the tree's node paths.
    Returns {node: {n, n_fix, theta, prior}} for every node with at least one problem at or
    below it."""
    def count(node, minus=None):
        sel = [v for b, v in problems if under(b, node) and not (minus is not None and under(b, minus))]
        return len(sel), sum(1 for v in sel if v == "fix")

    priors = {"": 0.5}

    def prior(node):
        if node not in priors:
            par = parent(node)
            n, f = count(par, minus=node)
            priors[node] = theta_of(f, n, prior(par), weight)
        return priors[node]

    out = {}
    for node in sorted(nodes, key=lambda x: (x.count("/"), x)):
        n, f = count(node)
        if n:
            out[node] = {"n": n, "n_fix": f, "prior": prior(node), "theta": theta_of(f, n, prior(node), weight)}
    return out


def one_child_share(node, branches):
    """Largest share of a node's problems that comes from a single child branch. Problems
    labelled with the node itself (deeper level unknown) belong to no child."""
    counts = {}
    for b in branches:
        if b != node:
            rest = b[len(node) + 1:] if node else b
            child = rest.split("/")[0]
            counts[child] = counts.get(child, 0) + 1
    return max(counts.values()) / len(branches) if counts and branches else 0.0


def zone(theta, ev):
    if theta >= ev["fix_at"]:
        return "fix"
    if theta <= ev["keep_at"]:
        return "keep"
    return ""


def recompute_cells(conn, cfg, g, now=None):
    """Rebuild the cells table from the verdicts of evidence problems. Returns the number of cells."""
    ev = cfg["evidence"]
    w = ev["prior_weight"]
    rows = conn.execute(
        "SELECT p.id, p.branch, p.symptom, v.verdict, v.fix_votes, v.keep_votes FROM problems p "
        "JOIN verdicts v ON v.problem_id=p.id WHERE p.kind='evidence' AND p.status='closed'").fetchall()
    by_sym = {}
    for r in rows:
        by_sym.setdefault(r["symptom"], []).append(r)
    nodes = list(g["nodes"])
    with db.tx(conn):
        conn.execute("DELETE FROM cells")
        total = 0
        for sym, probs in by_sym.items():
            scores = cell_scores([(r["branch"], r["verdict"]) for r in probs], nodes, w)
            for node, sc in scores.items():
                mine = [r for r in probs if under(r["branch"], node)]
                ids = [r["id"] for r in mine]
                marks = ",".join("?" * len(ids))
                voters = conn.execute("SELECT person_id, COUNT(*) c FROM votes WHERE side IN ('fix','keep') AND problem_id IN (%s) "
                                      "GROUP BY person_id ORDER BY c DESC, person_id" % marks, ids).fetchall()
                people = len(voters)
                # leave out the busiest voter: the conclusion must not rest on one person
                loo = None
                if voters:
                    top = voters[0]["person_id"]
                    n2 = f2 = 0
                    for r in mine:
                        fix, keep = tally(conn, r["id"], without=top)
                        if fix != keep:
                            n2 += 1
                            f2 += 1 if fix > keep else 0
                    loo = theta_of(f2, n2, sc["prior"], w)
                state = zone(sc["theta"], ev)
                if sc["n"] < ev["min_problems"] or people < ev["min_people"]:
                    state = ""
                elif one_child_share(node, [r["branch"] for r in mine]) > ev["max_child_share"]:
                    state = ""  # the evidence comes from one branch below: the conclusion belongs there
                elif state == "fix" and (loo is None or loo < ev["retract_fix_below"]):
                    state = ""
                elif state == "keep" and (loo is None or loo > ev["retract_keep_above"]):
                    state = ""
                split = ""
                if sc["n"] >= ev["split_min_problems"] and ev["split_low"] <= sc["theta"] <= ev["split_high"]:
                    clear = sum(1 for r in mine if abs(r["fix_votes"] - r["keep_votes"]) >= 3)
                    split = "hidden" if clear * 2 >= sc["n"] else "taste"
                conn.execute(
                    "INSERT INTO cells(branch, symptom, n, n_fix, people, theta, prior, loo_theta, state, split, updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (node, sym, sc["n"], sc["n_fix"], people, sc["theta"], sc["prior"], loo, state, split, db.stamp(now)))
                total += 1
    return total


def measure_winrate(conn, days=30, now=None):
    """(wins, total) of measure problems closed in the last `days`: how often the agent's full
    correction beat the original."""
    import datetime
    since = db.stamp((now or datetime.datetime.now()) - datetime.timedelta(days=days))
    row = conn.execute(
        "SELECT COALESCE(SUM(v.verdict='fix'),0) w, COUNT(*) t FROM problems p JOIN verdicts v ON v.problem_id=p.id "
        "WHERE p.kind='measure' AND v.decided_at>=?", (since,)).fetchone()
    return row["w"], row["t"]


def split_report(conn, cfg):
    """Cells with many problems and a score near one half, each with the sentences people fixed
    and the sentences people kept, for the approvers to look for a hidden attribute."""
    out = []
    for c in conn.execute("SELECT * FROM cells WHERE split!='' ORDER BY n DESC").fetchall():
        rows = conn.execute(
            "SELECT p.id, p.branch, p.target, p.heading, v.verdict, v.fix_votes, v.keep_votes FROM problems p "
            "JOIN verdicts v ON v.problem_id=p.id WHERE p.kind='evidence' AND p.symptom=? AND p.status='closed'",
            (c["symptom"],)).fetchall()
        mine = [r for r in rows if under(r["branch"], c["branch"]) and r["target"]]
        mine.sort(key=lambda r: -abs(r["fix_votes"] - r["keep_votes"]))
        out.append({"cell": dict(c),
                    "fixed": [dict(r) for r in mine if r["verdict"] == "fix"][:12],
                    "kept": [dict(r) for r in mine if r["verdict"] == "keep"][:12]})
    return out
