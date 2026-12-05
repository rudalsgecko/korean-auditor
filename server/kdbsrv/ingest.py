"""Inbox: accept excerpts and feedback cases from clients, and clean the inbox each morning."""
import hashlib
import json
import re

from . import config, db


def text_hash(text):
    return hashlib.sha256(re.sub(r"\s+", " ", text).strip().encode("utf-8")).hexdigest()


def accept_segments(conn, cfg, person, payload, now=None):
    """Store excerpts sent by a client. Only from people who agreed to collection."""
    if not person["consent_at"]:
        return {"error": "consent required: agree on your personal page first"}, 403
    segs = payload.get("segments") if isinstance(payload, dict) else None
    if not isinstance(segs, list):
        return {"error": "expected {segments: [...]}"}, 400
    limit = cfg["ingest"]["max_segments_per_post"]
    counts = {"accepted": 0, "duplicate": 0, "rejected": 0}
    day = str(payload.get("day") or db.stamp(now)[:10])[:10]
    for s in segs[:limit]:
        text = str((s or {}).get("text") or "").strip()
        if not text or len(text) > cfg["ingest"]["max_chars"]:
            counts["rejected"] += 1
            continue
        cur = conn.execute(
            "INSERT OR IGNORE INTO segments(person_id, source, route, doctype, heading, prev, text, hash, day, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (person["id"], "harvest", str(s.get("route") or "")[:20], str(s.get("doctype") or "")[:40],
             str(s.get("heading") or "")[:200], str(s.get("prev") or "")[:300], text, text_hash(text), day, db.stamp(now)))
        counts["accepted" if cur.rowcount else "duplicate"] += 1
    counts["rejected"] += max(0, len(segs) - limit)
    return counts, 200


def accept_feedback(conn, cfg, person, case, now=None):
    """A feedback case (original, the correction, the wording the person wanted) becomes a
    problem at once: others see the three texts without labels and pick."""
    if not isinstance(case, dict):
        return {"error": "expected a JSON object"}, 400
    original = str(case.get("original") or "").strip()
    final = str(case.get("final") or "").strip()
    corrected = str(case.get("corrected") or "").strip()
    if not original or not final:
        return {"error": "original and final are required"}, 400
    if max(len(original), len(final), len(corrected)) > 4000:
        return {"error": "text too long"}, 400
    kdb, _ = config.client()
    g = current_guidelines(cfg)
    doctype = kdb.resolve_doctype(g, case.get("doctype") or "")
    heading = str(case.get("heading") or "")[:200]
    options = [{"key": "orig", "text": original, "side": "keep"}]
    if corrected and corrected not in (original, final):
        options.append({"key": "a", "text": corrected, "side": "other"})
    if final != original:
        options.append({"key": "b", "text": final, "side": "fix"})
    if len(options) < 2:
        return {"saved": False, "reason": "the wanted text equals the original and no correction was given"}, 200
    h = text_hash("feedback\n" + original + "\n" + final)
    if conn.execute("SELECT 1 FROM segments WHERE hash=?", (h,)).fetchone():
        return {"saved": False, "reason": "duplicate"}, 200
    with db.tx(conn):
        seg = conn.execute(
            "INSERT INTO segments(person_id, source, route, doctype, heading, prev, text, hash, branch, status, reason, day, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (person["id"], "feedback", "feedback", doctype, heading, "", original, h,
             kdb.resolve_branch(g, doctype, heading), "used", str(case.get("reason") or "")[:500],
             db.stamp(now)[:10], db.stamp(now))).lastrowid
        pid = conn.execute(
            "INSERT INTO problems(kind, segment_id, owner_id, doctype, branch, heading, prev, original, options, created_at) "
            "VALUES ('feedback',?,?,?,?,?,?,?,?,?)",
            (seg, person["id"], doctype, kdb.resolve_branch(g, doctype, heading), heading, "", original,
             json.dumps(options, ensure_ascii=False), db.stamp(now))).lastrowid
    return {"saved": True, "problem_id": pid}, 200


_g_cache = {"key": None, "g": None}


def current_guidelines(cfg, repo=None):
    """Compiled guidelines of the guideline repository's main branch; the client's seed file
    when the repository is not set up yet."""
    from . import gitrepo
    kdb, _ = config.client()
    try:
        repo = repo or gitrepo.GuidelinesRepo.from_config(cfg)
        main = repo.main_sha()
        if main:
            if _g_cache["key"] != (repo.path, main):
                g, errs, _ = repo.guidelines()
                if errs:
                    raise RuntimeError("main does not compile: " + "; ".join(errs[:3]))
                _g_cache.update(key=(repo.path, main), g=g)
            return _g_cache["g"]
    except (RuntimeError, OSError):
        pass
    return kdb.read_json(kdb.seed_path())


def clean_inbox(conn, cfg, g, now=None):
    """Daily step 1: filter the inbox, attach the branch, record what the checker finds.
    Filters repeat what the client did, in case an old or altered client sent the text."""
    kdb, ko_lint = config.client()
    import harvest
    counts = {"ready": 0, "rejected": 0}
    rows = conn.execute("SELECT * FROM segments WHERE status='inbox' ORDER BY id").fetchall()
    for s in rows:
        text, risky = harvest.scrub(s["text"])
        prev, prev_risky = harvest.scrub(s["prev"] or "")
        heading, _ = harvest.scrub(s["heading"] or "")
        reason = ""
        if risky:
            reason = "secret"
        elif harvest.hangul_ratio(text) < cfg["ingest"]["min_hangul_ratio"]:
            reason = "not Korean enough"
        elif len(text) < harvest.MIN_CHARS:
            reason = "too short"
        if reason:
            # a rejected text is not kept: only its hash stays, so it is not accepted again
            conn.execute("UPDATE segments SET status='rejected', reason=?, text='', prev='', heading='' WHERE id=?",
                         (reason, s["id"]))
            counts["rejected"] += 1
            continue
        doctype = kdb.resolve_doctype(g, s["doctype"]) or kdb.route_doctype(g, s["route"] or "", "")
        branch = kdb.resolve_branch(g, doctype, heading)
        r = ko_lint.lint(text, g, doctype, heading=heading)
        hits = sorted({i["symptom"] for i in r["warnings"] + r["kept"] if i["kind"] == "symptom"})
        conn.execute("UPDATE segments SET status='ready', text=?, prev=?, heading=?, doctype=?, branch=?, hits=? WHERE id=?",
                     (text, "" if prev_risky else prev, heading, doctype, branch, json.dumps(hits), s["id"]))
        counts["ready"] += 1
    return counts


def delete_segment(conn, person_id, segment_id, now=None):
    """The sender removes an excerpt: the text is erased, and problems made from it that are
    still open are withdrawn. Closed problems keep their verdict but lose the text."""
    s = conn.execute("SELECT * FROM segments WHERE id=? AND person_id=?", (segment_id, person_id)).fetchone()
    if not s:
        return False
    with db.tx(conn):
        conn.execute("UPDATE segments SET status='deleted', text='', prev='', heading='' WHERE id=?", (segment_id,))
        conn.execute("UPDATE assignments SET status='expired' WHERE status='assigned' AND problem_id IN "
                     "(SELECT id FROM problems WHERE segment_id=? AND status='open')", (segment_id,))
        conn.execute("UPDATE problems SET status='void', closed_at=? WHERE segment_id=? AND status='open'",
                     (db.stamp(now), segment_id))
        conn.execute("UPDATE problems SET original='(보낸 사람이 지움)', target='', prev='', heading='', options='[]' "
                     "WHERE segment_id=?", (segment_id,))
    return True
