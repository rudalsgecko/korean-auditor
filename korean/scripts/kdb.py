#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kdb.py: client for the Korean guideline tree (standard library only).

The guidelines live in a git repository as a tree of prescription files. A server
compiles them into one file, guidelines.json, on the `dist` branch. This script
fetches that file, works out which branch of the tree a piece of text belongs to,
and prints the prescriptions that apply there.

    kdb.py show --doctype pr [--heading "변경 사항" ...] [--json] [--refresh]
    kdb.py resolve --doctype pr [--heading ...]
    kdb.py status
    kdb.py fetch
    kdb.py submit-feedback FILE|-      (JSON: doctype, heading, original, corrected, final, choice, reason)

Fetching: `git fetch` with a 15 second limit (config.json: fetch_timeout), skipped when
the last fetch is younger than 10 minutes. If it fails the cached copy is used, and with
no cache the seed file shipped next to this script.

The branch functions here (resolve_doctype, resolve_branch, effective, detect) are
also imported by the server, so a problem is labelled with the same branch the
agent would pick for it.
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

VERSION = "0.1.0"
SCHEMA = 1
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
# Seconds. A fetch from a private repository takes 4-5 s on Windows, most of it the credential
# manager starting up, so a 5 s limit would fall back to the cache most of the time.
FETCH_TIMEOUT = 15
FETCH_TTL = 600  # seconds
FAIL_TTL = 60  # after a failed fetch, do not try again for this long
HEADING_SEP = " > "
HANGUL = re.compile(r"[가-힣]")


# ----------------------------------------------------------------- paths, config

def home():
    return os.environ.get("HUMANIZER_KO_HOME") or os.path.join(os.path.expanduser("~"), ".humanizer-ko")


def cache_dir():
    return os.path.join(home(), "cache")


def seed_path():
    return os.path.join(os.path.dirname(SCRIPT_DIR), "seed-guidelines.json")


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def load_config():
    return read_json(os.path.join(home(), "config.json"), {}) or {}


# ----------------------------------------------------------------- processes

def run(cmd, timeout, cwd=None, env=None, stdin=None):
    """Run a command without a console window. Returns (returncode, stdout, stderr);
    the return code is None when the time limit was hit (the whole process tree is killed)."""
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    try:
        p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL, **kwargs)
    except OSError as e:
        return 127, b"", str(e).encode("utf-8", "replace")
    try:
        out, err = p.communicate(stdin, timeout=timeout)
        return p.returncode, out, err
    except subprocess.TimeoutExpired:
        kill_tree(p)
        try:
            out, err = p.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            out, err = b"", b""
        return None, out, err


def kill_tree(p):
    if os.name == "nt":
        subprocess.call(["taskkill", "/T", "/F", "/PID", str(p.pid)], stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, creationflags=0x08000000)
    else:
        import signal
        try:
            os.killpg(os.getpgid(p.pid), signal.SIGKILL)
        except OSError:
            p.kill()


def git_env():
    env = dict(os.environ)
    env.update({"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "LC_ALL": "C"})
    return env


# ----------------------------------------------------------------- guidelines: fetch, load

def valid_guidelines(g):
    return (isinstance(g, dict) and g.get("schema") == SCHEMA and isinstance(g.get("nodes"), dict)
            and "" in g["nodes"] and isinstance(g.get("symptoms"), dict) and isinstance(g.get("words"), list))


def fetch(cfg=None, force=False):
    """Bring cache/guidelines.json up to date. Returns 'fetched', 'fresh', 'no-remote' or 'failed: why'."""
    cfg = load_config() if cfg is None else cfg
    url = cfg.get("guidelines")
    if not url:
        return "no-remote"
    cdir = cache_dir()
    meta_path = os.path.join(cdir, "meta.json")
    meta = read_json(meta_path, {}) or {}
    now = time.time()
    if not force:
        if meta.get("url") == url and now - meta.get("fetched_at", 0) < cfg.get("fetch_ttl", FETCH_TTL) and os.path.exists(
                os.path.join(cdir, "guidelines.json")):
            return "fresh"
        if meta.get("failed_url") == url and now - meta.get("failed_at", 0) < FAIL_TTL:
            return "failed: " + meta.get("error", "recent failure")
    repo = os.path.join(cdir, "repo")
    branch = cfg.get("branch", "dist")
    timeout = cfg.get("fetch_timeout", FETCH_TIMEOUT)
    env = git_env()

    def fail(why):
        meta.update({"failed_url": url, "failed_at": now, "error": why})  # 'url' stays: where the cache came from
        write_json(meta_path, meta)
        return "failed: " + why

    if not os.path.isdir(os.path.join(repo, "objects")):
        os.makedirs(repo, exist_ok=True)
        rc, _, err = run(["git", "init", "--quiet", "--bare", repo], 10, env=env)
        if rc != 0:
            return fail("git init: " + _short(err))
    rc, _, err = run(["git", "-C", repo, "fetch", "--quiet", "--no-tags", "--depth", "1", url,
                      "+refs/heads/%s:refs/kdb/%s" % (branch, branch)], timeout, env=env)
    if rc is None:
        return fail("git fetch: no answer in %ss" % timeout)
    if rc != 0:
        return fail("git fetch: " + _short(err))
    rc, out, err = run(["git", "-C", repo, "show", "refs/kdb/%s:guidelines.json" % branch], 10, env=env)
    if rc != 0:
        return fail("no guidelines.json on %s: %s" % (branch, _short(err)))
    try:
        g = json.loads(out.decode("utf-8-sig"))
    except ValueError as e:
        return fail("guidelines.json is not JSON: %s" % e)
    if not valid_guidelines(g):
        return fail("guidelines.json has an unknown schema (update the scripts)")
    rc, out, _ = run(["git", "-C", repo, "rev-parse", "refs/kdb/%s" % branch], 10, env=env)
    write_json(os.path.join(cdir, "guidelines.json"), g)
    write_json(meta_path, {"url": url, "branch": branch, "fetched_at": now,
                           "commit": out.decode("ascii", "replace").strip() if rc == 0 else ""})
    return "fetched"


def _short(b):
    text = (b or b"").decode("utf-8", "replace").strip().splitlines()
    return text[-1][:200] if text else "unknown error"


def load_guidelines(cfg=None, do_fetch=False, force=False):
    """Return (guidelines, info). info: source 'remote' (fetched within the TTL), 'cache' or 'seed'."""
    cfg = load_config() if cfg is None else cfg
    result = fetch(cfg, force) if do_fetch else "skipped"
    cdir = cache_dir()
    g = read_json(os.path.join(cdir, "guidelines.json"))
    meta = read_json(os.path.join(cdir, "meta.json"), {}) or {}
    if valid_guidelines(g):
        if result in ("fetched", "fresh"):
            source = "remote"
        elif result == "skipped" and time.time() - meta.get("fetched_at", 0) < cfg.get("fetch_ttl", FETCH_TTL):
            source = "remote"
        else:
            source = "cache"
        return g, {"source": source, "fetch": result, "commit": meta.get("commit", ""),
                   "fetched_at": meta.get("fetched_at", 0), "main_commit": g.get("source_commit", "")}
    g = read_json(seed_path())
    if not valid_guidelines(g):
        sys.exit("kdb: no usable guidelines (cache is empty and %s is missing or broken)" % seed_path())
    return g, {"source": "seed", "fetch": result, "commit": "", "fetched_at": 0,
               "main_commit": g.get("source_commit", "")}


# ----------------------------------------------------------------- branch resolution

def norm(s):
    s = re.sub(r"[`*_#>\[\](){}:.,;!?/\\|\"'~-]+", " ", s or "").lower()
    return re.sub(r"\s+", " ", s).strip()


def keyword_hit(keyword, text):
    """Length of the keyword if it occurs in the normalized text, else 0. An ASCII keyword must
    stand as a whole word ('test' does not match 'latest'); a Korean one may be part of a word."""
    kw = norm(keyword)
    if not kw:
        return 0
    if HANGUL.search(kw):
        return len(kw) if kw in text else 0
    return len(kw) if re.search(r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])", text) else 0


def split_headings(heading):
    """A heading trail 'A > B > C' or a list, returned nearest first."""
    if not heading:
        return []
    parts = heading if isinstance(heading, (list, tuple)) else str(heading).split(HEADING_SEP)
    return [p.strip() for p in reversed(list(parts)) if p and p.strip()]


def resolve_doctype(g, value):
    """Map a slug, a Korean name or a free hint (file name, title) to a document type slug, or ''."""
    if not value:
        return ""
    branches = (g["nodes"].get("") or {}).get("branches", [])
    raw = str(value).strip().lower()
    for b in branches:
        if raw == b["slug"]:
            return b["slug"]
    text = norm(value)
    for b in branches:
        if text == norm(b.get("name", "")):
            return b["slug"]
    best, best_len = "", 0
    for b in branches:
        for kw in [b.get("name", "")] + list(b.get("keywords", [])):
            n = keyword_hit(kw, text)
            if n > best_len:
                best, best_len = b["slug"], n
    return best


def route_doctype(g, route, hint=""):
    """Document type from the collection route: 'pr', 'commit', 'answer', or 'doc' refined by the hint."""
    if route == "doc":
        return resolve_doctype(g, hint) or "doc"
    return resolve_doctype(g, route) or route


def _pick_child(node, headings, text):
    branches = node.get("branches") or []
    by = node.get("by", "heading")
    if by == "heading":
        for h in headings:  # nearest heading first; stop at the first one that names a branch
            hn = norm(h)
            best, best_len = "", 0
            for b in branches:
                for kw in b.get("keywords", []):
                    n = keyword_hit(kw, hn)
                    if n > best_len:
                        best, best_len = b["slug"], n
            if best:
                return best
        return ""
    if by == "text":
        for b in branches:
            for kw in b.get("keywords", []):
                try:
                    if re.search(kw, text or ""):
                        return b["slug"]
                except re.error:
                    continue
    return ""


def resolve_branch(g, doctype, heading="", text=""):
    """Path of the deepest node that applies, e.g. 'pr/change'. Unknown levels stop the descent:
    an unknown heading gives 'pr', an unknown document type gives '' (the root)."""
    nodes = g["nodes"]
    path = resolve_doctype(g, doctype)
    if path not in nodes:
        return ""
    headings = split_headings(heading)
    while True:
        child = _pick_child(nodes[path], headings, text)
        nxt = path + "/" + child if child else ""
        if not child or nxt not in nodes:
            return path
        path = nxt


def path_chain(path):
    """'' , 'pr', 'pr/change' for 'pr/change'."""
    chain, cur = [""], ""
    for part in [p for p in path.split("/") if p]:
        cur = cur + "/" + part if cur else part
        chain.append(cur)
    return chain


def parent_path(path):
    return path.rsplit("/", 1)[0] if "/" in path else ""


def path_names(g, path):
    return [g["nodes"].get(p, {}).get("name", p) for p in path_chain(path)[1:]]


def effective(g, path):
    """Prescriptions in force at `path`: every node from the root down, a deeper one replacing
    the same symptom. Each gets 'origin' (the node that set it) and 'id' (origin/symptom)."""
    rx = {}
    for p in path_chain(path):
        for sym, body in (g["nodes"].get(p, {}).get("rx") or {}).items():
            item = dict(body)
            item["origin"] = p
            item["id"] = p + "/" + sym if p else sym
            rx[sym] = item
    return rx


def guards(g):
    return (g["nodes"].get("") or {}).get("guards", {})


# ----------------------------------------------------------------- detection

_RX_CACHE = {}


def rx_compile(pattern):
    r = _RX_CACHE.get(pattern)
    if r is None:
        r = _RX_CACHE[pattern] = re.compile(pattern, re.M)
    return r


def detect(symptom, text):
    """Matches of a symptom's regexes in text: [(start, end, matched text, hint)]."""
    out = []
    for d in symptom.get("detect", []):
        for m in rx_compile(d["re"]).finditer(text):
            out.append((m.start(), m.end(), m.group(0), d.get("hint", "")))
    return out


def split_sentences(text):
    """Split prose into sentences at . ! ? followed by whitespace, and at line ends."""
    out = []
    for line in re.split(r"\n+", text or ""):
        for s in re.split(r"(?<=[.!?])\s+", line.strip()):
            if s.strip():
                out.append(s.strip())
    return out


def is_long(symptom, sentence):
    n = symptom.get("max_len")
    return bool(n and len(sentence) > n and HANGUL.search(sentence))


def has_symptom(g, sym, text):
    """True when the symptom shows in the text: a regex match, or for length symptoms a long sentence."""
    s = g["symptoms"].get(sym)
    if not s:
        return False
    if detect(s, text):
        return True
    return any(is_long(s, x) for x in split_sentences(text))


# ----------------------------------------------------------------- personal rules

DETECT_LINE = re.compile(r"^\s*-\s*탐지:\s*`([^`]+)`")


def personal_rules_path(cfg):
    p = cfg.get("personal_rules")
    return os.path.expanduser(p) if p else ""


def load_personal(path):
    """Read a learned-rules.md file. Returns (rule text without comments, [(regex, title)], [problems])."""
    if not path or not os.path.exists(path):
        return "", [], []
    body, rules, bad = [], [], []
    title, in_comment, in_rules = "", False, False
    with open(path, encoding="utf-8-sig") as f:
        for no, line in enumerate(f.read().splitlines(), 1):
            if "<!--" in line:
                in_comment = True
            if in_comment:
                in_comment = "-->" not in line
                continue
            if line.startswith("## "):
                in_rules = line[3:].strip().startswith("규칙")
                continue
            if line.startswith("### "):
                title = line[4:].strip()
            if in_rules and line.strip() and "아직 없음" not in line:
                body.append(line)
            m = DETECT_LINE.match(line)
            if m:
                try:
                    rules.append((re.compile(m.group(1)), title))
                except re.error as e:
                    bad.append("%s line %d: bad regex %r (%s)" % (os.path.basename(path), no, m.group(1), e))
    return "\n".join(body).strip(), rules, bad


# ----------------------------------------------------------------- show

def _stamp(ts):
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else "-"


SOURCE_NAMES = {"remote": "원격", "cache": "캐시", "seed": "시드"}


def _rx_line(g, item):
    name = g["symptoms"].get(item["id"].rsplit("/", 1)[-1], {}).get("name", "")
    line = "- %s [%s] %s: %s" % (item["id"], item.get("action", "?"), name, item.get("method", ""))
    if item.get("as_is"):
        line += "\n    AS-IS: %s" % item["as_is"]
    if item.get("to_be"):
        line += "\n    TO-BE: %s" % item["to_be"]
    return line


def build_show(g, info, doctype, headings, cfg):
    """Structured answer for `show`; print_show turns it into text."""
    slug = resolve_doctype(g, doctype)
    base = slug if slug in g["nodes"] else ""
    resolved = []
    for h in headings:
        p = resolve_branch(g, doctype, h)
        resolved.append({"heading": h, "branch": p, "names": path_names(g, p), "known": p != base})
    base_rx = effective(g, base)
    deeper = {}
    for r in resolved:
        if r["branch"] != base and r["branch"] not in deeper:
            eff = effective(g, r["branch"])
            deeper[r["branch"]] = [v for v in eff.values() if len(v["origin"]) > len(base)]
    text, _, bad = load_personal(personal_rules_path(cfg))
    node = g["nodes"].get(base, {})
    return {
        "guidelines": dict(info, words=len(g["words"]), symptoms=len(g["symptoms"]),
                           prescriptions=sum(len(n.get("rx") or {}) for n in g["nodes"].values())),
        "doctype": slug, "doctype_given": doctype or "", "base": base, "base_names": path_names(g, base),
        "roles": [{"slug": b["slug"], "name": b.get("name", ""), "keywords": b.get("keywords", [])}
                  for b in node.get("branches", [])] if base else [],
        "headings": resolved,
        "guards": [dict(v, id=k) for k, v in guards(g).items()],
        "rx": sorted(base_rx.values(), key=lambda v: v["id"]),
        "deeper": {k: sorted(v, key=lambda x: x["id"]) for k, v in deeper.items()},
        "symptoms": {k: {"name": v.get("name", ""), "desc": v.get("desc", "")} for k, v in g["symptoms"].items()},
        "personal": {"path": personal_rules_path(cfg), "text": text, "problems": bad},
    }


def print_show(d, g):
    gi = d["guidelines"]
    out = []
    head = "[지침] %s" % SOURCE_NAMES.get(gi["source"], gi["source"])
    if gi.get("commit"):
        head += " %s (%s 받음)" % (gi["commit"][:7], _stamp(gi["fetched_at"]))
    head += " | 금지어 %d, 증상 %d, 처방 %d" % (gi["words"], gi["symptoms"], gi["prescriptions"])
    if gi["fetch"].startswith("failed"):
        head += "\n[알림] 지침 저장소에서 받지 못해 %s를 씁니다 (%s)" % (
            "캐시" if gi["source"] == "cache" else "시드", gi["fetch"][8:])
    out.append(head)
    if d["doctype"]:
        out.append("[문서 유형] %s (%s)" % (d["doctype"], " > ".join(d["base_names"])))
    else:
        out.append("[문서 유형] 모름%s: 뿌리 처방만 적용" % (" ('%s')" % d["doctype_given"] if d["doctype_given"] else ""))
    for r in d["headings"]:
        if r["known"]:
            out.append("[단락] 제목 \"%s\" -> %s (%s)" % (r["heading"], r["branch"], " > ".join(r["names"])))
        else:
            out.append("[단락] 제목 \"%s\" -> 모름: %s 처방을 적용" % (r["heading"], d["base"] or "뿌리"))
    if d["personal"]["text"]:
        out.append("\n## 개인 규칙 (가장 우선): %s\n%s" % (d["personal"]["path"], d["personal"]["text"]))
    for p in d["personal"]["problems"]:
        out.append("[알림] " + p)
    out.append("\n## 지킬 것 (잠금: 어떤 가지도, 어떤 처방도 덮지 못함)")
    for gd in d["guards"]:
        line = "- %s %s: %s" % (gd["id"], gd.get("name", ""), gd.get("method", ""))
        for ex in gd.get("examples", []):
            line += "\n    예: %s" % ex
        out.append(line)
    out.append("\n## 처방: %s" % (d["base"] or "뿌리"))
    out.append("각 줄은 '처방 ID [고침|그대로] 증상 이름: 방법'. '그대로'는 그 증상을 고치지 말라는 뜻.")
    for item in d["rx"]:
        out.append(_rx_line(g, item))
    for branch, items in d["deeper"].items():
        out.append("\n## 처방: %s 단락에서 달라지는 것" % branch)
        for item in items:
            out.append(_rx_line(g, item))
        if not items:
            out.append("(없음: 위 처방 그대로)")
    out.append("\n금지어 %d개와 증상 정규식은 ko_lint.py가 검사한다." % gi["words"])
    print("\n".join(out))


def cmd_show(a):
    cfg = load_config()
    g, info = load_guidelines(cfg, do_fetch=True, force=a.refresh)
    d = build_show(g, info, a.doctype, a.heading or [], cfg)
    if a.json:
        print(json.dumps(d, ensure_ascii=False, indent=1))
    else:
        print_show(d, g)


def cmd_resolve(a):
    g, _ = load_guidelines(do_fetch=False)
    for h in (a.heading or [""]):
        p = resolve_branch(g, a.doctype, h)
        print("%s\t%s" % (p or "(뿌리)", " > ".join(path_names(g, p))))


def cmd_fetch(a):
    result = fetch(force=True)
    print(result)
    sys.exit(0 if result in ("fetched", "fresh") else 1)


def cmd_status(a):
    cfg = load_config()
    g, info = load_guidelines(cfg, do_fetch=False)
    token = cfg.get("token", "")
    print("humanizer-ko %s" % VERSION)
    print("폴더: %s" % home())
    print("지침 저장소: %s (브랜치 %s)" % (cfg.get("guidelines") or "설정 없음", cfg.get("branch", "dist")))
    print("지침: %s, 커밋 %s, 받은 시각 %s" % (SOURCE_NAMES[info["source"]], info["commit"][:7] or "-",
                                         _stamp(info["fetched_at"])))
    meta = read_json(os.path.join(cache_dir(), "meta.json"), {}) or {}
    if meta.get("error") and meta.get("failed_at", 0) > meta.get("fetched_at", 0):
        print("마지막 받기 실패: %s (%s)" % (meta["error"], _stamp(meta["failed_at"])))
    print("금지어 %d, 증상 %d, 가지 %d, 처방 %d" % (
        len(g["words"]), len(g["symptoms"]), len(g["nodes"]),
        sum(len(n.get("rx") or {}) for n in g["nodes"].values())))
    print("서버: %s, 토큰: %s" % (cfg.get("server") or "설정 없음", (token[:4] + "..." if token else "없음")))
    hv = cfg.get("harvest") or {}
    state = read_json(os.path.join(home(), "harvest-state.json"), {}) or {}
    print("수집: %s%s, 마지막 실행 %s, 지금까지 보낸 발췌 %d개" % (
        "켜짐" if hv.get("enabled") else "꺼짐", " (보내지 않고 기록만)" if hv.get("dry_run") else "",
        state.get("last_run", "-"), state.get("sent_total", 0)))
    pr = personal_rules_path(cfg)
    if pr:
        print("개인 규칙: %s%s" % (pr, "" if os.path.exists(pr) else " (파일 없음)"))


# ----------------------------------------------------------------- server calls

def post_json(cfg, route, payload, timeout=15):
    """POST to the collection server with the personal token. Returns (ok, answer or error text)."""
    server, token = cfg.get("server"), cfg.get("token")
    if not server or not token:
        return False, "no server or token in config.json"
    req = urllib.request.Request(server.rstrip("/") + route, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json; charset=utf-8",
                                          "Authorization": "Bearer " + token}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return True, json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        return False, "HTTP %s: %s" % (e.code, e.read().decode("utf-8", "replace")[:300])
    except (urllib.error.URLError, OSError, ValueError) as e:
        return False, str(e)


def cmd_submit_feedback(a):
    raw = sys.stdin.buffer.read().decode("utf-8-sig") if a.file == "-" else open(a.file, encoding="utf-8-sig").read()
    case = json.loads(raw)
    for key in ("original", "final"):
        if not str(case.get(key, "")).strip():
            sys.exit("submit-feedback: '%s' is required" % key)
    cfg = load_config()
    ok, ans = post_json(cfg, "/api/v1/feedback", case)
    if ok:
        print("서버에 보냈습니다: %s" % json.dumps(ans, ensure_ascii=False))
        return
    outbox = os.path.join(home(), "outbox")
    path = os.path.join(outbox, "feedback-%d.json" % int(time.time() * 1000))
    write_json(path, case)
    print("서버에 보내지 못해 %s에 두었습니다 (%s). 다음 자정 작업이 다시 보냅니다." % (path, ans))


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("show", help="fetch the guidelines and print the prescriptions for a document type")
    p.add_argument("--doctype", default="", help="slug or name: pr, commit, design, review, defect, test, weekly, ...")
    p.add_argument("--heading", action="append", help="a section heading of the text; repeat for each section")
    p.add_argument("--json", action="store_true")
    p.add_argument("--refresh", action="store_true", help="fetch even if the last fetch is recent")
    p.set_defaults(fn=cmd_show)
    p = sub.add_parser("resolve", help="print the branch for a document type and heading")
    p.add_argument("--doctype", default="")
    p.add_argument("--heading", action="append")
    p.set_defaults(fn=cmd_resolve)
    p = sub.add_parser("fetch", help="fetch the guidelines now")
    p.set_defaults(fn=cmd_fetch)
    p = sub.add_parser("status", help="show configuration and cache state")
    p.set_defaults(fn=cmd_status)
    p = sub.add_parser("submit-feedback", help="send a feedback case (JSON file or - for stdin) to the server")
    p.add_argument("file")
    p.set_defaults(fn=cmd_submit_feedback)
    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
