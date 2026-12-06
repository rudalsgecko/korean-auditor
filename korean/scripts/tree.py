#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tree.py: compile the guideline tree in guidelines/ into the dict the agent uses, and validate it
(standard library only).

The tree ships inside the plugin, so every copy of the agent compiles the tree it came with; there
is no separate published file to fetch or to fall out of date.

    tree.py [DIR] --check      print the problems and exit 1 if there are any (CI runs this)
    tree.py [DIR] --json       print the compiled guidelines
    tree.py [DIR] --md         print the whole tree on one page (TREE.md)

Tree layout, every file in '- 키: 값' lines under a '# 제목':

    words.md                       banned words: '### 제목' entries with 탐지, 대신, 수준
    symptoms/<symptom>.md          # 이름 / 설명 / 탐지: `regex` hint (repeatable) / 길이: N
    nodes/_node.md                 root: 질문, 판별, 가지: slug | 이름 | keyword, keyword
    nodes/guard-<name>.md          locked meaning-preservation rule (root only): 방법, 예 (repeatable)
    nodes/<symptom>.md             prescription: 처방 (고침|그대로), 방법, AS-IS, TO-BE, 근거
    nodes/<branch>/.../_node.md    branch node; nodes/<branch>/<symptom>.md overrides that symptom below it
                                   a document type's _node.md may set 문체: ~합니다 (or ~해요, ~다)

compile_tree() takes {path: text}; read_dir() gives that for a folder.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import sys

SCHEMA = 1
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*$")
KV = re.compile(r"^\s*-\s*([^:：]+?)\s*[:：]\s*(.*)$")
ACTIONS = ("고침", "그대로")
BY = {"문서 유형": "doctype", "제목": "heading", "본문": "text"}
KEEP_MARK = "(그대로)"
REGISTERS = ("합니다", "해요", "다")  # a document type's 문체, named as ko_lint.register_of names it


# ----------------------------------------------------------------- parsing

def parse_kv(text):
    """('# title', [(key, value)]) of a one-entry file. Lines that are not '- key: value' are notes."""
    title, pairs = "", []
    in_comment = False
    for line in text.splitlines():
        if "<!--" in line:
            in_comment = True
        if in_comment:
            in_comment = "-->" not in line
            continue
        if line.startswith("# ") and not title:
            title = line[2:].strip()
            continue
        m = KV.match(line)
        if m:
            pairs.append((m.group(1).strip(), m.group(2).strip()))
    return title, pairs


def parse_entries(text):
    """[(title, [(key, value)])] of a file with '### title' entries."""
    out, cur = [], None
    for line in text.splitlines():
        if line.startswith("### "):
            cur = (line[4:].strip(), [])
            out.append(cur)
            continue
        m = KV.match(line)
        if m and cur is not None:
            cur[1].append((m.group(1).strip(), m.group(2).strip()))
    return out


def first(pairs, key, default=""):
    for k, v in pairs:
        if k == key:
            return v
    return default


def every(pairs, key):
    return [v for k, v in pairs if k == key]


def parse_detect(value):
    """'`regex` hint' -> (regex, hint)."""
    m = re.match(r"^`(.+)`\s*(.*)$", value)
    return (m.group(1), m.group(2).strip()) if m else (value.strip(), "")


def parse_branch(value):
    parts = [p.strip() for p in value.split("|")]
    slug = parts[0]
    name = parts[1] if len(parts) > 1 else slug
    keywords = [k.strip() for k in parts[2].split(",") if k.strip()] if len(parts) > 2 else []
    return {"slug": slug, "name": name, "keywords": keywords}


def format_rx(title, action, method, as_is="", to_be="", evidence=""):
    """Text of a prescription file."""
    lines = ["# " + title, "", "- 처방: " + action, "- 방법: " + method]
    if as_is:
        lines.append("- AS-IS: " + as_is)
    if to_be:
        lines.append("- TO-BE: " + to_be)
    if evidence:
        lines.append("- 근거: " + evidence)
    return "\n".join(lines) + "\n"


def parse_rx(text):
    title, pairs = parse_kv(text)
    return {"title": title, "action": first(pairs, "처방"), "method": first(pairs, "방법"),
            "as_is": first(pairs, "AS-IS"), "to_be": first(pairs, "TO-BE"), "evidence": first(pairs, "근거")}


def rx_path(branch, symptom):
    return "nodes/%s%s.md" % (branch + "/" if branch else "", symptom)


def split_rx_path(path):
    """'nodes/pr/change/purpose-frame.md' -> ('pr/change', 'purpose-frame'); None if not a prescription."""
    if not path.startswith("nodes/") or not path.endswith(".md"):
        return None
    rel = path[len("nodes/"):-3]
    branch, _, name = rel.rpartition("/")
    if name == "_node" or name.startswith("guard-"):
        return None
    return branch, name


# ----------------------------------------------------------------- reading trees

def read_dir(root):
    files = {}
    for base, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for n in names:
            full = os.path.join(base, n)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if rel.endswith((".md", ".json")):
                with open(full, encoding="utf-8-sig") as f:
                    files[rel] = f.read()
    return files


def tree_version(files):
    """Short hash of the tree's content: the same files give the same version on every PC."""
    h = hashlib.sha1()
    for path in sorted(files):
        h.update(path.encode("utf-8") + b"\0" + files[path].encode("utf-8") + b"\0")
    return h.hexdigest()[:7]


# ----------------------------------------------------------------- compile

def check_rx(kdb, g_symptoms, branch, symptom, rx, where):
    """Problems of one prescription: format, and the symptom must show in AS-IS and not in TO-BE."""
    errs = []
    if symptom not in g_symptoms:
        return ["%s: no symptom '%s' in symptoms/" % (where, symptom)]
    if rx["action"] not in ACTIONS:
        errs.append("%s: 처방 must be one of %s, got '%s'" % (where, ", ".join(ACTIONS), rx["action"]))
    if not rx["method"]:
        errs.append("%s: 방법 is empty" % where)
    g = {"symptoms": g_symptoms}
    sdef = g_symptoms[symptom]
    detectable = bool(sdef.get("detect") or sdef.get("max_len"))
    if rx["action"] == "고침":
        if bool(rx["as_is"]) != bool(rx["to_be"]):
            errs.append("%s: give both AS-IS and TO-BE, or neither" % where)
        if detectable and rx["as_is"] and not kdb.has_symptom(g, symptom, rx["as_is"]):
            errs.append("%s: the symptom's detection does not match AS-IS" % where)
        if detectable and rx["to_be"] and kdb.has_symptom(g, symptom, rx["to_be"]):
            errs.append("%s: the symptom's detection still matches TO-BE" % where)
    elif rx["action"] == "그대로":
        if detectable and rx["as_is"] and not kdb.has_symptom(g, symptom, rx["as_is"]):
            errs.append("%s: the symptom's detection does not match AS-IS (the sentence to keep)" % where)
        if rx["to_be"] and rx["to_be"] not in (KEEP_MARK, rx["as_is"]):
            errs.append("%s: a 그대로 prescription has no TO-BE (or '%s')" % (where, KEEP_MARK))
    return errs


def compile_tree(files, commit="", now=None):
    """Return (guidelines dict, [errors]). The dict is usable only when errors is empty."""
    import kdb  # imported here: kdb imports this module too
    errs = []

    # words
    words = []
    for title, pairs in parse_entries(files.get("words.md", "")):
        rx, _ = parse_detect(first(pairs, "탐지"))
        sev = first(pairs, "수준", "error")
        if not rx:
            errs.append("words.md '%s': 탐지 is missing" % title)
            continue
        try:
            re.compile(rx)
        except re.error as e:
            errs.append("words.md '%s': bad regex (%s)" % (title, e))
            continue
        if sev not in ("error", "warn"):
            errs.append("words.md '%s': 수준 must be error or warn" % title)
        words.append({"title": title, "detect": rx, "instead": first(pairs, "대신"), "severity": sev})
    if "words.md" not in files:
        errs.append("words.md is missing")

    # symptoms
    symptoms = {}
    for path in sorted(files):
        if not path.startswith("symptoms/") or not path.endswith(".md"):
            continue
        slug = path[len("symptoms/"):-3]
        if not SLUG.match(slug):
            errs.append("%s: file name must be lower-case letters, digits and '-'" % path)
            continue
        title, pairs = parse_kv(files[path])
        detect = []
        for v in every(pairs, "탐지"):
            rx, hint = parse_detect(v)
            try:
                re.compile(rx)
                detect.append({"re": rx, "hint": hint})
            except re.error as e:
                errs.append("%s: bad regex %r (%s)" % (path, rx, e))
        max_len = first(pairs, "길이")
        if max_len and not max_len.isdigit():
            errs.append("%s: 길이 must be a number" % path)
            max_len = ""
        if not title:
            errs.append("%s: '# 이름' heading is missing" % path)
        symptoms[slug] = {"name": title or slug, "desc": first(pairs, "설명"), "detect": detect,
                          "max_len": int(max_len) if max_len else None}

    # nodes
    nodes = {}
    node_files = {p: t for p, t in files.items() if p.startswith("nodes/") and p.endswith(".md")}

    def ensure(path, name=""):
        if path not in nodes:
            nodes[path] = {"name": name or path or "뿌리", "question": "", "by": "heading", "branches": [], "rx": {}}
        elif name and nodes[path]["name"] in ("", path):
            nodes[path]["name"] = name
        return nodes[path]

    ensure("", "뿌리")
    nodes[""]["guards"] = {}
    for path in sorted(node_files, key=lambda p: (p.count("/"), p)):
        rel = path[len("nodes/"):-3]
        branch, _, name = rel.rpartition("/")
        for part in [x for x in branch.split("/") if x]:
            if not SLUG.match(part):
                errs.append("%s: folder '%s' must be lower-case letters, digits and '-'" % (path, part))
        if name != "_node":
            continue
        title, pairs = parse_kv(node_files[path])
        node = ensure(branch, title)
        node["name"] = title or node["name"]
        node["question"] = first(pairs, "질문")
        by = first(pairs, "판별", "제목")
        if by not in BY:
            errs.append("%s: 판별 must be one of %s" % (path, ", ".join(BY)))
        node["by"] = BY.get(by, "heading")
        register = first(pairs, "문체").lstrip("~ ")
        if register and (not branch or "/" in branch):
            errs.append("%s: 문체 belongs in a document type's _node.md" % path)
        elif register and register not in REGISTERS:
            errs.append("%s: 문체 must be one of %s" % (path, ", ".join("~" + r for r in REGISTERS)))
        elif register:
            node["register"] = register
        for v in every(pairs, "가지"):
            b = parse_branch(v)
            if not SLUG.match(b["slug"]):
                errs.append("%s: branch slug '%s' must be lower-case letters, digits and '-'" % (path, b["slug"]))
                continue
            if node["by"] == "text":
                for kw in b["keywords"]:
                    try:
                        re.compile(kw)
                    except re.error as e:
                        errs.append("%s: branch '%s' has a bad regex %r (%s)" % (path, b["slug"], kw, e))
            node["branches"].append(b)
            ensure(branch + "/" + b["slug"] if branch else b["slug"], b["name"])
    if "nodes/_node.md" not in node_files:
        errs.append("nodes/_node.md is missing")
    nodes[""]["by"] = "doctype"

    for path in sorted(node_files):
        rel = path[len("nodes/"):-3]
        branch, _, name = rel.rpartition("/")
        if name == "_node":
            continue
        if branch not in nodes:
            errs.append("%s: folder '%s' is not listed as a 가지 in its parent's _node.md" % (path, branch))
            continue
        if name.startswith("guard-"):
            if branch:
                errs.append("%s: guard files live at the root only (branches cannot override them)" % path)
                continue
            title, pairs = parse_kv(node_files[path])
            if not first(pairs, "방법"):
                errs.append("%s: 방법 is empty" % path)
            nodes[""]["guards"][name] = {"name": title, "method": first(pairs, "방법"), "examples": every(pairs, "예")}
            continue
        if not SLUG.match(name):
            errs.append("%s: file name must be lower-case letters, digits and '-'" % path)
            continue
        rx = parse_rx(node_files[path])
        errs.extend(check_rx(kdb, symptoms, branch, name, rx, path))
        nodes[branch]["rx"][name] = {"action": rx["action"], "method": rx["method"], "as_is": rx["as_is"],
                                     "to_be": rx["to_be"], "evidence": rx["evidence"], "title": rx["title"]}

    g = {
        "schema": SCHEMA,
        "source_commit": commit,
        "compiled_at": (now or datetime.datetime.now()).strftime("%Y-%m-%dT%H:%M:%S"),
        "words": words,
        "symptoms": symptoms,
        "nodes": nodes,
    }
    return g, errs


def tree_md(g):
    """TREE.md: the whole tree on one page for people."""
    out = ["# 한국어 지침 트리", "",
           "`python korean/scripts/tree.py --md`로 만든 한눈에 보기입니다. 지침은 guidelines/의 파일을 고치세요.",
           "지침 버전 %s, 만든 시각 %s." % (g.get("source_commit") or "-", g["compiled_at"].replace("T", " ")), ""]

    def node_block(path, depth):
        node = g["nodes"][path]
        head = "#" * min(depth + 2, 6)
        out.append("%s %s%s" % (head, node["name"], " (`%s`)" % path if path else ""))
        out.append("")
        if node.get("register"):
            out.extend(["문체: ~%s (~다와 ~해요 문장을 이 문체로, 개조식은 그대로)" % node["register"], ""])
        for sym in sorted(node.get("rx", {})):
            rx = node["rx"][sym]
            name = g["symptoms"].get(sym, {}).get("name", sym)
            out.append("- **%s** `%s` [%s] %s" % (name, sym, rx["action"], rx["method"]))
            if rx.get("as_is"):
                out.append("  - AS-IS: %s" % rx["as_is"])
            if rx.get("to_be"):
                out.append("  - TO-BE: %s" % rx["to_be"])
            if rx.get("evidence"):
                out.append("  - 근거: %s" % rx["evidence"])
        if not node.get("rx"):
            out.append("(이 가지에만 있는 처방 없음: 위 처방을 그대로 따름)")
        out.append("")
        if node.get("branches"):
            out.append("다음 질문: %s" % (node.get("question") or "-"))
            out.append("")
            for b in node["branches"]:
                child = path + "/" + b["slug"] if path else b["slug"]
                if child in g["nodes"]:
                    node_block(child, depth + 1)

    out += ["## 지킬 것 (잠금)", ""]
    for gid in sorted(g["nodes"][""].get("guards", {})):
        gd = g["nodes"][""]["guards"][gid]
        out.append("- **%s** `%s`: %s" % (gd["name"], gid, gd["method"]))
        for ex in gd.get("examples", []):
            out.append("  - 예: %s" % ex)
    out.append("")
    node_block("", 0)
    out += ["## 증상 사전", "", "| 증상 | 이름 | 설명 | 탐지 |", "| :--- | :--- | :--- | :--- |"]
    for sym in sorted(g["symptoms"]):
        s = g["symptoms"][sym]
        how = "정규식 %d개" % len(s["detect"]) if s["detect"] else ""
        if s.get("max_len"):
            how = (how + ", " if how else "") + "문장 %d자 초과" % s["max_len"]
        out.append("| `%s` | %s | %s | %s |" % (sym, s["name"], s["desc"].replace("|", "/"), how or "사람 판단"))
    out += ["", "## 금지어", "", "| 말 | 바꿔 쓸 말 | 수준 |", "| :--- | :--- | :--- |"]
    for w in g["words"]:
        out.append("| %s | %s | %s |" % (w["title"].replace("|", "/"), w["instead"].replace("|", "/"), w["severity"]))
    return "\n".join(out) + "\n"


def dump(g):
    return json.dumps(g, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def default_dir():
    """guidelines/ at the root of the repository (or the installed plugin) this script is in."""
    return os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "guidelines")


def load_dir(root=None):
    """(guidelines, errors) of the tree in `root`; source_commit is the tree's content version."""
    root = root or default_dir()
    if not os.path.isdir(root):
        return {}, ["no guideline tree at %s" % root]
    files = read_dir(root)
    return compile_tree(files, commit=tree_version(files))


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dir", nargs="?", default="", help="the guideline tree (default: guidelines/ next to korean/)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--json", action="store_true")
    mode.add_argument("--md", action="store_true")
    a = ap.parse_args(argv)
    g, errs = load_dir(a.dir or None)
    for e in errs:
        print("error: " + e, file=sys.stderr)
    if errs:
        sys.exit(1)
    if a.json:
        print(dump(g), end="")
    elif a.md:
        print(tree_md(g), end="")
    else:
        print("ok: 지침 %s, 금지어 %d, 증상 %d, 가지 %d, 처방 %d" % (
            g["source_commit"], len(g["words"]), len(g["symptoms"]), len(g["nodes"]),
            sum(len(n.get("rx") or {}) for n in g["nodes"].values())))


if __name__ == "__main__":
    main()
