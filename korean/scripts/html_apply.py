#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""html_apply.py: put corrected lines back into the HTML page they were taken from.

    html_apply.py PAGE.html AFTER.md -o OUT.html [--report REPORT.json]

AFTER.md is the corrected form of what `html_text.py PAGE.html` printed: one line per block,
each starting with its identifier ([B012]). Only characters change; tags, attributes, scripts
and styles are left byte for byte. For every block the old and the new text are compared
character by character and each difference is written at the place in the source the old
characters came from, so a change inside <strong> stays inside <strong>.

Afterwards the text is extracted again from the result and must equal AFTER.md block by block.
The exit code is 1 when a block could not be applied or does not match; nothing is written then
unless --force is given.
"""
import argparse
import difflib
import html
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import html_text  # noqa: E402

TOKEN = re.compile(r"<!--.*?-->|<!\[CDATA\[.*?\]\]>|<![^>]*>|<\?[^>]*>|</?[A-Za-z][^<>]*>", re.S)
TAG_NAME = re.compile(r"</?([A-Za-z][A-Za-z0-9-]*)")
ENTITY = re.compile(r"&(?:#\d+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]*);")
RAW = ("script", "style")
ID_LINE = re.compile(r"^\s*(?:#{1,6}\s+|[-*+]\s+)?\[(B\d+)\]\s?(.*)$")


class Tracker:
    """The same walk as html_text.Extractor, but every character remembers where in the source
    it came from: a list of (start, end) ranges, empty for characters the extractor made up
    (the backticks around <code>, the space for <br>)."""

    def __init__(self, source):
        self.src = source
        self.blocks = []  # [{id, text, chars: [(char, [(start, end), ...])]}]
        self.buf = []     # [(char, (start, end) or None)]
        self.skip = 0

    def flush(self):
        chars, run = [], None
        for ch, seg in self.buf:
            if ch.isspace():
                if run is None:
                    run = []
                    chars.append((" ", run))
                if seg:
                    run.append(seg)
            else:
                run = None
                chars.append((ch, [seg] if seg else []))
        self.buf = []
        while chars and chars[0][0] == " ":
            chars.pop(0)
        while chars and chars[-1][0] == " ":
            chars.pop()
        text = "".join(c for c, _ in chars)
        if text and len(html_text.HANGUL.findall(text)) >= html_text.MIN_HANGUL:
            self.blocks.append({"id": "B%03d" % (len(self.blocks) + 1), "text": text, "chars": chars})

    def data(self, start, end):
        if self.skip:
            return
        pos = start
        text = self.src[start:end]
        for m in ENTITY.finditer(text):
            for i in range(pos, start + m.start()):
                self.buf.append((self.src[i], (i, i + 1)))
            decoded = html.unescape(m.group(0))
            seg = (start + m.start(), start + m.end())
            if decoded == m.group(0):
                for i in range(seg[0], seg[1]):
                    self.buf.append((self.src[i], (i, i + 1)))
            else:
                for ch in decoded:
                    self.buf.append((ch, seg))
            pos = start + m.end()
        for i in range(pos, end):
            self.buf.append((self.src[i], (i, i + 1)))

    def start_tag(self, tag):
        if tag in html_text.SKIP:
            self.skip += 1
            return
        if self.skip:
            return
        if tag in html_text.BLOCK or tag in html_text.CONTAINER:
            self.flush()
        elif tag == "br":
            self.buf.append((" ", None))
        elif tag == "code":
            self.buf.append(("`", None))

    def end_tag(self, tag):
        if tag in html_text.SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if tag in html_text.BLOCK or tag in html_text.CONTAINER:
            self.flush()
        elif tag == "code":
            self.buf.append(("`", None))

    def run(self):
        src, pos = self.src, 0
        while True:
            m = TOKEN.search(src, pos)
            if not m:
                self.data(pos, len(src))
                break
            self.data(pos, m.start())
            pos = m.end()
            tok = m.group(0)
            name = TAG_NAME.match(tok)
            if not name:
                continue  # comment, doctype
            tag = name.group(1).lower()
            if tok.startswith("</"):
                self.end_tag(tag)
                continue
            self.start_tag(tag)
            if tok.endswith("/>"):
                self.end_tag(tag)
            elif tag in RAW:  # raw text: nothing inside is markup
                close = re.compile(r"</%s\s*>" % tag, re.I).search(src, pos)
                if not close:
                    break
                pos = close.end()
                self.end_tag(tag)
        self.flush()
        return self.blocks


def read_after(text):
    out = {}
    for line in text.splitlines():
        m = ID_LINE.match(line)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def edits_for(block, new):
    """Source edits [(start, end, replacement)] that turn the block's text into `new`, or an
    error string when a difference touches a character that has no place in the source."""
    old, chars = block["text"], block["chars"]
    edits = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        piece = html.escape(new[j1:j2], quote=False)
        if op == "insert":
            before = chars[i1 - 1][1] if i1 > 0 else []
            after = chars[i1][1] if i1 < len(chars) else []
            if before:
                at = before[-1][1]
            elif after:
                at = after[0][0]
            else:
                return "an insertion at %d has no place in the source next to it" % i1
            edits.append((at, at, piece))
            continue
        segs = []
        for ch, s in chars[i1:i2]:
            if not s:
                return "the change touches '%s' at %d, which the extractor added (<br> or <code>)" % (ch, i1)
            segs.extend(s)
        segs = sorted(set(segs))
        edits.append((segs[0][0], segs[0][1], piece))
        edits.extend((s, e, "") for s, e in segs[1:])
    return edits


def apply(source, after_text):
    """Return (new source, report)."""
    blocks = Tracker(source).run()
    plain = html_text.extract(source)
    if [b["text"] for b in blocks] != [b["text"] for b in plain]:
        raise SystemExit("html_apply: internal mismatch with html_text.py; nothing done")
    wanted = read_after(after_text)
    report = {"blocks": len(blocks), "changed": 0, "edits": 0, "failed": [], "unknown_ids": sorted(set(wanted) - {b["id"] for b in blocks}),
              "missing_ids": [b["id"] for b in blocks if b["id"] not in wanted], "mismatch": []}
    edits = []
    for b in blocks:
        new = wanted.get(b["id"])
        if new is None or new == b["text"]:
            continue
        got = edits_for(b, new)
        if isinstance(got, str):
            report["failed"].append({"id": b["id"], "why": got, "old": b["text"], "new": new})
            continue
        report["changed"] += 1
        edits.extend(got)
    report["edits"] = len(edits)
    out = source
    for start, end, piece in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        out = out[:start] + piece + out[end:]
    failed = {f["id"] for f in report["failed"]}
    again = html_text.extract(out)
    if len(again) != len(blocks):
        report["mismatch"].append({"id": "*", "why": "the page now has %d blocks instead of %d" % (len(again), len(blocks))})
    else:
        for b, a in zip(blocks, again):
            expect = b["text"] if b["id"] in failed else wanted.get(b["id"], b["text"])
            if a["text"] != expect:
                report["mismatch"].append({"id": b["id"], "expected": expect, "got": a["text"]})
    return out, report


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("page")
    ap.add_argument("after")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--report")
    ap.add_argument("--force", action="store_true", help="write the result even when some blocks failed")
    a = ap.parse_args(argv)
    with open(a.page, encoding="utf-8", newline="") as f:
        source = f.read()
    with open(a.after, encoding="utf-8-sig") as f:
        after = f.read()
    out, report = apply(source, after)
    bad = bool(report["failed"] or report["mismatch"])
    if not bad or a.force:
        with open(a.out, "w", encoding="utf-8", newline="") as f:
            f.write(out)
    if a.report:
        with open(a.report, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
    print("blocks %d, changed %d, source edits %d, failed %d, mismatch %d%s" % (
        report["blocks"], report["changed"], report["edits"], len(report["failed"]), len(report["mismatch"]),
        "" if not bad or a.force else " (nothing written)"))
    for f_ in report["failed"][:20]:
        print("  failed %s: %s" % (f_["id"], f_["why"]))
    for m in report["mismatch"][:20]:
        print("  mismatch %s" % m["id"])
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
