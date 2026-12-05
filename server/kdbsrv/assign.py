"""Hand out the day's problems: N for each person, never their own text, unresolved first."""
import json
import random

from . import db


def votes_cast(conn, problem_id):
    return conn.execute("SELECT COUNT(*) FROM votes WHERE problem_id=? AND side IS NOT NULL", (problem_id,)).fetchone()[0]


def assign_day(conn, cfg, day, now=None):
    """Give every active person their problems for `day`. Safe to run twice: it only tops up.

    Yesterday's unanswered assignments expire first, so those problems return to the pool. A
    problem goes to no more people than it still needs votes from, and problems that already
    have votes go first, so that conclusions are reached instead of many problems staying half
    answered. People take turns, one problem each, so that a cell is not decided by the same
    three people."""
    stats = {"people": 0, "assigned": 0, "short": 0}
    with db.tx(conn):
        conn.execute("UPDATE assignments SET status='expired' WHERE status='assigned' AND day<?", (day,))
        people = conn.execute("SELECT * FROM people WHERE active=1 ORDER BY id").fetchall()
        problems = conn.execute("SELECT * FROM problems WHERE status='open' ORDER BY id").fetchall()
        need = {}
        for p in problems:
            cast = votes_cast(conn, p["id"])
            pending = conn.execute("SELECT COUNT(*) FROM assignments WHERE problem_id=? AND status='assigned'",
                                   (p["id"],)).fetchone()[0]
            need[p["id"]] = {"row": p, "cast": cast, "room": p["votes_needed"] - cast - pending}
        rng = random.Random(day)
        order = list(people)
        rng.shuffle(order)  # so the same people do not always get first pick
        state = {}
        for person in order:
            state[person["id"]] = {
                "n": person["n_daily"] or cfg["daily"]["problems_per_person"],
                "have": conn.execute("SELECT COUNT(*) FROM assignments WHERE person_id=? AND day=?", (person["id"], day)).fetchone()[0],
                "seen": {r["problem_id"] for r in conn.execute("SELECT problem_id FROM assignments WHERE person_id=?", (person["id"],))},
            }
        stats["people"] = len(order)
        # One problem per person per round. A person takes the problem nearest to its verdict
        # (votes cast plus assignments already out), so problems fill up one after another, and
        # because people take turns, each problem gets a different group of voters.
        progress = True
        while progress:
            progress = False
            for person in order:
                st = state[person["id"]]
                if st["have"] >= st["n"]:
                    continue
                best = None
                for pid, v in need.items():
                    if v["room"] <= 0 or pid in st["seen"] or v["row"]["owner_id"] == person["id"]:
                        continue
                    key = (-(v["row"]["votes_needed"] - v["room"]), pid)
                    if best is None or key < best[0]:
                        best = (key, pid, v)
                if best is None:
                    continue
                _, pid, v = best
                keys = [o["key"] for o in json.loads(v["row"]["options"])]
                random.Random("%s-%s" % (person["id"], pid)).shuffle(keys)
                conn.execute("INSERT INTO assignments(person_id, problem_id, day, position, order_json) VALUES (?,?,?,?,?)",
                             (person["id"], pid, day, st["have"], json.dumps(keys)))
                v["room"] -= 1
                st["have"] += 1
                st["seen"].add(pid)
                stats["assigned"] += 1
                progress = True
        stats["short"] = sum(max(0, st["n"] - st["have"]) for st in state.values())
    return stats


def todays(conn, person_id, day):
    """The person's assignments for the day with their problems, in order."""
    return conn.execute(
        "SELECT a.id AS assignment_id, a.status AS a_status, a.order_json, a.position, p.* FROM assignments a "
        "JOIN problems p ON p.id=a.problem_id WHERE a.person_id=? AND a.day=? ORDER BY a.position, a.id",
        (person_id, day)).fetchall()
