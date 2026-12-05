#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""audit_report.py: an HTML page that puts an original and its correction side by side.

    audit_report.py BEFORE.md AFTER.md -o REPORT.html [--blocks BLOCKS.json] [--doctype doc] [--title "..."]

Lines are matched by their [B012] identifiers (see html_text.py), or by line number when the two
files have the same number of lines. The page lists

  1. the lines the correction changed, with what was removed and what was added marked, and the
     symptom the checker found on the original line (or '판단' when only the editor saw it)
  2. the lines that changed only by a banned word that occurs many times (such as 가운뎃점)
  3. the places the checker still flags in the corrected text: candidates for a second look
  4. what the mechanical comparison of the two files says (numbers, tokens, meaning words)

--blocks is the JSON from `html_text.py --json`; it adds the section and the line in the page.
"""
import argparse
import datetime
import difflib
import html
import json
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kdb  # noqa: E402
import ko_lint  # noqa: E402

ID = re.compile(r"\[(B\d+)\]\s?")
PREFIX = re.compile(r"^\s*(?:#{1,6}\s+|[-*+]\s+)?")
BULK_MIN = 8  # a banned word found on this many lines gets its own compact table

CSS = """
:root{--bg:#f7f7f5;--card:#fff;--ink:#1c1c1a;--dim:#6b6b66;--line:#dcdcd6;--del:#ffd9d6;--ins:#d6f5d9;--hl:#fff1a8;--accent:#1f5fbf}
@media (prefers-color-scheme:dark){:root{--bg:#17181a;--card:#212326;--ink:#ececea;--dim:#a0a09a;--line:#3a3c40;--del:#5a2320;--ins:#1f4a27;--hl:#5c5210;--accent:#7fb0ff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);word-break:keep-all;overflow-wrap:anywhere;
font:16px/1.65 "Pretendard","Apple SD Gothic Neo","Malgun Gothic","Noto Sans KR",system-ui,sans-serif}
main{max-width:1180px;margin:0 auto;padding:20px 16px 60px}h1{font-size:1.45rem;margin:.4em 0}h2{font-size:1.15rem;margin:2.2em 0 .5em;padding-top:.5em;border-top:1px solid var(--line)}
p{margin:.5em 0}.meta{color:var(--dim);font-size:.9rem}.sum{display:flex;flex-wrap:wrap;gap:10px;margin:14px 0}
.sum div{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:8px 14px}.sum b{font-size:1.3rem;display:block}
table{border-collapse:collapse;width:100%;background:var(--card);font-size:.93rem}th,td{border:1px solid var(--line);padding:7px 10px;text-align:left;vertical-align:top}
th{background:var(--bg);white-space:nowrap}td.where{width:15%;color:var(--dim);font-size:.85rem}td.sym{width:13%;font-size:.85rem}td.txt{width:36%}
del{background:var(--del);text-decoration:none;border-radius:2px}ins{background:var(--ins);text-decoration:none;border-radius:2px}mark{background:var(--hl);color:inherit;border-radius:2px}
.chip{display:inline-block;border:1px solid var(--line);border-radius:999px;padding:0 8px;margin:0 3px 3px 0;white-space:nowrap;background:var(--bg)}
.chip.err{border-color:#c0564d}.chip.judge{border-style:dashed}code{font:.88em ui-monospace,Consolas,monospace}
.key span{margin-right:14px}.wrap{overflow-x:auto}
@media (max-width:760px){table,tbody,tr,td{display:block;width:100%!important}thead{display:none}tr{margin-bottom:10px;border:1px solid var(--line)}td{border:0;border-bottom:1px solid var(--line)}}
"""


def read(path):
    with open(path, encoding="utf-8-sig") as f:
        return f.read()


def lines_by_id(text):
    """({id: line text without prefix and id}, {id: line number}); ids are B012 or L12 (line number)."""
    out, where = {}, {}
    raw = text.splitlines()
    has_ids = any(ID.search(line) for line in raw)
    for no, line in enumerate(raw, 1):
        m = ID.search(line)
        if has_ids and not m:
            continue
        if not line.strip():
            continue
        key = m.group(1) if m else "L%d" % no
        body = PREFIX.sub("", line, count=1)
        out[key] = ID.sub("", body, count=1).strip()
        where[key] = no
    return out, where


def marked(a, b):
    """(a with removed parts in <del>, b with added parts in <ins>), compared by words so that the
    marks fall on whole Korean words."""
    ta, tb = re.findall(r"\s+|[^\s]+", a), re.findall(r"\s+|[^\s]+", b)
    oa, ob = [], []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes():
        sa, sb = html.escape("".join(ta[i1:i2])), html.escape("".join(tb[j1:j2]))
        if op == "equal":
            oa.append(sa)
            ob.append(sb)
        else:
            if sa:
                oa.append("<del>%s</del>" % sa)
            if sb:
                ob.append("<ins>%s</ins>" % sb)
    return "".join(oa), "".join(ob)


def highlight(text, matches):
    out = html.escape(text)
    for m in sorted(set(matches), key=len, reverse=True):
        if m:
            out = out.replace(html.escape(m), "<mark>%s</mark>" % html.escape(m))
    return out


def build(before, after, blocks=None, doctype="doc", title="", source=""):
    cfg = kdb.load_config()
    g, info = kdb.load_guidelines(cfg, do_fetch=False)
    b_lines, b_where = lines_by_id(before)
    a_lines, _ = lines_by_id(after)
    meta = {b["id"]: b for b in (blocks or [])}
    learned = ko_lint.load_learned(cfg)
    r = ko_lint.lint(before, g, doctype, learned=learned)
    after_lint = ko_lint.lint(after, g, doctype, learned=learned)
    _, a_where = lines_by_id(after)

    def collect(result, where_map):
        line_to_id = {no: key for key, no in where_map.items()}
        out = {}
        for sev, items in (("err", result["errors"]), ("warn", result["warnings"]), ("keep", result["kept"])):
            for i in items:
                key = line_to_id.get(i.get("line"))
                if key:
                    label = i.get("word") or i.get("rx") or i.get("symptom") or i["kind"]
                    name = g["symptoms"].get(i.get("symptom") or "", {}).get("name", "")
                    out.setdefault(key, []).append({"sev": sev, "label": label, "name": name, "match": i.get("match", "")})
        return out

    found, left = collect(r, b_where), collect(after_lint, a_where)

    def fixed(key):
        """Findings of the original line that the corrected line no longer has."""
        still = Counter(h["label"] for h in left.get(key, []))
        out = []
        for h in found.get(key, []):
            if still[h["label"]] > 0:
                still[h["label"]] -= 1
            else:
                out.append(h)
        return out

    word_lines = Counter()
    for key, items in found.items():
        for label in {i["label"] for i in items if i["sev"] == "err"}:
            word_lines[label] += 1
    bulk_words = {w for w, n in word_lines.items() if n >= BULK_MIN}

    changed, bulk, untouched, missing = [], [], [], []
    for key, old in b_lines.items():
        new = a_lines.get(key)
        if new is None:
            missing.append(key)
            continue
        if left.get(key):
            untouched.append((key, new, left[key]))
        if new == old:
            continue
        gone = fixed(key)
        only_bulk = bool(gone) and {h["label"] for h in gone} <= bulk_words and _only_bulk_change(g, old, new, bulk_words)
        (bulk if only_bulk else changed).append((key, old, new, gone))
    extra = [k for k in a_lines if k not in b_lines]
    pair, pstats = ko_lint.pair_checks(before, after, g, doctype)

    firsts = Counter(b["heading"].split(" > ")[0] for b in (blocks or []) if b["heading"])
    top = firsts.most_common(1)[0][0] if firsts and firsts.most_common(1)[0][1] > len(blocks or []) * 0.8 else ""

    def where(key):
        m = meta.get(key)
        if not m:
            return html.escape(key)
        trail = m["heading"]
        if top and (trail == top or trail.startswith(top + " > ")):
            trail = trail[len(top) + 3:]  # the page title heads every trail: leave it out
        return "%s<br><span class='meta'>%d행 · %s</span>" % (html.escape(trail or "(머리말)"), m["line"], key)

    def chips(hits, judged=False):
        seen, out = set(), []
        for h in hits:
            if (h["label"], h["sev"]) in seen:
                continue
            seen.add((h["label"], h["sev"]))
            text = h["label"] + (" " + h["name"] if h["name"] and h["name"] != h["label"] else "")
            out.append("<span class='chip %s'>%s</span>" % ("err" if h["sev"] == "err" else "", html.escape(text)))
        if judged and not any(h["label"] not in bulk_words for h in hits):  # the change went beyond the repeated word
            out.append("<span class='chip judge'>판단</span>")
        return "".join(out)

    def rows(items, with_after=True):
        out = []
        for item in items:
            key, old = item[0], item[1]
            if with_after:
                da, db = marked(old, item[2])
                out.append("<tr><td class='where'>%s</td><td class='sym'>%s</td><td class='txt'>%s</td><td class='txt'>%s</td></tr>"
                           % (where(key), chips(item[3], judged=True), da, db))
            else:
                out.append("<tr><td class='where'>%s</td><td class='sym'>%s</td><td>%s</td></tr>"
                           % (where(key), chips(item[2]), highlight(old, [h["match"] for h in item[2]])))
        return "\n".join(out)

    counts = Counter()
    for _, _, _, hits in changed + bulk:
        for label in {h["label"] for h in hits} or {"판단"}:
            counts[label] += 1
    today = datetime.date.today().isoformat()
    head = "지침: %s%s · 문서 유형: %s · %s" % (
        kdb.SOURCE_NAMES[info["source"]], " " + info["commit"][:7] if info["commit"] else "", r["doctype"] or "모름", today)
    out = ["<!doctype html><html lang='ko'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'>",
           "<title>%s</title><style>%s</style></head><body><main>" % (html.escape(title or "점검 비교"), CSS),
           "<h1>%s</h1>" % html.escape(title or "점검 비교"),
           "<p class='meta'>%s%s</p>" % (html.escape(head), " · 원문: <code>%s</code>" % html.escape(source) if source else ""),
           "<div class='sum'><div><b>%d</b>점검한 줄</div><div><b>%d</b>고친 줄</div><div><b>%d</b>%s만 고친 줄</div>"
           "<div><b>%d</b>후보가 남은 줄</div><div><b>%.0f%%</b>바뀐 글자</div></div>" % (
               len(b_lines), len(changed), len(bulk), html.escape(", ".join(sorted(bulk_words)) or "반복 금지어"),
               len(untouched), 100 * pstats.get("change_rate", 0)),
           "<p class='key meta'><span><del>지운 말</del></span><span><ins>넣은 말</ins></span><span><mark>점검기가 짚은 곳</mark></span>"
           "<span><span class='chip err'>금지어</span> 오류</span><span><span class='chip'>증상</span> 경고</span>"
           "<span><span class='chip judge'>판단</span> 점검기는 못 보고 교정자가 고친 곳</span></p>",
           "<p>증상별 고친 줄 수: %s</p>" % (", ".join("%s %d" % (html.escape(k), v) for k, v in counts.most_common()) or "없음"),
           "<h2>1. 고친 문장 <span class='meta'>%d줄</span></h2>" % len(changed),
           "<div class='wrap'><table><thead><tr><th>위치</th><th>증상</th><th>원문</th><th>교정안</th></tr></thead><tbody>",
           rows(changed), "</tbody></table></div>"]
    if bulk:
        out += ["<h2>2. %s만 고친 줄 <span class='meta'>%d줄</span></h2>" % (html.escape(", ".join(sorted(bulk_words))), len(bulk)),
                "<p class='meta'>같은 금지어가 여러 줄에 걸려 따로 모았습니다. 고친 방식이 같은지 훑어보면 됩니다.</p>",
                "<div class='wrap'><table><thead><tr><th>위치</th><th>증상</th><th>원문</th><th>교정안</th></tr></thead><tbody>",
                rows(bulk), "</tbody></table></div>"]
    out += ["<h2>%d. 점검기에 걸렸지만 그대로 둔 곳 <span class='meta'>%d줄</span></h2>" % (3 if bulk else 2, len(untouched)),
            "<p class='meta'>교정본에도 남아 있는 후보입니다. 교정자가 그 자리에서는 자연스럽다고 보았거나 처방이 아직 없는 증상입니다. 고칠지 말지는 읽는 사람이 정합니다.</p>",
            "<div class='wrap'><table><thead><tr><th>위치</th><th>증상</th><th>교정본의 문장</th></tr></thead><tbody>",
            rows(untouched, with_after=False), "</tbody></table></div>",
            "<h2>%d. 원문과 교정본의 기계 비교</h2>" % (4 if bulk else 3)]
    if pair:
        out.append("<ul>%s</ul>" % "".join("<li><b>%s</b>%s: %s</li>" % (
            html.escape(kind), " (%s행)" % no if no else "", html.escape(msg)) for sev, kind, no, msg in pair))
    else:
        out.append("<p>숫자, 영어 낱말, 백틱 안의 글자, 부정과 추정과 예정 표현, 문체, 줄 배치가 모두 원문과 같습니다.</p>")
    out.append("<p class='meta'>교정본에 남은 점검 결과: 오류 %d, 경고 %d (원문: 오류 %d, 경고 %d)%s%s</p>" % (
        len(after_lint["errors"]), len(after_lint["warnings"]), len(r["errors"]), len(r["warnings"]),
        " · 교정본에 없는 줄: %s" % ", ".join(missing[:10]) if missing else "",
        " · 원문에 없던 줄: %s" % ", ".join(extra[:10]) if extra else ""))
    out.append("</main></body></html>")
    stats = {"lines": len(b_lines), "changed": len(changed), "bulk": len(bulk), "untouched": len(untouched),
             "missing": missing, "extra": extra, "pair": [(k, m) for _, k, _, m in pair], "change_rate": pstats.get("change_rate"),
             "after_errors": len(after_lint["errors"]), "after_warnings": len(after_lint["warnings"]),
             "before_errors": len(r["errors"]), "before_warnings": len(r["warnings"]), "by_symptom": counts.most_common()}
    return "\n".join(out), stats


def _only_bulk_change(g, old, new, bulk_words):
    """True when taking the bulk words out of the original explains the whole change: every word
    of the corrected line that is not in the original is a short connective or particle."""
    plain = old
    for w in g["words"]:
        if w["title"] in bulk_words:
            plain = re.sub(w["detect"], " ", plain)
    old_words = set(re.findall(r"[^\s,]+", plain))
    new_words = [w for w in re.findall(r"[^\s,]+", new) if w not in old_words]
    stems = {re.sub(r"(와|과|및|이나|나|와의|과의|하고|의|을|를|은|는|이|가|에|로|으로)$", "", w) for w in new_words}
    return all(any(s and s in o for o in old_words) or len(s) <= 1 for s in stems)


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("before")
    ap.add_argument("after")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--blocks", help="JSON from html_text.py --json")
    ap.add_argument("--doctype", default="doc")
    ap.add_argument("--title", default="")
    ap.add_argument("--source", default="", help="name of the original document, shown in the header")
    a = ap.parse_args(argv)
    blocks = json.loads(read(a.blocks)) if a.blocks else None
    page, stats = build(read(a.before), read(a.after), blocks, a.doctype, a.title, a.source)
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        f.write(page)
    print(json.dumps(stats, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
