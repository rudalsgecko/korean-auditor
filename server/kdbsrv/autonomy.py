"""Gradual automation, per kind of proposal (가지 예외, 새 처방, 문구 수정).

    level 0   every proposal waits for the approvers
    level 1   reached when at least 90% of the kind's last 20 reviewed proposals were approved
              without anyone editing them; from then on a strong proposal (12+ problems and
              theta >= 0.85 or <= 0.15) is merged as soon as its pull request exists, labelled
              `auto`, with no review request, and only listed in the daily summary

When the approvers ask to undo an auto-merged prescription, the kind drops to level 0, stays
there for 30 days, and must earn level 1 again with reviews made after the drop.
"""
import datetime

from . import db

KINDS = ("exception", "new", "wording")
REVIEWED = ("merged", "rejected", "expired", "closed")


def _row(conn, kind):
    return conn.execute("SELECT * FROM autonomy WHERE kind=?", (kind,)).fetchone()


def held(row, now):
    return bool(row and row["hold_until"] and db.parse_stamp(row["hold_until"]) > now)


def level(conn, kind, now=None):
    now = now or datetime.datetime.now()
    row = _row(conn, kind)
    return 0 if (not row or held(row, now)) else row["level"]


def record(conn, kind, since=None):
    """The kind's reviewed proposals that came from votes, newest first: rows with state, edited."""
    sql = ("SELECT state, edited FROM proposals WHERE kind=? AND source='votes' AND pr_number IS NOT NULL "
           "AND state IN (%s)" % ",".join("?" * len(REVIEWED)))
    args = [kind] + list(REVIEWED)
    if since:
        sql += " AND resolved_at>=?"
        args.append(since)
    return conn.execute(sql + " ORDER BY resolved_at DESC, id DESC", args).fetchall()


def clean(rows):
    return sum(1 for r in rows if r["state"] == "merged" and not r["edited"])


def refresh(conn, cfg, now=None):
    """Promote kinds whose record allows it. Returns {kind: level in force}."""
    now = now or datetime.datetime.now()
    au = cfg["autonomy"]
    out = {}
    for kind in KINDS:
        row = _row(conn, kind)
        lvl = row["level"] if row else 0
        if lvl == 0 and not held(row, now):
            last = record(conn, kind, row["since"] if row else None)[:au["window"]]
            if len(last) >= au["window"] and clean(last) >= au["promote_ratio"] * au["window"]:
                lvl = 1
        conn.execute("INSERT INTO autonomy(kind, level, updated_at) VALUES (?,?,?) "
                     "ON CONFLICT(kind) DO UPDATE SET level=excluded.level, updated_at=excluded.updated_at",
                     (kind, lvl, db.stamp(now)))
        out[kind] = 0 if held(row, now) else lvl
    return out


def is_strong(cfg, n, theta):
    au = cfg["autonomy"]
    return theta is not None and n >= au["strong_problems"] and (theta >= au["strong_fix"] or theta <= au["strong_keep"])


def may_auto_merge(conn, cfg, proposal, now=None):
    return (proposal["source"] == "votes" and proposal["kind"] in KINDS and level(conn, proposal["kind"], now) >= 1
            and is_strong(cfg, proposal["n"], proposal["theta"]))


def demote(conn, cfg, kind, now=None):
    """Back to level 0, held there for the configured days; earlier reviews no longer count."""
    now = now or datetime.datetime.now()
    until = db.stamp(now + datetime.timedelta(days=cfg["autonomy"]["demote_days"]))
    conn.execute("INSERT INTO autonomy(kind, level, hold_until, since, updated_at) VALUES (?,0,?,?,?) "
                 "ON CONFLICT(kind) DO UPDATE SET level=0, hold_until=excluded.hold_until, since=excluded.since, "
                 "updated_at=excluded.updated_at", (kind, until, db.stamp(now), db.stamp(now)))
    return until


def summary(conn, cfg, now=None):
    now = now or datetime.datetime.now()
    out = []
    for kind in KINDS:
        row = _row(conn, kind)
        last = record(conn, kind, row["since"] if row else None)[:cfg["autonomy"]["window"]]
        out.append({"kind": kind, "level": level(conn, kind, now),
                    "hold_until": row["hold_until"] if held(row, now) else None,
                    "reviewed": len(last), "clean": clean(last), "window": cfg["autonomy"]["window"]})
    return out
