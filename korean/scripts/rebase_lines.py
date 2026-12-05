#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rebase_lines.py: carry corrections over to a text that changed after it was audited.

    rebase_lines.py BEFORE.md AFTER.md NOW.md -o AFTER_NOW.md [--todo TODO.md]

BEFORE.md is the text that was audited, AFTER.md its correction, NOW.md the same document as it
is today (all three in the one-line-per-block form of html_text.py; identifiers may have
shifted). For every line of NOW.md:

  * unchanged since the audit: the corrected line is taken as it is
  * edited since (same position, e.g. a number changed): the correction is merged into the new
    wording when the two changes do not touch the same characters; a line that already reads
    as corrected (the correction was applied before) is left as it is
  * new, or edited where the correction also changed it: left as it is and listed in TODO.md
    for a fresh audit

AFTER_NOW.md has the identifiers of NOW.md, ready for html_apply.py.
"""
import argparse
import difflib
import json
import re
import sys

ID_LINE = re.compile(r"^\s*(?:#{1,6}\s+|[-*+]\s+)?\[(B\d+)\]\s?(.*)$")
SAME_LINE = 0.6  # similarity above which a current line counts as an edit of an audited line


def read_lines(path):
    """[(id, text, line prefix such as '## ' or '- ')] in file order."""
    out = []
    with open(path, encoding="utf-8-sig") as f:
        for line in f.read().splitlines():
            m = ID_LINE.match(line)
            if m:
                prefix = line[:line.index("[" + m.group(1) + "]")]
                out.append((m.group(1), m.group(2).strip(), prefix))
    return out


def _ops(a, b):
    return difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()


def _pos(ops, p, end):
    """Where position p of the base text falls in the other text. At an insertion point the
    start of a region maps before the inserted text and the end of a region after it."""
    best = None
    for tag, i1, i2, j1, j2 in ops:
        if not i1 <= p <= i2:
            continue
        if tag == "equal":
            q = j1 + (p - i1)
        elif p == i1 == i2:
            q = j2 if end else j1
        elif p == i1:
            q = j1
        elif p == i2:
            q = j2
        else:
            continue  # strictly inside a change: never a region boundary
        best = q if best is None else (max(best, q) if end else min(best, q))
    return best


def transplant(base, ours, theirs):
    """Three-way merge of one line: replay the correction base -> theirs on `ours`, the line as
    it reads now. Changed regions of both sides are grouped where they overlap or touch; in
    each group the result is the side that changed it, or either side when both made the same
    change. None when the two sides changed the same place differently."""
    if base == theirs or ours == theirs:
        return ours
    if base == ours:
        return theirs
    ops_a, ops_b = _ops(base, ours), _ops(base, theirs)
    spans = sorted([(i1, i2) for tag, i1, i2, _, _ in ops_a if tag != "equal"] +
                   [(i1, i2) for tag, i1, i2, _, _ in ops_b if tag != "equal"])
    groups = []
    for s, e in spans:
        if groups and s <= groups[-1][1]:  # overlapping or touching: one group
            groups[-1][1] = max(groups[-1][1], e)
        else:
            groups.append([s, e])
    out, prev = [], 0
    for s, e in groups:
        seg_base = base[s:e]
        seg_a = ours[_pos(ops_a, s, False):_pos(ops_a, e, True)]
        seg_b = theirs[_pos(ops_b, s, False):_pos(ops_b, e, True)]
        if seg_b == seg_base or seg_a == seg_b:
            piece = seg_a
        elif seg_a == seg_base:
            piece = seg_b
        else:
            return None
        out.append(base[prev:s])  # unchanged on both sides
        out.append(piece)
        prev = e
    out.append(base[prev:])
    return "".join(out)


def rebase(before, after, now):
    """Return ([(id, text, prefix)] for now, stats, [todo ids])."""
    corrected = {i: t for i, t, _ in after}
    b_texts, n_texts = [t for _, t, _ in before], [t for _, t, _ in now]
    out = [None] * len(now)
    stats = {"lines": len(now), "same": 0, "carried": 0, "replayed": 0, "already": 0, "todo": 0}
    todo = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, b_texts, n_texts, autojunk=False).get_opcodes():
        if op == "equal":
            for k in range(i2 - i1):
                new = corrected.get(before[i1 + k][0], before[i1 + k][1])
                out[j1 + k] = new
                stats["carried" if new != now[j1 + k][1] else "same"] += 1
            continue
        # Inside a changed region, pair each current line with the audited line it was edited
        # from: the next audited line, in order, that is still mostly the same text.
        nxt = i1
        for j in range(j1, j2):
            new, fix, btext = None, None, None
            for i in range(nxt, i2):
                if difflib.SequenceMatcher(None, before[i][1], now[j][1], autojunk=False).ratio() >= SAME_LINE:
                    bid, btext, _ = before[i]
                    fix = corrected.get(bid, btext)
                    new = transplant(btext, now[j][1], fix)
                    nxt = i + 1
                    break
            if new is None:
                out[j] = now[j][1]
                todo.append(now[j][0])
                stats["todo"] += 1
            else:
                out[j] = new
                if new != now[j][1]:
                    stats["replayed"] += 1
                elif fix != btext:
                    stats["already"] += 1  # the line already reads as corrected
                else:
                    stats["same"] += 1
    return [(now[j][0], out[j], now[j][2]) for j in range(len(now))], stats, todo


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("before")
    ap.add_argument("after")
    ap.add_argument("now")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--todo", help="write the lines that need a fresh audit here")
    a = ap.parse_args(argv)
    now = read_lines(a.now)
    lines, stats, todo = rebase(read_lines(a.before), read_lines(a.after), now)
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join("%s[%s] %s" % (prefix, i, text) for i, text, prefix in lines) + "\n")
    if a.todo:
        want = set(todo)
        with open(a.todo, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join("%s[%s] %s" % (prefix, i, text) for i, text, prefix in now if i in want) + "\n")
    stats["todo_ids"] = todo
    print(json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    main()
