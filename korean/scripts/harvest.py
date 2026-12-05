#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""harvest.py: nightly collection of Korean text the coding agent wrote on this PC (standard library only).

Runs only on PCs whose owner agreed (config.json: harvest.enabled). It reads the Claude Code
transcripts under ~/.claude/projects written since the last run, cuts short excerpts out of
what the agent wrote, removes secrets, and sends at most 30 a day to the collection server,
where they become the next morning's voting problems.

    harvest.py                  the scheduled run
    harvest.py --dry-run        send nothing, record nothing; print counts and examples
    harvest.py --show 10        with --dry-run: how many examples to print (default 5)
    harvest.py --projects DIR   read transcripts from DIR instead of ~/.claude/projects

Taken:     assistant text, the body of `gh pr create` and `git commit -m`, and .md files the
           agent wrote (Write and Edit input), from interactive sessions (entrypoint 'cli').
Not taken: what the person typed, thinking blocks, subagent transcripts, headless runs
           (claude -p), sessions run as korean-auditor or korean-editor, and any session whose
           working folder matches harvest.exclude_cwd.

What was sent is kept in ~/.humanizer-ko/sent/<date>.jsonl and listed on the personal page,
where each excerpt can be deleted.
"""
import argparse
import datetime
import glob
import hashlib
import json
import os
import random
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kdb  # noqa: E402
import ko_lint  # noqa: E402

MAX_PER_DAY = 30
CLEAN_SHARE = 0.2  # share of excerpts with no finding, mixed in so problems are not all tics
MIN_CHARS, MAX_CHARS = 12, 600
MIN_HANGUL = 0.30
MAX_SENTENCES = 4
FIRST_RUN_HOURS = 24
SKIP_AGENTS = ("korean-auditor", "korean-editor")
KEEP_HASHES = 5000
MD_FILE = re.compile(r"\.(md|mdx|markdown)$", re.I)

# ----------------------------------------------------------------- secrets

SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bglpat-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}"),
    re.compile(r"(?i)\b(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|비밀번호|암호|패스워드)\b\s*[:=]\s*[\"']?[^\s\"',;]{4,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{16,}"),
    re.compile(r"://[^/\s:@]+:[^/\s:@]+@"),  # credentials inside a URL
]
# Opaque strings: a key or hash more often than a word. A run of 24+ letters and digits with at
# least three of each (hex digests, API keys), or 40+ base64 characters mixing cases and digits.
OPAQUE = re.compile(r"(?<![A-Za-z0-9])(?=(?:[A-Za-z]*[0-9]){3})(?=(?:[0-9]*[A-Za-z]){3})[A-Za-z0-9]{24,}(?![A-Za-z0-9])"
                    r"|(?<![A-Za-z0-9+/])(?=[A-Za-z0-9+/]*[0-9])(?=[A-Za-z0-9+/]*[a-z])(?=[A-Za-z0-9+/]*[A-Z])"
                    r"[A-Za-z0-9+/]{40,}={0,2}")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
URL = re.compile(r"\bhttps?://[^\s)>\]\"'`]+")
USER_PATH = re.compile(r"(?i)\b([A-Z]:[\\/]+Users[\\/]+|/home/|/Users/)([^\\/\s\"'`<>|:*?]+(?: [^\\/\s\"'`<>|:*?]+)?)(?=[\\/])")


def scrub(text, names=()):
    """Replace addresses, paths and names by placeholders. Returns (text, risky): risky means a
    secret was found, and the caller should drop the excerpt rather than send what is left."""
    risky = any(p.search(text) for p in SECRET_PATTERNS) or bool(OPAQUE.search(URL.sub("", text)))
    text = URL.sub("<URL>", text)
    text = EMAIL.sub("<EMAIL>", text)
    text = IPV4.sub("<IP>", text)
    text = USER_PATH.sub(lambda m: m.group(1) + "<USER>", text)
    for name in names:
        if name and len(name) >= 3:
            text = re.sub(re.escape(name), "<USER>", text, flags=re.I)
    return text, risky


def own_names():
    names = set()
    for key in ("USERNAME", "USER", "LOGNAME"):
        if os.environ.get(key):
            names.add(os.environ[key])
    names.add(os.path.basename(os.path.expanduser("~")))
    return sorted(n for n in names if n)


# ----------------------------------------------------------------- transcripts

def body_of_command(command):
    """(route, text) for `gh pr create/edit --body` and `git commit -m`, else None."""
    is_pr = re.search(r"\bgh\s+pr\s+(?:create|edit)\b", command)
    is_commit = re.search(r"\bgit\b[^|;&\n]*\bcommit\b", command)
    if not (is_pr or is_commit):
        return None
    route = "pr" if is_pr else "commit"
    m = re.search(r"<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n(.*?)\n[ \t]*\1\b", command, re.S)  # bash heredoc
    if m:
        return route, m.group(2)
    m = re.search(r"@(['\"])\r?\n(.*?)\r?\n\1@", command, re.S)  # PowerShell here-string
    if m:
        return route, m.group(2)
    flag = r"(?:--body|-b)" if is_pr else r"(?:-m|--message)"
    parts = []
    for m in re.finditer(flag + r"[ =]+(?:\"((?:[^\"\\]|\\.)*)\"|'([^']*)')", command, re.S):
        raw = m.group(1) if m.group(1) is not None else m.group(2)
        parts.append(raw.replace("\\n", "\n").replace('\\"', '"') if m.group(1) is not None else raw)
    return (route, "\n\n".join(parts)) if parts else None


def outputs_of_record(rec):
    """[(route, hint, text)] of one assistant record: what the agent wrote for people to read."""
    out = []
    for block in (rec.get("message") or {}).get("content") or []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            out.append(("answer", "", block.get("text") or ""))
        elif block.get("type") == "tool_use":
            name, inp = block.get("name"), block.get("input") or {}
            if name in ("Write", "Edit") and MD_FILE.search(str(inp.get("file_path", ""))):
                text = inp.get("content") if name == "Write" else inp.get("new_string")
                out.append(("doc", os.path.basename(str(inp["file_path"])), text or ""))
            elif name in ("Bash", "PowerShell"):
                got = body_of_command(str(inp.get("command", "")))
                if got:
                    out.append((got[0], "", got[1]))
    return [(r, h, t) for r, h, t in out if t and kdb.HANGUL.search(t)]


def excluded_cwd(cwd, patterns):
    c = (cwd or "").replace("\\", "/").lower().rstrip("/")
    for p in patterns or []:
        p = str(p).replace("\\", "/").lower().rstrip("/")
        if p and (c == p or c.startswith(p + "/") or ("*" in p and re.fullmatch(re.escape(p).replace(r"\*", ".*"), c))):
            return True
    return False


def read_transcript(path, start, since, exclude, state_entry):
    """Yield (route, hint, text) from one .jsonl file, from byte `start`. Updates state_entry
    with the new offset and whether the session must be skipped for good."""
    try:
        size = os.path.getsize(path)
        if size < start:  # file was rewritten
            start = 0
        with open(path, "rb") as f:
            f.seek(start)
            data = f.read()
    except OSError:
        return
    end = data.rfind(b"\n") + 1  # a half-written last line waits for the next run
    state_entry["offset"] = start + end
    for line in data[:end].splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line.decode("utf-8", "replace"))
        except ValueError:
            continue
        kind = rec.get("type")
        if kind == "agent-setting" and str(rec.get("agentSetting", "")).split(":")[-1] in SKIP_AGENTS:
            state_entry["skip"] = True
        if state_entry.get("skip") or kind != "assistant":
            continue
        if rec.get("entrypoint") != "cli" or rec.get("isSidechain") or rec.get("isApiErrorMessage"):
            continue
        if excluded_cwd(rec.get("cwd"), exclude):
            continue
        if since and str(rec.get("timestamp", "")) < since:
            continue
        for item in outputs_of_record(rec):
            yield item


# ----------------------------------------------------------------- excerpts

def hangul_ratio(text):
    chars = [c for c in text if not c.isspace()]
    return sum(1 for c in chars if "가" <= c <= "힣") / len(chars) if chars else 0.0


def excerpts_of(text, first_heading=""):
    """Cut Markdown into excerpts of one to four sentences (or up to four bullets), each with
    the heading trail above it and the sentence before it. Code blocks and tables are dropped."""
    rows = ko_lint.parse(text.splitlines(), first_heading)
    lines = text.splitlines()
    out, prev = [], ""
    para, para_trail = [], ""
    bullets, bullet_trail = [], ""

    def flush_para():
        nonlocal para, prev
        if para:
            sents = [s for s in re.split(r"(?<=[.!?])\s+", " ".join(para)) if s.strip()]
            for i in range(0, len(sents), MAX_SENTENCES):
                chunk = sents[i:i + MAX_SENTENCES]
                out.append({"heading": para_trail, "prev": prev, "text": " ".join(chunk)})
                prev = chunk[-1]
        para = []

    def flush_bullets():
        nonlocal bullets, prev
        for i in range(0, len(bullets), MAX_SENTENCES):
            chunk = bullets[i:i + MAX_SENTENCES]
            out.append({"heading": bullet_trail, "prev": prev, "text": "\n".join(chunk)})
            prev = chunk[-1].lstrip("-*+ 0123456789.)")
        bullets = []

    for no, kind, _, trail in rows:
        raw = lines[no - 1].rstrip()
        if kind == "text":
            flush_bullets()
            if not para:
                para_trail = trail
            para.append(raw.strip().lstrip("> ").strip())
        elif kind == "bullet":
            flush_para()
            if not bullets:
                bullet_trail = trail
            bullets.append(raw.strip())
        else:
            flush_para()
            flush_bullets()
            if kind == "heading":
                prev = ""
    flush_para()
    flush_bullets()
    return out


def acceptable(text):
    return MIN_CHARS <= len(text) <= MAX_CHARS and hangul_ratio(text) >= MIN_HANGUL


def text_hash(text):
    return hashlib.sha256(re.sub(r"\s+", " ", text).strip().encode("utf-8")).hexdigest()


def collect(items, g, names, seen):
    """Turn (route, hint, text) items into scrubbed, linted excerpts. Returns (excerpts, counts)."""
    counts = {"outputs": 0, "excerpts": 0, "too_short_or_foreign": 0, "secret": 0, "duplicate": 0}
    out, local_seen = [], set()
    for route, hint, text in items:
        counts["outputs"] += 1
        title = ""
        m = re.search(r"^\s*#\s+(.+)$", text, re.M)
        if m:
            title = m.group(1).strip()
        doctype = kdb.route_doctype(g, route, (hint + " " + title).strip())
        for ex in excerpts_of(text):
            counts["excerpts"] += 1
            if not acceptable(ex["text"]):
                counts["too_short_or_foreign"] += 1
                continue
            body, risky = scrub(ex["text"], names)
            prev, risky_prev = scrub(ex["prev"], names)
            heading, _ = scrub(ex["heading"], names)
            if risky:
                counts["secret"] += 1
                continue
            h = text_hash(body)
            if h in seen or h in local_seen:
                counts["duplicate"] += 1
                continue
            local_seen.add(h)
            r = ko_lint.lint(body, g, doctype, heading=heading)
            hits = sorted({i.get("symptom") or i["kind"] for i in r["errors"] + r["warnings"]
                           if i["kind"] in ("symptom", "avoid-word")})
            out.append({"doctype": doctype, "route": route, "heading": heading[:200],
                        "prev": "" if risky_prev else prev[:300], "text": body, "hits": hits, "hash": h})
    return out, counts


def choose(excerpts, limit, rng):
    """Pick up to `limit`: mostly excerpts with findings, spread over the symptoms so one common
    tic does not fill the day, plus a share of clean ones."""
    flagged = [e for e in excerpts if e["hits"]]
    clean = [e for e in excerpts if not e["hits"]]
    rng.shuffle(flagged)
    rng.shuffle(clean)
    n_clean = min(len(clean), int(limit * CLEAN_SHARE))
    n_flagged = min(len(flagged), limit - n_clean)
    by_hit = {}
    for e in flagged:
        by_hit.setdefault(e["hits"][0], []).append(e)
    picked = []
    while len(picked) < n_flagged:
        for key in sorted(by_hit):
            if by_hit[key] and len(picked) < n_flagged:
                picked.append(by_hit[key].pop())
    return picked + clean[:n_clean]


# ----------------------------------------------------------------- run

def log(msg):
    line = "%s %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        d = os.path.join(kdb.home(), "logs")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "harvest.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    if sys.stdout:
        try:
            print(line)
        except (OSError, ValueError):
            pass


def flush_outbox(cfg):
    sent = 0
    for path in sorted(glob.glob(os.path.join(kdb.home(), "outbox", "feedback-*.json"))):
        case = kdb.read_json(path)
        if case is None:
            continue
        ok, _ = kdb.post_json(cfg, "/api/v1/feedback", case)
        if not ok:
            break
        os.remove(path)
        sent += 1
    return sent


def run(a):
    cfg = kdb.load_config()
    hv = cfg.get("harvest") or {}
    dry = a.dry_run or bool(hv.get("dry_run"))
    if not hv.get("enabled") and not a.dry_run:
        log("harvest is off in config.json (harvest.enabled); nothing done")
        return 0
    g, _ = kdb.load_guidelines(cfg, do_fetch=True)
    state_path = os.path.join(kdb.home(), "harvest-state.json")
    state = kdb.read_json(state_path, {}) or {}
    files = state.setdefault("files", {})
    seen = set(state.get("hashes", []))
    since = ""
    if not state.get("last_run"):
        since = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=FIRST_RUN_HOURS)).strftime("%Y-%m-%dT%H:%M:%S")
    root = a.projects or os.path.join(os.path.expanduser("~"), ".claude", "projects")
    items, n_files = [], 0
    new_files = {}
    for path in sorted(glob.glob(os.path.join(root, "*", "*.jsonl"))):  # subagents/ lies deeper and is not matched
        key = os.path.relpath(path, root).replace(os.sep, "/")
        entry = dict(files.get(key) or {})
        try:
            if os.path.getsize(path) == entry.get("offset", 0):
                new_files[key] = entry
                continue
            if since and os.path.getmtime(path) < time.time() - FIRST_RUN_HOURS * 3600:
                entry["offset"] = os.path.getsize(path)
                new_files[key] = entry
                continue
        except OSError:
            continue
        n_files += 1
        items.extend(read_transcript(path, entry.get("offset", 0), since, hv.get("exclude_cwd"), entry))
        new_files[key] = entry
    excerpts, counts = collect(items, g, own_names(), seen)
    limit = int(hv.get("max_per_day", MAX_PER_DAY))
    today = datetime.date.today().isoformat()
    picked = choose(excerpts, limit, random.Random(today))
    flagged = sum(1 for e in picked if e["hits"])
    log("read %d transcripts, %d agent outputs, %d excerpts: %d usable (%d secret, %d short or not Korean, %d seen before); "
        "picked %d (%d with findings)" % (n_files, counts["outputs"], counts["excerpts"], len(excerpts), counts["secret"],
                                         counts["too_short_or_foreign"], counts["duplicate"], len(picked), flagged))
    if dry:
        log("dry run: nothing sent, nothing recorded")
        for e in picked[:a.show]:
            print("---- [%s] %s | %s\n     앞 문장: %s\n     %s" % (
                e["doctype"], e["heading"] or "-", ", ".join(e["hits"]) or "깨끗함", e["prev"] or "-",
                e["text"].replace("\n", "\n     ")))
        return 0
    if picked:
        payload = {"client": kdb.VERSION, "day": today, "segments": [
            {k: e[k] for k in ("doctype", "route", "heading", "prev", "text", "hits", "hash")} for e in picked]}
        ok, ans = kdb.post_json(cfg, "/api/v1/segments", payload, timeout=30)
        if not ok:
            log("could not send (%s); the same transcripts are read again next time" % ans)
            return 1
        sent_dir = os.path.join(kdb.home(), "sent")
        os.makedirs(sent_dir, exist_ok=True)
        with open(os.path.join(sent_dir, today + ".jsonl"), "a", encoding="utf-8") as f:
            for e in picked:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
        log("sent %d excerpts: %s" % (len(picked), json.dumps(ans, ensure_ascii=False)))
    state["files"] = new_files
    state["hashes"] = (state.get("hashes", []) + [e["hash"] for e in picked])[-KEEP_HASHES:]
    state["last_run"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    state["sent_total"] = state.get("sent_total", 0) + len(picked)
    kdb.write_json(state_path, state)
    n = flush_outbox(cfg)
    if n:
        log("sent %d waiting feedback cases" % n)
    return 0


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--show", type=int, default=5)
    ap.add_argument("--projects", help="folder of transcripts (default ~/.claude/projects)")
    a = ap.parse_args(argv)
    try:
        return run(a)
    except Exception as e:  # a scheduled run has no console: leave the reason in the log
        log("failed: %s: %s" % (type(e).__name__, e))
        raise


if __name__ == "__main__":
    sys.exit(main())
