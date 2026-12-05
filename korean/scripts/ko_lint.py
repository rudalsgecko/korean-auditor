#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ko_lint.py: mechanical check of Korean text against the guideline tree (standard library only).

    ko_lint.py FILE|- [--doctype pr] [--heading "변경 사항"] [--json] [--top N]
    ko_lint.py - --pair [--doctype pr]     original, a line '<<<AFTER>>>', then the corrected text
    ko_lint.py AFTER --before ORIGINAL     the same check on two files, for long texts

The banned words and the symptom regexes come from the guideline tree in guidelines/,
not from this script. Each finding names the prescription that governs it at the place where
it was found, e.g. `pr/change/purpose-frame`:

    error  banned words, the user's personal rules, and under --pair a changed number, ASCII
           token, backtick span, code block, or (commit messages) prefix or trailer
    warn   a symptom whose prescription says 고침 (or that has no prescription yet), long
           sentences and bullets, mixed registers, and under --pair changed negation, modality,
           certainty or status words, a changed register or layout, symptoms the correction
           introduced, and a correction that rewrote 30% or more of a longer text
    keep   a symptom whose prescription at this branch says 그대로: leave the text as it is

Exit code 1 when there are errors. Ported from check_report.py of the korean-report skill. The
pair checks for code spans, commit prefix and trailers, register, over-editing and introduced
symptoms follow the gates of epoko77-ai/im-not-ai (MIT, Copyright (c) 2026 epoko77-ai).
"""
import argparse
import difflib
import json
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kdb  # noqa: E402

LONG_BULLET = 120  # characters, about two lines
WORDS_MIN_LINES = 20  # below this the word list mostly repeats the text back
PAIR_MARK = "<<<AFTER>>>"
# Negation, modality, certainty and status words: a correction that changes them may change the
# meaning. 못 is counted apart from 않: "하지 않았다" (chose not to) != "하지 못했다" (could not).
NEGATION = re.compile(r"않|없|아니(?!라)")
MODALITY = re.compile(r"수 있|수 없|가능(?!성)")
CERTAINTY = re.compile(r"추정|확인|가능성|아직|아마|확실|것으로 보|듯|것 같|예정|완료|계획")
# Obligation: 해야 한다, 필요가 있다. 분야 and 시야 are nouns, not ~야 하다.
DEONTIC = re.compile(r"(?<![분시])야\s?(?:한다|합니다|함|해요|하며|하므로|하지만|하는|할|했)|야만|필요가 있|필요하")
CODE_SPAN = re.compile(r"`[^`\n]+`")
COMMIT_PREFIX = re.compile(r"^[A-Za-z]+(?:\([^)\n]*\))?!?:")
COMMIT_TRAILER = re.compile(r"^(?:Co-authored-by|Signed-off-by|Reviewed-by|Reported-by|Tested-by|Acked-by|Closes|Fixes|"
                            r"Resolves|Refs|BREAKING CHANGE)\b", re.I)
# Share of changed characters above which a correction is suspect. A light correction changes
# 1-10% and a full rewrite of Korean prose about 50% (many characters survive by chance), so the
# line sits at 30%, the warning level im-not-ai uses.
OVEREDIT_RATE = 0.30
OVEREDIT_MIN_CHARS = 150
FACT = re.compile(r"[A-Za-z0-9_](?:[A-Za-z0-9_.,:/%+\-]*[A-Za-z0-9_%])?")  # numbers, identifiers, English
BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$")
HEADING = re.compile(r"^\s*(#{1,6})\s+(.*)$")
FENCE = re.compile(r"^\s*(```|~~~)")
POLITE_END = re.compile(r"(니다|니까|세요|십시오)[.!?]?$")
PLAIN_END = re.compile(r"다[.!?]?$")
JOSA = re.compile(r"(으로|에서|에게|까지|부터|이다|이며|이고|은|는|이|가|을|를|의|에|로|와|과|도|만)$")
HANGUL = kdb.HANGUL


def strip_inline(text):
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # links
    return text.replace("**", "").replace("__", "").replace("`", "").strip()


def meaning_markers(text):
    """Certainty and status words one by one; negation, modality and obligation as groups
    (가능 -> 수 있 is fine)."""
    counts = Counter(CERTAINTY.findall(text))
    counts["부정(않, 없, 아니)"] = len(NEGATION.findall(text))
    counts["못"] = text.count("못")
    counts["할 수 있다, 가능"] = len(MODALITY.findall(text))
    counts["당위(해야, 필요)"] = len(DEONTIC.findall(text))
    return counts


def marker_diff(before, after, strict_only=False):
    """'부정 1->0, 예정 1->0' or ''. strict_only leaves out the obligation group, which a
    legitimate fix may change (것이 중요합니다 -> 해야 합니다)."""
    old_m, new_m = meaning_markers(before), meaning_markers(after)
    keys = [k for k in sorted(set(old_m) | set(new_m)) if old_m[k] != new_m[k]]
    if strict_only:
        keys = [k for k in keys if not k.startswith("당위")]
    return ", ".join("%s %d->%d" % (k, old_m[k], new_m[k]) for k in keys)


def pair_diff(before, after):
    """(fact problem or '', marker problem or '') between an original and its correction, over
    the whole text."""
    old, new = Counter(FACT.findall(before)), Counter(FACT.findall(after))
    missing, added = sorted((old - new).elements()), sorted((new - old).elements())
    fact = ""
    if missing or added:
        fact = "numbers or ASCII tokens differ from the original; missing %s, added %s" % (missing[:10], added[:10])
    return fact, marker_diff(before, after, strict_only=True)


def register_of(text):
    """Majority sentence ending of the prose: '합니다', '해요', '개조' (~함, ~음), '다' or ''."""
    votes = Counter()
    for line in text.splitlines():
        line = strip_inline(BULLET.sub(r"\1", line)).rstrip("\"')]」』 ")
        if FENCE.match(line) or HEADING.match(line) or not HANGUL.search(line):
            continue
        for s in re.split(r"(?<=[.!?])\s+", line):
            s = s.rstrip(".!? ")
            if not s or not HANGUL.match(s[-1]):
                continue
            if re.search(r"(니다|니까|세요|십시오)$", s):
                votes["합니다"] += 1
            elif re.search(r"[요죠]$", s):
                votes["해요"] += 1
            elif s.endswith("다"):
                votes["다"] += 1
            elif (ord(s[-1]) - 0xAC00) % 28 == 16:  # final consonant ㅁ: ~함, ~음, ~임
                votes["개조"] += 1
    return votes.most_common(1)[0][0] if votes else ""


def outside_code(text):
    out, in_code = [], False
    for line in text.splitlines():
        if FENCE.match(line):
            in_code = not in_code
            continue
        if not in_code:
            out.append(line)
    return out


def code_blocks(text):
    blocks, cur, in_code = [], [], False
    for line in text.splitlines():
        if FENCE.match(line):
            if in_code:
                blocks.append("\n".join(cur))
                cur = []
            in_code = not in_code
            continue
        if in_code:
            cur.append(line)
    return blocks


def pair_checks(before, after, g, doctype=""):
    """Compare a correction with its original. Returns ([(severity, kind, line, message)], stats).
    Beyond numbers and tokens: code spans and blocks, commit prefix and trailers, layout,
    register, meaning markers line by line, symptoms the correction introduced, and how much
    of the text changed."""
    out, stats = [], {}
    old, new = Counter(FACT.findall(before)), Counter(FACT.findall(after))
    missing, added = sorted((old - new).elements()), sorted((new - old).elements())
    if missing or added:
        out.append(("error", "fact-mismatch", None,
                    "numbers or ASCII tokens differ from the original; missing %s, added %s" % (missing[:10], added[:10])))
    b_lines, a_lines = outside_code(before), outside_code(after)
    b_spans = Counter(m for line in b_lines for m in CODE_SPAN.findall(line))
    a_spans = Counter(m for line in a_lines for m in CODE_SPAN.findall(line))
    if b_spans != a_spans:
        diff = sorted(((b_spans - a_spans) + (a_spans - b_spans)).elements())
        out.append(("error", "code-span", None, "text in backticks must stay byte for byte: %s" % diff[:6]))
    if code_blocks(before) != code_blocks(after):
        out.append(("error", "code-block", None, "a fenced code block was changed, added or removed"))
    if kdb.resolve_doctype(g, doctype) == "commit":
        bp, ap_ = COMMIT_PREFIX.match(before.lstrip()), COMMIT_PREFIX.match(after.lstrip())
        if (bp.group(0) if bp else "") != (ap_.group(0) if ap_ else ""):
            out.append(("error", "commit-prefix", 1, "the 'type(scope):' prefix must stay as it is: %r -> %r" % (
                bp.group(0) if bp else "", ap_.group(0) if ap_ else "")))
        bt = Counter(x.strip() for x in before.splitlines() if COMMIT_TRAILER.match(x.strip()))
        at = Counter(x.strip() for x in after.splitlines() if COMMIT_TRAILER.match(x.strip()))
        if bt != at:
            out.append(("error", "commit-trailer", None, "trailer lines (Co-authored-by, Fixes, Refs ...) must stay as they are"))

    def shape(lines):
        return (sum(1 for x in lines if HEADING.match(x)), sum(1 for x in lines if BULLET.match(x)),
                sum(1 for x in lines if x.lstrip().startswith("|")))
    if shape(b_lines) != shape(a_lines):
        out.append(("warn", "layout", None, "headings, bullets or table rows were added or removed (%s -> %s): "
                    "keep the layout" % ("/".join(map(str, shape(b_lines))), "/".join(map(str, shape(a_lines))))))
    rb, ra = register_of("\n".join(b_lines)), register_of("\n".join(a_lines))
    if rb and ra and rb != ra:
        out.append(("warn", "register-changed", None, "the register moved from ~%s to ~%s: keep the author's" % (rb, ra)))

    b_body, a_body = [x for x in b_lines if x.strip()], [x for x in a_lines if x.strip()]
    if len(b_body) == len(a_body):  # same lines: compare one by one, so a loss cannot hide behind a gain elsewhere
        no_of = [i for i, x in enumerate(after.splitlines(), 1) if x.strip() and not FENCE.match(x)]
        for i, (b, a) in enumerate(zip(b_body, a_body)):
            d = marker_diff(b, a)
            if d:
                out.append(("warn", "meaning-marker", no_of[i] if i < len(no_of) and len(no_of) == len(a_body) else None,
                            "negation, modality, certainty or status words changed (%s); make sure the meaning stayed "
                            "the same, or put the original sentence back" % d))
    else:
        d = marker_diff("\n".join(b_body), "\n".join(a_body))
        if d:
            out.append(("warn", "meaning-marker", None, "negation, modality, certainty or status words changed (%s); "
                        "make sure the meaning stayed the same" % d))

    b_text, a_text = "\n".join(b_lines), "\n".join(a_lines)
    grew = []
    for sym, sdef in g["symptoms"].items():
        nb, na = len(kdb.detect(sdef, b_text)), len(kdb.detect(sdef, a_text))
        if na > nb:
            grew.append("%s %d->%d" % (sym, nb, na))
    if grew:
        out.append(("warn", "injected", None, "the correction introduced symptoms the original did not have: %s" % ", ".join(grew)))
    if len(before) <= 20000 and len(after) <= 20000:
        rate = 1 - difflib.SequenceMatcher(None, before, after, autojunk=False).ratio()
        stats["change_rate"] = round(rate, 3)
        b_sents = kdb.split_sentences(b_text)
        if b_sents:
            stats["sentences_touched"] = round(sum(1 for x in b_sents if x not in after) / len(b_sents), 3)
        if rate >= OVEREDIT_RATE and len(before) >= OVEREDIT_MIN_CHARS:
            out.append(("warn", "over-edit", None, "%d%% of the text changed: leave natural sentences word for word and "
                        "fix only what fails" % round(rate * 100)))
    return out, stats


def parse(lines, first_heading=""):
    """Rows (lineno, kind, text, heading trail) for every line outside code, tables and comments.
    kind: 'text', 'bullet' or 'blank'. The trail is 'H1 > H2 > H3' of the headings above the line."""
    rows, stack = [], []
    if first_heading:
        stack = [(0, h) for h in first_heading.split(kdb.HEADING_SEP) if h.strip()]
    in_code = in_comment = False
    for no, raw in enumerate(lines, 1):
        line = raw.rstrip("\n")
        if FENCE.match(line):
            in_code = not in_code
            continue
        if in_code:
            continue
        if in_comment or "<!--" in line:
            in_comment = "-->" not in line
            continue
        trail = kdb.HEADING_SEP.join(h for _, h in stack)
        m = HEADING.match(line)
        if m:
            level = len(m.group(1))
            stack = [(lv, h) for lv, h in stack if lv < level]  # level 0: headings given by the caller
            stack.append((level, strip_inline(m.group(2))))
            rows.append((no, "heading", strip_inline(m.group(2)), trail))
            continue
        if line.lstrip().startswith("|") or not line.strip():
            rows.append((no, "blank", "", trail))
            continue
        m = BULLET.match(line)
        if m:
            rows.append((no, "bullet", strip_inline(m.group(1)), trail))
        else:
            rows.append((no, "text", strip_inline(line.lstrip("> ")), trail))
    return rows


def prose_sentences(rows):
    """Join consecutive text lines into paragraphs; return [(first line, trail, sentence)]."""
    out, para, start, trail = [], [], None, ""
    for no, kind, text, tr in rows + [(None, "blank", "", "")]:
        if kind == "text":
            if not para:
                start, trail = no, tr
            para.append(text)
            continue
        if para:
            for s in re.split(r"(?<=[.!?])\s+", " ".join(para)):
                if s.strip():
                    out.append((start, trail, s.strip()))
        para = []
    return out


def lint(source, g, doctype="", before=None, heading="", learned=None, top=60, name="<text>"):
    """Check `source`. `before` is the original when checking a correction. Returns a dict with
    errors, warnings and kept (symptoms the tree says to leave alone)."""
    lines = source.splitlines()
    rows = parse(lines, heading)
    errors, warnings, kept = [], [], []
    stats = Counter()
    branch_of = {}

    def branch(trail):
        if trail not in branch_of:
            branch_of[trail] = kdb.resolve_branch(g, doctype, trail)
        return branch_of[trail]

    eff_of = {}

    def rx_for(trail, sym):
        b = branch(trail)
        if b not in eff_of:
            eff_of[b] = kdb.effective(g, b)
        return b, eff_of[b].get(sym)

    def add(sev, kind, no, msg, **extra):
        item = {"kind": kind, "line": no, "message": msg}
        item.update(extra)
        {"error": errors, "warn": warnings, "keep": kept}[sev].append(item)

    def add_symptom(sym, no, trail, matched, hint):
        b, rx = rx_for(trail, sym)
        sname = g["symptoms"].get(sym, {}).get("name", sym)
        if rx is None:
            add("warn", "symptom", no, "'%s' -> %s: %s (처방 없음, 판단해서)" % (matched, sname, hint or "-"),
                symptom=sym, rx=None, action=None, branch=b, match=matched)
        elif rx.get("action") == "그대로":
            add("keep", "symptom", no, "'%s' -> %s [그대로] %s" % (matched, rx["id"], rx.get("method", "")),
                symptom=sym, rx=rx["id"], action="그대로", branch=b, match=matched)
        else:
            add("warn", "symptom", no, "'%s' -> %s [고침] %s" % (matched, rx["id"], hint or rx.get("method", "")),
                symptom=sym, rx=rx["id"], action=rx.get("action"), branch=b, match=matched)

    for msg in (learned or {}).get("problems", []):
        add("warn", "learned-rule", None, msg)
    personal = (learned or {}).get("rules", [])
    trail_at = {no: trail for no, _, _, trail in rows}
    long_sym = next((k for k, v in g["symptoms"].items() if v.get("max_len")), None)
    for no, raw in enumerate(lines, 1):
        if no not in trail_at:  # code block, comment
            continue
        trail = trail_at[no]
        for w in g["words"]:
            for m in kdb.rx_compile(w["detect"]).finditer(raw):
                add("error" if w.get("severity", "error") == "error" else "warn", "avoid-word", no,
                    "'%s' -> %s" % (m.group(0), w.get("instead", "")), word=w.get("title", ""), match=m.group(0))
        for rx, title in personal:
            for m in rx.finditer(raw):
                add("error", "learned-rule", no, "'%s' -> %s" % (m.group(0), title), match=m.group(0))
        for sym, sdef in g["symptoms"].items():
            for _, _, matched, hint in kdb.detect(sdef, raw):
                add_symptom(sym, no, trail, matched.strip(" ,."), hint)

    bullets = [(no, text, trail) for no, kind, text, trail in rows if kind == "bullet"]
    for no, text, trail in bullets:
        body = re.sub(r"(\s*\([^()]*\))+\s*$", "", text).rstrip(" .")
        if len(body) < 4 or body.endswith(":"):
            continue
        stats["bullets"] += 1
        if len(text) > LONG_BULLET:
            stats["long_bullets"] += 1
            add("warn", "long-bullet", no, "%d chars, split into a parent and sub-bullets: %s..." % (len(text), text[:30]))

    plain, polite = [], []
    for no, trail, s in prose_sentences(rows):
        stats["prose_sentences"] += 1
        tail = s.rstrip("\"')]」』 ")
        if POLITE_END.search(tail):
            polite.append((no, s))
        elif PLAIN_END.search(tail):
            plain.append((no, s))
        if long_sym and kdb.is_long(g["symptoms"][long_sym], s):
            stats["long_sentences"] += 1
            add_symptom(long_sym, no, trail, s[:30] + "...", "%d자" % len(s))
    stats["plain"], stats["polite"] = len(plain), len(polite)
    if plain and polite:
        minority = polite if len(polite) < len(plain) else plain
        eg = "; ".join("line %s: %s..." % (n, s[:30]) for n, s in minority[:2])
        add("warn", "register-mixed", minority[0][0],
            "prose mixes ~다 (%d) and ~합니다 (%d); e.g. %s" % (len(plain), len(polite), eg))

    if before is not None:
        found, pstats = pair_checks(before, source, g, doctype)
        for sev, kind, no, msg in found:
            add(sev, kind, no, msg)
        stats.update(pstats)

    words, pairs = Counter(), Counter()
    for _, kind, text, _ in rows:
        if kind in ("blank", "heading"):
            continue
        stems = []
        for tok in re.findall(r"\S+", text):
            tok = re.sub(r"^[^\w가-힣]+|[^\w가-힣]+$", "", tok)
            if not HANGUL.search(tok):
                stems.append(None)
                continue
            stem = JOSA.sub("", tok) if len(tok) > 2 else tok
            stems.append(stem)
            words[stem] += 1
        for a, b in zip(stems, stems[1:]):
            if a and b:
                pairs["%s %s" % (a, b)] += 1
    return {
        "file": name, "doctype": kdb.resolve_doctype(g, doctype),
        "errors": errors, "warnings": warnings, "kept": kept, "stats": dict(stats),
        "vocab": {"words": words.most_common(top), "pairs": [p for p in pairs.most_common(top // 2) if p[1] > 1]},
    }


def split_pair(source):
    parts = re.split(r"^[ \t]*%s[ \t]*\r?$" % re.escape(PAIR_MARK), source, maxsplit=1, flags=re.M)
    if len(parts) != 2:
        return None, source
    return parts[0], re.sub(r"^\r?\n", "", parts[1], count=1)


def load_learned(cfg):
    _, rules, bad = kdb.load_personal(kdb.personal_rules_path(cfg))
    return {"rules": rules, "problems": bad}


def headings_in(source, given=""):
    """Section headings in the text, in order, after any heading the caller gave for a fragment."""
    out = [h for h in kdb.split_headings(given)[::-1]]
    for _, kind, text, _ in parse(source.splitlines()):
        if kind == "heading" and text not in out:
            out.append(text)
    return out


def hit_prescriptions(r, g):
    """Prescriptions behind the symptoms found, once each, in the order they were first found."""
    out = []
    for i in r["warnings"] + r["kept"]:
        if i.get("kind") != "symptom" or not i.get("rx") or any(x["id"] == i["rx"] for x in out):
            continue
        item = kdb.effective(g, i["branch"]).get(i["symptom"])
        if item:
            out.append(item)
    return out


def branch_lines(d):
    """'[단락] 제목 "..." -> pr/change (...)' for every heading in the text."""
    out = []
    for h in d["headings"]:
        if h["known"]:
            out.append("[단락] 제목 \"%s\" -> %s (%s)" % (h["heading"], h["branch"], " > ".join(h["names"])))
        else:
            out.append("[단락] 제목 \"%s\" -> 모름: %s 처방을 적용" % (h["heading"], d["base"] or "뿌리"))
    return out


def guide_lines(r, d, g):
    """The guidelines that govern this text, for --guide: personal rules, guards, then the full
    prescription (with its example) only for symptoms that were found and one line for every other
    prescription. kdb.py show prints the whole tree instead."""
    out = []
    if d["personal"]["text"]:
        out.append("\n## 개인 규칙 (가장 우선)\n%s" % d["personal"]["text"])
    out.append("\n## 지킬 것 (잠금: 어떤 처방도 덮지 못함)")
    for gd in d["guards"]:
        line = "- %s %s: %s" % (gd["id"], gd.get("name", ""), gd.get("method", ""))
        for ex in gd.get("examples", []):
            line += "\n    예: %s" % ex
        out.append(line)
    hits = hit_prescriptions(r, g)
    if hits:
        out.append("\n## 걸린 증상의 처방 ([고침]은 이렇게 고치고, [그대로]는 두기)")
        out += [kdb._rx_line(g, item) for item in hits]
    hit_ids = {item["id"] for item in hits}
    rest = [v for v in d["rx"] if v["id"] not in hit_ids]
    for items in d["deeper"].values():
        rest += [v for v in items if v["id"] not in hit_ids and v not in rest]
    if rest:
        out.append("\n## 그 밖의 처방 (점검기가 못 잡는 곳도 있으니 글에 보이면 이대로)")
        for v in rest:
            name = g["symptoms"].get(v["id"].rsplit("/", 1)[-1], {}).get("name", "")
            out.append("- %s [%s] %s: %s" % (v["id"], v.get("action", "?"), name, v.get("method", "")))
    return out


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", help="text or Markdown file, or - for stdin")
    ap.add_argument("--doctype", default="", help="document type slug or name (pr, design, defect, ...)")
    ap.add_argument("--heading", default="", help="heading above the text when the text is a fragment")
    ap.add_argument("--pair", action="store_true", help="input is the original, a line %s, then the corrected text" % PAIR_MARK)
    ap.add_argument("--before", metavar="ORIGINAL", help="check FILE as a correction of this original file (for long texts)")
    ap.add_argument("--guide", action="store_true",
                    help="also print the guidelines that govern this text (guards, the prescriptions found in full, "
                         "the rest one line each), so one call replaces kdb.py show")
    ap.add_argument("--words", action="store_true",
                    help="print the word frequency list even for a short text (always printed from %d lines)" % WORDS_MIN_LINES)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--top", type=int, default=40)
    a = ap.parse_args(argv)
    if a.file == "-":
        source = sys.stdin.buffer.read().decode("utf-8-sig")
    else:
        with open(a.file, encoding="utf-8-sig") as f:
            source = f.read()
    before = None
    if a.before:
        with open(a.before, encoding="utf-8-sig") as f:
            before = f.read()
    elif a.pair:
        before, source = split_pair(source)
        if before is None:
            sys.exit("--pair: no line '%s' between the original and the corrected text" % PAIR_MARK)
    cfg = kdb.load_config()
    g, info = kdb.load_guidelines(cfg)
    r = lint(source, g, a.doctype, before, a.heading, load_learned(cfg), a.top, "<stdin>" if a.file == "-" else a.file)
    r["guidelines"] = info
    d = kdb.build_show(g, info, a.doctype, headings_in(source, a.heading), cfg) if a.guide else None
    if a.json:
        if d:
            r["guide"] = d
        print(json.dumps(r, ensure_ascii=False, indent=1))
    else:
        print("ko_lint: %s (지침: %s, 문서 유형: %s)" % (r["file"], kdb.label(info), r["doctype"] or "모름"))
        if d:
            print("\n".join(branch_lines(d)))
        print("errors: %d, warnings: %d, kept: %d, stats: %s" % (len(r["errors"]), len(r["warnings"]), len(r["kept"]), r["stats"]))
        for sev, items in (("error", r["errors"]), ("warn", r["warnings"]), ("keep", r["kept"])):
            for i in items:
                print("[%s] %s (line %s): %s" % (sev, i["kind"], i["line"], i["message"]))
        if d:
            print("\n".join(guide_lines(r, d, g)))
        if a.words or sum(1 for x in source.splitlines() if x.strip()) >= WORDS_MIN_LINES:
            print("--- vocabulary: scan for coined terms, purist words, literal idioms")
            print("words:", " ".join("%s(%d)" % (w, c) for w, c in r["vocab"]["words"]))
            print("pairs:", " ".join("%s(%d)" % (w, c) for w, c in r["vocab"]["pairs"]))
    sys.exit(1 if r["errors"] else 0)


if __name__ == "__main__":
    main()
