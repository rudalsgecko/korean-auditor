#!/usr/bin/env python3
"""Scripted votes for testing: answer today's assignments through the web API.

    python tools/sim_votes.py --tokens-file data-itest/tokens.json --branch pr/change --symptom light-verb --side keep

For problems in the named cell every voter picks `--side` (keep: the original, fix: option A).
Other problems get `--others` (default skip). The page does not say which option is the
original, so this tool looks the order up in the database; a person cannot.
"""
import argparse
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kdbsrv import config, db  # noqa: E402


def post(url, payload):
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tokens-file", required=True, help="JSON {name: token}")
    ap.add_argument("--base", default="http://127.0.0.1:8765")
    ap.add_argument("--branch", default=None)
    ap.add_argument("--symptom", default=None)
    ap.add_argument("--side", choices=["keep", "fix"], default="keep")
    ap.add_argument("--others", choices=["skip", "keep", "fix"], default="skip")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    cfg = config.load()
    conn = db.connect(config.db_path(cfg))
    with open(a.tokens_file, encoding="utf-8") as f:
        tokens = json.load(f)
    counts = {"cell": 0, "others": 0}
    for name, token in tokens.items():
        person = db.person_by_token(conn, token)
        if not person:
            print("unknown token for", name)
            continue
        rows = conn.execute(
            "SELECT a.id, a.order_json, p.branch, p.symptom, p.kind FROM assignments a JOIN problems p ON p.id=a.problem_id "
            "WHERE a.person_id=? AND a.status='assigned' ORDER BY a.position", (person["id"],)).fetchall()
        for r in rows:
            in_cell = r["kind"] == "evidence" and (a.branch is None or r["branch"] == a.branch) and (
                a.symptom is None or r["symptom"] == a.symptom)
            side = a.side if in_cell else a.others
            order = json.loads(r["order_json"])
            pick = "skip" if side == "skip" else order.index("orig" if side == "keep" else "a")
            post("%s/p/%s/vote" % (a.base, token), {"assignment_id": r["id"], "pick": pick})
            counts["cell" if in_cell else "others"] += 1
    print(json.dumps(counts))


if __name__ == "__main__":
    main()
