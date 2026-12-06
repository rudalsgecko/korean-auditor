#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kdb.py: client for the Korean guideline tree (standard library only).

The guidelines are a tree of prescription files in guidelines/, shipped in the same plugin as
this script, so the agent, the scripts and the guidelines always come in one version. tree.py
compiles the tree; this script works out which branch of the tree a piece of text belongs to,
prints the prescriptions that apply there, and files slop reports as GitHub issues so the team
can review them and grow the tree.

    kdb.py show --doctype pr [--heading "변경 사항" ...] [--json]
    kdb.py resolve --doctype pr [--heading ...]
    kdb.py status
    kdb.py ask                          yes at most once a day: offer the user to report a case
    kdb.py issue FILE|- [--dry-run]    (JSON: doctype, heading, original, corrected, final,
                                         choice, reason, symptom, action, method)

Settings, all optional, in ~/.humanizer-ko/config.json:
    personal_rules   path of the user's learned-rules.md; its rules come before the tree
    guidelines_dir   a guideline tree to use instead of the bundled one (while editing the tree)
    issue_repo       owner/name of the repository that receives slop reports
    ask_every_hours  how often `ask` says yes (default 24; 0 = every time, -1 = never)

The branch functions here (resolve_doctype, resolve_branch, effective, detect) decide which
prescriptions apply; tree.py uses detect to check every prescription's AS-IS and TO-BE.
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import tree  # noqa: E402

VERSION = "0.2.0"
SCHEMA = 1
ISSUE_REPO = "rudalsgecko/korean-auditor"
ISSUE_LABEL = "slop"
ISSUE_MARK = "<!-- korean-auditor slop report v1 -->"
FIELD_MAX = 1500  # characters per text field in an issue
HEADING_SEP = " > "
HANGUL = re.compile(r"[가-힣]")


# ----------------------------------------------------------------- paths, config

def home():
    return os.environ.get("HUMANIZER_KO_HOME") or os.path.join(os.path.expanduser("~"), ".humanizer-ko")


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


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


# ----------------------------------------------------------------- guidelines

SOURCE_NAMES = {"plugin": "플러그인", "local": "로컬"}


def valid_guidelines(g):
    return (isinstance(g, dict) and g.get("schema") == SCHEMA and isinstance(g.get("nodes"), dict)
            and "" in g["nodes"] and isinstance(g.get("symptoms"), dict) and isinstance(g.get("words"), list))


def guidelines_dir(cfg):
    p = os.environ.get("KOREAN_AUDITOR_GUIDELINES") or cfg.get("guidelines_dir") or ""
    return os.path.expanduser(p) if p else tree.default_dir()


def load_guidelines(cfg=None):
    """Compile the guideline tree. Returns (guidelines, info); info has source ('plugin' for the
    bundled tree, 'local' for guidelines_dir), version (a hash of the tree) and dir."""
    cfg = load_config() if cfg is None else cfg
    root = guidelines_dir(cfg)
    g, errs = tree.load_dir(root)
    if errs:
        sys.exit("kdb: the guideline tree at %s does not compile:\n  %s" % (root, "\n  ".join(errs[:10])))
    same = os.path.normcase(os.path.abspath(root)) == os.path.normcase(os.path.abspath(tree.default_dir()))
    return g, {"source": "plugin" if same else "local", "version": g.get("source_commit", ""), "dir": root}


def label(info):
    """'플러그인 f58e988': where the guidelines came from and their version, for output headers."""
    return ("%s %s" % (SOURCE_NAMES.get(info.get("source"), info.get("source", "")), info.get("version", ""))).strip()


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


def register_target(g, doctype):
    """The register the document type is written in ('합니다', '해요', '다'), or '' to keep the author's."""
    return g["nodes"].get(resolve_doctype(g, doctype), {}).get("register", "")


def register_line(register):
    return "- 이 문서 유형의 문체: ~%s. ~다와 ~해요 문장은 이 문체로 바꾸고, 개조식(~함, ~음)은 그대로 둔다" % register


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
        "register": node.get("register", "") if base else "",
        "rx": sorted(base_rx.values(), key=lambda v: v["id"]),
        "deeper": {k: sorted(v, key=lambda x: x["id"]) for k, v in deeper.items()},
        "symptoms": {k: {"name": v.get("name", ""), "desc": v.get("desc", "")} for k, v in g["symptoms"].items()},
        "personal": {"path": personal_rules_path(cfg), "text": text, "problems": bad},
    }


def print_show(d, g):
    gi = d["guidelines"]
    out = []
    out.append("[지침] %s | 금지어 %d, 증상 %d, 처방 %d" % (label(gi), gi["words"], gi["symptoms"], gi["prescriptions"]))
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
    if d.get("register"):
        out.append(register_line(d["register"]))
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
    g, info = load_guidelines(cfg)
    d = build_show(g, info, a.doctype, a.heading or [], cfg)
    if a.json:
        print(json.dumps(d, ensure_ascii=False, indent=1))
    else:
        print_show(d, g)


def cmd_resolve(a):
    g, _ = load_guidelines()
    for h in (a.heading or [""]):
        p = resolve_branch(g, a.doctype, h)
        print("%s\t%s" % (p or "(뿌리)", " > ".join(path_names(g, p))))


ASK_EVERY_HOURS = 24


def should_ask(cfg, now=None):
    """True at most once per ask_every_hours (config.json; 0 = every time, a negative number =
    never): whether the agent may end its answer by asking the user to report a slop case.
    A True answer is recorded, so the next one waits for the interval again."""
    every = cfg.get("ask_every_hours", ASK_EVERY_HOURS)
    if not isinstance(every, (int, float)) or every < 0:
        return False
    import time
    now = time.time() if now is None else now
    path = os.path.join(home(), "state.json")
    state = read_json(path, {}) or {}
    last = state.get("asked_at")
    if every and isinstance(last, (int, float)) and now - last < every * 3600:
        return False
    state["asked_at"] = now
    os.makedirs(home(), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(state, f)
    return True


def cmd_ask(a):
    print("yes" if should_ask(load_config()) else "no")


def cmd_status(a):
    cfg = load_config()
    g, info = load_guidelines(cfg)
    print("korean-auditor kdb.py %s" % VERSION)
    print("지침: %s (%s)" % (label(info), info["dir"]))
    print("금지어 %d, 증상 %d, 가지 %d, 처방 %d" % (
        len(g["words"]), len(g["symptoms"]), len(g["nodes"]),
        sum(len(n.get("rx") or {}) for n in g["nodes"].values())))
    print("설정 폴더: %s" % home())
    print("이슈 저장소: %s" % issue_repo(cfg))
    pr = personal_rules_path(cfg)
    print("개인 규칙: %s" % ((pr + ("" if os.path.exists(pr) else " (파일 없음)")) if pr else "설정 없음"))


# ----------------------------------------------------------------- slop reports (GitHub issues)

# A report goes to a shared repository, so anything that looks like a secret stops it, and
# addresses, paths and the user's own names are replaced by placeholders.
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
TEXT_FIELDS = ("original", "corrected", "final", "reason", "method")


def scrub(text, names=()):
    """Replace addresses, paths and names by placeholders. Returns (text, risky): risky means a
    secret was found, and the report must not be sent."""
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


def issue_repo(cfg):
    return os.environ.get("KOREAN_AUDITOR_ISSUE_REPO") or cfg.get("issue_repo") or ISSUE_REPO


def detected(g, doctype, heading, text):
    """['pr/change/purpose-frame [고침]', ...]: the symptoms the checker sees in `text`, with the
    prescription that governs each in the branch the text belongs to."""
    branch = resolve_branch(g, doctype, heading)
    rx = effective(g, branch)
    out = []
    for sym in sorted(g["symptoms"]):
        if has_symptom(g, sym, text):
            item = rx.get(sym)
            out.append("%s [%s]" % (item["id"], item["action"]) if item else "%s [처방 없음]" % sym)
    return branch, out


def _block(text):
    text = (text or "").strip()
    if not text:
        return "_없음_"
    if len(text) > FIELD_MAX:
        text = text[:FIELD_MAX] + " …(줄임)"
    fence = "````" if "```" in text else "```"
    return "%stext\n%s\n%s" % (fence, text, fence)


def build_issue(case, g, info):
    """(title, body, problems) of a slop report. The body uses the same '### ' headings as the
    issue form in .github/ISSUE_TEMPLATE/slop.yml, so reports from people and from the agent
    read the same way."""
    problems = []
    case = dict(case)
    if not str(case.get("original", "")).strip():
        problems.append("'original' is required")
    if not (str(case.get("final", "")).strip() or str(case.get("reason", "")).strip()):
        problems.append("give 'final' (the wording wanted) or 'reason'")
    names = own_names()
    for key in TEXT_FIELDS:
        if case.get(key):
            case[key], risky = scrub(str(case[key]), names)
            if risky:
                problems.append("'%s' looks like it holds a secret; remove it before reporting" % key)
    doctype = resolve_doctype(g, case.get("doctype", "")) or str(case.get("doctype", "")) or "doc"
    heading = str(case.get("heading", "")).strip()
    branch, seen = detected(g, doctype, heading, case.get("original", ""))
    symptom = str(case.get("symptom", "")).strip()
    first_line = re.sub(r"\s+", " ", str(case.get("original", "")).strip())[:40]
    title = "[slop] %s%s: %s" % (doctype, "/" + symptom if symptom else "", first_line)
    proposal = []
    if case.get("action"):
        proposal.append("- 처방: %s" % case["action"])
    if case.get("method"):
        proposal.append("- 방법: %s" % case["method"])
    body = "\n".join([
        ISSUE_MARK,
        "### 문서 유형", "", doctype, "",
        "### 단락 제목", "", heading or "_없음_", "",
        "### 증상", "", symptom or "_모름_", "",
        "### 원문", "", _block(case.get("original")), "",
        "### 에이전트 교정", "", _block(case.get("corrected")), "",
        "### 원하는 문구", "", _block(case.get("final")), "",
        "### 선택", "", str(case.get("choice") or "직접 수정"), "",
        "### 이유", "", str(case.get("reason") or "").strip() or "_없음_", "",
        "### 제안", "", "\n".join(proposal) or "_없음_", "",
        "### 환경", "",
        "- 지침: %s" % label(info),
        "- 가지: %s" % (branch or "뿌리"),
        "- 점검기가 원문에서 찾은 증상: %s" % (", ".join(seen) or "없음"),
        "- 보낸 곳: kdb.py %s" % VERSION,
        "",
    ])
    return title, body, problems


def create_issue(repo, title, body):
    """File the issue with the GitHub CLI and the user's own login. Returns (ok, url or error)."""
    base = ["gh", "issue", "create", "--repo", repo, "--title", title, "--body-file", "-"]
    rc, out, err = run(base + ["--label", ISSUE_LABEL], 60, stdin=body.encode("utf-8"))
    if rc not in (0, None) and b"label" in (err or b"").lower():  # the label does not exist yet
        rc, out, err = run(base, 60, stdin=body.encode("utf-8"))
    if rc == 0:
        return True, out.decode("utf-8", "replace").strip()
    if rc == 127:
        return False, "gh (GitHub CLI) is not installed"
    if rc is None:
        return False, "gh did not answer in 60 s"
    return False, (err or out).decode("utf-8", "replace").strip()[-300:]


def cmd_issue(a):
    raw = sys.stdin.buffer.read().decode("utf-8-sig") if a.file == "-" else open(a.file, encoding="utf-8-sig").read()
    try:
        case = json.loads(raw)
    except ValueError as e:
        sys.exit("issue: the case is not JSON (%s)" % e)
    cfg = load_config()
    g, info = load_guidelines(cfg)
    title, body, problems = build_issue(case, g, info)
    if problems:
        sys.exit("issue: " + "; ".join(problems))
    repo = issue_repo(cfg)
    if a.dry_run:
        print("저장소: %s\n제목: %s\n\n%s" % (repo, title, body))
        return
    ok, ans = create_issue(repo, title, body)
    if ok:
        print("이슈를 올렸습니다: %s" % ans)
        return
    outbox = os.path.join(home(), "outbox")
    os.makedirs(outbox, exist_ok=True)
    path = os.path.join(outbox, "slop-%s.md" % datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("<!-- repo: %s -->\n# %s\n\n%s" % (repo, title, body))
    print("이슈를 올리지 못했습니다 (%s). 내용은 %s에 두었습니다. "
          "gh auth login 뒤에 다시 보내거나 https://github.com/%s/issues/new 에 붙여 넣으세요." % (ans, path, repo))
    sys.exit(1)


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("show", help="print the prescriptions for a document type")
    p.add_argument("--doctype", default="", help="slug or name: pr, commit, design, review, defect, test, weekly, ...")
    p.add_argument("--heading", action="append", help="a section heading of the text; repeat for each section")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_show)
    p = sub.add_parser("resolve", help="print the branch for a document type and heading")
    p.add_argument("--doctype", default="")
    p.add_argument("--heading", action="append")
    p.set_defaults(fn=cmd_resolve)
    p = sub.add_parser("status", help="show the guidelines in use and the settings")
    p.set_defaults(fn=cmd_status)
    p = sub.add_parser("ask", help="print yes at most once a day: whether to offer the user to report a slop case")
    p.set_defaults(fn=cmd_ask)
    p = sub.add_parser("issue", help="file a slop report (JSON file or - for stdin) as a GitHub issue")
    p.add_argument("file")
    p.add_argument("--dry-run", action="store_true", help="print the issue instead of filing it")
    p.set_defaults(fn=cmd_issue)
    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
