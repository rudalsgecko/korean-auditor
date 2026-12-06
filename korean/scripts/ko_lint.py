#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ko_lint.py: mechanical check of Korean text against the guideline tree (standard library only).

    ko_lint.py FILE|- [--doctype pr] [--heading "변경 사항"] [--json] [--top N]
    ko_lint.py - --pair [--doctype pr]     original, a line '<<<AFTER>>>', then the corrected text
    ko_lint.py AFTER --before ORIGINAL     the same check on two files, for long texts
    ... --restore | --restore-to PATH      with --pair or --before: put back the original sentence
                                           wherever the correction lost a meaning marker

The banned words and the symptom regexes come from the guideline tree in guidelines/,
not from this script. Each finding names the prescription that governs it at the place where
it was found, e.g. `pr/change/purpose-frame`. Text in backticks, in quotes and in '>' quote
lines is locked by the guards, so no word or symptom is reported there.

    error  banned words, the user's personal rules, and under --pair a changed number, ASCII
           token, backtick span, quoted text, code block, or (commit messages) prefix or trailer
    warn   a symptom whose prescription says 고침 (or that has no prescription yet), long
           sentences and bullets, mixed registers, and under --pair changed negation, modality,
           certainty or status words (sentence by sentence, original and correction side by side),
           a changed register or layout, symptoms the correction introduced, and a correction that
           rewrote 30% or more of a longer text
    keep   a symptom whose prescription at this branch says 그대로: leave the text as it is

--restore pairs the sentences of the original and the correction. Where a pair is sure (one
sentence to one, similar, the same numbers and ASCII tokens, nothing dropped or added next to it)
and the correction lost a class of marker (negation, 못, obligation, possibility, a hedge, 아직 or
예정, from one or more to none; or 확인 turned into 추정, 완료 into 예정), the original sentence goes
back. Rewording inside a class (가능성이 있다 -> 수 있다) and 확인 or 완료 said in another word are only
reported, and so are pairs that are not sure. With --restore the restored text follows a line
'<<<RESTORED>>>' at the end of the output; --restore-to PATH writes it there instead. The corrected
file itself is fine as PATH: it is rewritten only when something was restored, and each line keeps
its line ending and the file its BOM. The findings are those of the restored text.

Exit code 1 when there are errors. Ported from check_report.py of the korean-report skill. The
pair checks for code spans, commit prefix and trailers, register, over-editing and introduced
symptoms, the sentence alignment and --restore follow epoko77-ai/im-not-ai (MIT, Copyright (c)
2026 epoko77-ai); the quoted-text check follows choconyam/humanizer-ko (MIT, Copyright (c) 2025
Siqi Chen).
"""
import argparse
import codecs
import difflib
import json
import math
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kdb  # noqa: E402

LONG_BULLET = 120  # characters, about two lines
WORDS_MIN_LINES = 20  # below this the word list mostly repeats the text back
PAIR_MARK = "<<<AFTER>>>"
RESTORE_MARK = "<<<RESTORED>>>"
# Negation, modality, certainty and status words: a correction that changes them may change the
# meaning. 못 is counted apart from 않: "하지 않았다" (chose not to) != "하지 못했다" (could not).
# Short negation 안 counts only as a word of its own before another word (재현 안 됨, 안 했다) or glued to any
# syllable of 되 or 돼 (안됩니다, 안된, 안될, 안돼, 안됐다), so that 안에서, 안정, 방안, 제안, 1안 and A안 do not. The other 안
# (inside) also stands alone before a noun (괄호 안 내용, 상자 안 물건); a regex cannot tell a noun from a verb,
# so the nouns that commonly follow it are listed. None of them begins a verb. A noun that is not listed
# still counts as a negation: a miss here would hide a flipped meaning, a false hit only keeps the
# author's words.
# 없애다 (remove: 없애고, 없앤, 없앴다) is a verb of its own, not a negation.
INSIDE = ("내용|변수|코드|값|요소|항목|문자|글자|텍스트|데이터|파일|숫자|부분|영역|물건|공간|조건|표현식|객체|함수|메서드|"
          "주석|이름|인자|인수|매개변수|목록|배열|원소|노드|태그|속성|필드|버튼|메뉴|이미지|주소|경로|옵션|프로세스|스레드|쪽")
NEGATION = re.compile(r"않|없(?![애앤앨앴앰앱])|아니(?!라)|(?<![가-힣0-9A-Za-z])안(?=\s+(?!(?:%s))[가-힣]|[돼-됗되-됳])" % INSIDE)
MODALITY = re.compile(r"수(?:도|는|가)? ?(?:있|없)|가능(?!성)")
# Hedges are counted in their predicate forms (것으로 예상, 판단됩니다, 원인으로 보입니다), as im-not-ai
# does, so that the nouns 예상 시간 and 판단 기준 do not count.
CERTAINTY = re.compile(r"추정|확인|가능성|아직|아마|확실|것으로 보|듯|것 같|예정|완료|계획"
                       r"|것으로 (?:예상|판단|전망|추측|알려)|(?:예상|판단|전망|추측)(?:된다|됩니다|됨)"
                       r"|으?로 보(?:인다|입니다|임)")
# Obligation: 해야 한다, 필요가 있다, 필요합니다. 분야 and 시야 are nouns, not ~야 하다; 필요한 경우 is a
# condition, not an obligation.
DEONTIC = re.compile(r"(?<![분시])야\s?(?:한다|합니다|함|해요|하며|하므로|하지만|하는|할|했)|야만|필요가 있"
                     r"|필요(?:하|합|해|했|함(?![가-힣]))")
NEG_KEY, CAN_KEY, MUST_KEY = "부정(안, 않, 없, 아니)", "할 수 있다, 가능", "당위(해야, 필요)"
# For --restore, words that say the same count as one class, so rewording inside a class is no loss
# (가능성이 있다 -> 수 있다, 것 같다 -> 추정된다, 계획입니다 -> 예정입니다). The classes follow the guards:
# negation, 못, obligation, possibility and hedges may not disappear (guard-negation, guard-certainty),
# and 예정 may not become done (guard-status). 확인, 확실 and 완료 are everyday words whose loss alone is
# often plain rewording (확인했다 -> 점검했다, 완료했다 -> 마쳤다); they put the sentence back only when
# the opposite arrives with the loss (확인 -> 추정, 완료 -> 예정), which is the swap the guards forbid.
HEDGE = re.compile(r"추정|아마|듯(?!이)|것 같|것으로 (?:보|예상|판단|전망|추측|알려)|(?:예상|판단|전망|추측)(?:된다|됩니다|됨)"
                   r"|으?로 보(?:인다|입니다|임)")
PLANNED = re.compile(r"예정|계획(?=입니다|이다|임|이며|이고|이었|이라|인데)")  # 배포 계획을 세웠다 is a noun
STRONG = ("부정", "못", "당위", "가능", "추정", "예정", "아직")
SWAP = {"확인": "추정", "완료": "예정"}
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
# Quoted text stays as it is (guard-tokens): UI strings, error messages, quoted words. Only spans that
# hold Hangul count (ASCII in quotes is already fact-mismatch's), and a span never crosses a line. A
# straight quote opens and closes only next to a non-alphanumeric, so that don't and user's do not pair,
# and a straight single quote before two digits and 년 is an abbreviated year ('24년), not an opening quote.
QUOTE_PAIRS = (("“", "”"), ("‘", "’"), ("「", "」"), ("『", "』"), ('"', '"'), ("'", "'"))


def _quote_rx(o, c):
    edge = o == c
    year = "(?!\\d{2}년)" if o == "'" else ""
    return "%s%s%s[^%s\\n]{1,300}%s%s" % ("(?<![A-Za-z0-9])" if edge else "", re.escape(o), year, re.escape(o + c),
                                         re.escape(c), "(?![A-Za-z0-9])" if edge else "")


QUOTE = re.compile("|".join(_quote_rx(o, c) for o, c in QUOTE_PAIRS))
QUOTE_LINE = re.compile(r"^\s*>")
ALERT_LINE = re.compile(r"^\s*>\s*\[!\w+\]")  # GitHub alert ('> [!NOTE]'): the author's own text
MASK = "▯"  # stands in for locked text: not a letter, digit or space, so no regex matches it
LEAD = re.compile(r"^\s*(?:(?:#{1,6}|[-*+]|\d+[.)])\s+)?")
SENT_END = re.compile(r"(?<=[.!?])\s+")
# Sentence alignment (Needleman-Wunsch with merge and split steps over character-bigram Dice
# similarity, as in restore_modality.py of im-not-ai). Bigrams rather than words because josa and
# endings stick to the stem: a light correction of the same sentence scores about 0.5, an unrelated
# sentence near 0. A merge or split must pay for itself, or a deleted sentence would read as merged.
GAP = -0.4
MERGE_COST = 0.1  # per sentence joined
MAX_JOIN = 3  # sentences merged into one, or one split into
# A one-to-one pair is sure enough to restore when its plain (unweighted) Dice similarity reaches this
# and its numbers and ASCII tokens are the same (10번 is not 11번). Below, it may be an alignment
# artefact: report, do not restore. Upstream measured 0.48 for a light correction, 0 for unrelated text.
MIN_PAIR_SIM = 0.35
ALIGN_MAX = 10000  # cells of the alignment table for one changed region; beyond it only a band is filled
MAX_MARKER_WARNINGS = 20
SHOW = 150  # characters of a sentence shown in a warning


def strip_inline(text):
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # links
    return text.replace("**", "").replace("__", "").replace("`", "").strip()


def meaning_markers(text):
    """Certainty and status words one by one; negation, modality and obligation as groups
    (가능 -> 수 있 is fine)."""
    counts = Counter(CERTAINTY.findall(text))
    counts[NEG_KEY] = len(NEGATION.findall(text))
    counts["못"] = text.count("못")
    counts[CAN_KEY] = len(MODALITY.findall(text))
    counts[MUST_KEY] = len(DEONTIC.findall(text))
    return counts


def marker_diff(before, after):
    """'부정 1->0, 예정 1->0' or ''."""
    old_m, new_m = meaning_markers(before), meaning_markers(after)
    keys = [k for k in sorted(set(old_m) | set(new_m)) if old_m[k] != new_m[k]]
    return ", ".join("%s %d->%d" % (k, old_m[k], new_m[k]) for k in keys)


def marker_classes(text):
    """Marker counts by class, for --restore: words that say the same are counted together."""
    m = meaning_markers(text)
    return {"부정": m[NEG_KEY], "못": m["못"], "당위": m[MUST_KEY], "가능": m[CAN_KEY] + m["가능성"],
            "추정": len(HEDGE.findall(text)), "예정": len(PLANNED.findall(text)), "아직": m["아직"],
            "확인": m["확인"] + m["확실"], "완료": m["완료"]}


def lost_markers(before, after):
    """Classes the original has and the correction has none of: the losses that put a sentence back.
    Fewer of a repeated word (확인 2->1), a new word, or rewording inside a class is not a loss. 확인 and
    완료 count only when the opposite arrives with the loss ('확인 -> 추정', '완료 -> 예정')."""
    old, new = marker_classes(before), marker_classes(after)
    lost = [k for k in STRONG if old[k] and not new[k]]
    return lost + ["%s -> %s" % (k, o) for k, o in SWAP.items() if old[k] and not new[k] and new[o] > old[o]]


# ----------------------------------------------------------------- locked text

def quote_lines(lines):
    """Indexes of the '>' lines that quote someone else's text, which guard-layout locks. A GitHub
    alert block ('> [!NOTE]') is the author's own text and stays out, and so does code."""
    out, in_code, alert = set(), False, False
    for i, line in enumerate(lines):
        if FENCE.match(line):
            in_code = not in_code
            continue
        if in_code:
            continue
        if not QUOTE_LINE.match(line):
            alert = False
            continue
        alert = alert or bool(ALERT_LINE.match(line))
        if not alert:
            out.add(i)
    return out


def blank(line, spans):
    """The line with each (start, end) span replaced by as many MASK characters."""
    for s, e in spans:
        line = line[:s] + MASK * (e - s) + line[e:]
    return line


def protected_spans(line):
    """(start, end) of the backtick spans and the quoted Korean in a line, in order."""
    spans = [m.span() for m in CODE_SPAN.finditer(line)]
    rest = blank(line, spans)
    spans += [m.span() for m in QUOTE.finditer(rest) if HANGUL.search(m.group(0))]
    return sorted(spans)


def prose_lines(text):
    """[(index, line)] of the lines outside fenced code."""
    out, in_code = [], False
    for i, line in enumerate(text.splitlines()):
        if FENCE.match(line):
            in_code = not in_code
            continue
        if not in_code:
            out.append((i, line))
    return out


def quoted(text):
    """Counter of the Korean in quotes (the text inside, whatever the quote marks) and of the Korean
    '>' quote lines, outside code."""
    out = Counter()
    qs = quote_lines(text.splitlines())
    for i, line in prose_lines(text):
        if i in qs:
            body = re.sub(r"^\s*(?:>\s*)+", "", line).rstrip()
            if HANGUL.search(body):
                out["> " + body] += 1
            continue
        rest = blank(line, [m.span() for m in CODE_SPAN.finditer(line)])
        for m in QUOTE.finditer(rest):
            inner = line[m.start() + 1:m.end() - 1].strip()
            if HANGUL.search(inner):
                out[inner] += 1
    return out


# ----------------------------------------------------------------- sentence pairs

def sentence_units(text):
    """[(line index, start, end, sentence)] for the prose outside code and quote lines, cut at
    . ! ? and a space, but never inside backticks or quotes. A list or heading marker is left out."""
    out = []
    qs = quote_lines(text.splitlines())
    for i, line in prose_lines(text):
        if i in qs or not line.strip():
            continue
        pos = LEAD.match(line).end()
        for m in SENT_END.finditer(blank(line, protected_spans(line)), pos):
            if line[pos:m.start()].strip():
                out.append((i, pos, m.start(), line[pos:m.start()]))
            pos = m.end()
        end = len(line.rstrip())
        if line[pos:end].strip():
            out.append((i, pos, end, line[pos:end]))
    return out


def bigrams(s, idf=None):
    """Character bigrams of the letters and digits, each weighted by idf when given."""
    c = "".join(ch for ch in s if ch.isalnum())
    out = Counter(c[i:i + 2] for i in range(len(c) - 1))
    if idf:
        out = Counter({k: v * idf.get(k, 1.0) for k, v in out.items()})
    return out


def idf_of(sentences):
    """Weight of each bigram: log((N + 1) / df) over the sentences of both texts. Endings that most
    sentences share (습니, 니다, 했습) weigh almost nothing, so two sentences pair on what they say,
    not on how they end."""
    df = Counter(k for s in sentences for k in set(bigrams(s)))
    return {k: math.log((len(sentences) + 1) / v) for k, v in df.items()}


def dice(a, b):
    """Dice similarity of two (weighted) bigram Counters, 0 to 1."""
    total = sum(a.values()) + sum(b.values())
    return 2 * sum((a & b).values()) / total if total else 0.0


def similarity(x, y, idf=None):
    return dice(bigrams(x, idf), bigrams(y, idf))


def band(n, m):
    """Half-width of the band around the diagonal for an n x m alignment, or None to fill the whole
    table. The band keeps to the ALIGN_MAX budget and is wide enough to stay connected."""
    return max(10, ALIGN_MAX // (2 * max(n, m)), -(-m // n) + 2) if n * m > ALIGN_MAX else None


def align_table(bs, as_, idf=None):
    """Score and back-pointer tables of the alignment: one dict per row, holding only the cells that
    were reached, so memory follows the band and not n * m."""
    n, m = len(bs), len(as_)
    w = band(n, m)

    def runs(units):
        """runs[k][i]: bigrams of the k units ending at unit i (1-based, as in the table)."""
        one = [Counter()] + [bigrams(u[3], idf) for u in units]
        out = {1: one}
        for k in range(2, MAX_JOIN + 1):
            out[k] = [None] * k + [out[k - 1][i - 1] + one[i] for i in range(k, len(units) + 1)]
        return out
    rb, ra = runs(bs), runs(as_)
    score, back = [{} for _ in range(n + 1)], [{} for _ in range(n + 1)]
    score[0][0] = 0.0
    for i in range(n + 1):
        c = i * m // n
        row = score[i]
        for j in range(max(0, c - w), min(m, c + w) + 1) if w else range(m + 1):
            if i == j == 0:
                continue
            cand = []  # (score, di, dj); a step from a cell outside the band is skipped
            if i and j in score[i - 1]:
                cand.append((score[i - 1][j] + GAP, 1, 0))
            if j and j - 1 in row:
                cand.append((row[j - 1] + GAP, 0, 1))
            if i and j:
                if j - 1 in score[i - 1]:
                    cand.append((score[i - 1][j - 1] + dice(rb[1][i], ra[1][j]), 1, 1))
                for k in range(2, MAX_JOIN + 1):
                    if i >= k and j - 1 in score[i - k]:
                        cand.append((score[i - k][j - 1] + dice(rb[k][i], ra[1][j]) - MERGE_COST * (k - 1), k, 1))
                    if j >= k and j - k in score[i - 1]:
                        cand.append((score[i - 1][j - k] + dice(rb[1][i], ra[k][j]) - MERGE_COST * (k - 1), 1, k))
            if cand:
                row[j], di, dj = max(cand)
                back[i][j] = (di, dj)
    return score, back


def align(bs, as_, idf=None):
    """Pair two runs of sentence units. Returns [(original units, corrected units)]: one to one, up to
    MAX_JOIN to one (merged), one to up to MAX_JOIN (split), or one side empty (dropped or added).
    A run of more than ALIGN_MAX cells is aligned in a band around the diagonal, so a long run of
    changed sentences is still paired sentence by sentence."""
    n, m = len(bs), len(as_)
    if not n or not m:
        return [([b], []) for b in bs] + [([], [a]) for a in as_]
    score, back = align_table(bs, as_, idf)
    if m not in score[n]:  # cannot happen with a connected band; never pair blindly
        return [([b], []) for b in bs] + [([], [a]) for a in as_]
    out, i, j = [], n, m
    while i or j:
        di, dj = back[i][j]
        out.append((list(bs[i - di:i]), list(as_[j - dj:j])))
        i, j = i - di, j - dj
    return out[::-1]


def marker_groups(before, after):
    """Sentence groups whose negation, modality, obligation, certainty or status words differ, in the
    order of the correction. Sentences that did not change anchor the alignment, so only the runs
    between them are paired. Each group: {'b', 'a' (units), 'line' (1-based line in the correction or
    None), 'b_line', 'diff', 'lost', 'why', 'sure'}; 'sure' means put the original sentence back."""
    bu, au = sentence_units(before), sentence_units(after)
    sm = difflib.SequenceMatcher(None, [u[3].strip() for u in bu], [u[3].strip() for u in au], autojunk=False)
    idf = idf_of([u[3] for u in bu + au])
    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        pairs = align(bu[i1:i2], au[j1:j2], idf)
        for k, (bs, as_) in enumerate(pairs):
            bt, at = " ".join(u[3] for u in bs), " ".join(u[3] for u in as_)
            diff = marker_diff(bt, at)
            if not diff:
                continue
            lost = lost_markers(bt, at)
            if not as_:
                why = "dropped"
            elif not bs:
                why = "added"
            elif len(bs) > 1:
                why = "merged"
            elif len(as_) > 1:
                why = "split"
            elif similarity(bt, at) < MIN_PAIR_SIM or Counter(FACT.findall(bt)) != Counter(FACT.findall(at)):
                why = "unlike"  # plain Dice: idf picks the partner, but would call a short or templated pair unlike
            elif any(not p[0] or not p[1] for p in pairs[max(k - 1, 0):k + 2]):
                why = "next to a gap"
            else:
                why = ""
            out.append({"b": bs, "a": as_, "line": as_[0][0] + 1 if as_ else None,
                        "b_line": bs[0][0] + 1 if bs else None, "diff": diff, "lost": lost, "why": why,
                        "sure": bool(lost) and not why})
    return out


WHY = {
    "dropped": "the original sentence is gone from the correction",
    "added": "the correction added this sentence",
    "merged": "original sentences were merged into one",
    "split": "an original sentence was split",
    "unlike": "the pair is too different to be sure it is the same sentence",
    "next to a gap": "a sentence next to it was dropped or added, so it may have been merged or split",
}


def _show(units):
    s = " ".join(u[3].strip() for u in units) or "(none)"
    return s if len(s) <= SHOW else s[:SHOW] + "..."


def marker_message(gr):
    """The warning for one group: what changed, why it was not settled, what to do, and the original and
    corrected sentences side by side."""
    if gr["sure"]:
        todo = "Put the original sentence back (--restore does it)."
    elif gr["why"] == "dropped":
        todo = "Put the sentence back unless a prescription told you to drop it."
    elif gr["why"] == "added":
        todo = "Make sure the sentence does not claim what the original does not."
    elif gr["lost"]:
        todo = "Make sure every original sentence keeps its marker; if not, put the original sentences back."
    else:
        todo = "Make sure the meaning stayed the same."
    head = "%s%s. %s" % (gr["diff"], "; " + WHY[gr["why"]] if gr["why"] else "", todo)
    where = " (original line %s)" % gr["b_line"] if gr["b_line"] and not gr["a"] else ""
    return "%s%s\n    original:  %s\n    corrected: %s" % (head, where, _show(gr["b"]), _show(gr["a"]))


def restore(before, after):
    """Put back the original sentence wherever a sure pair lost a meaning marker: meaning comes before
    removing a tic. Returns (restored text, [{'line', 'markers', 'original', 'corrected'}])."""
    lines = after.splitlines(keepends=True)
    edits, items = {}, []
    for gr in marker_groups(before, after):
        if not gr["sure"]:
            continue
        (i, s, e, text), orig = gr["a"][0], gr["b"][0][3]
        edits.setdefault(i, []).append((s, e, orig))
        items.append({"line": i + 1, "markers": gr["diff"], "original": orig.strip(), "corrected": text.strip()})
    for i, es in edits.items():
        line = lines[i]
        for s, e, orig in sorted(es, reverse=True):
            line = line[:s] + orig + line[e:]
        lines[i] = line
    return "".join(lines), items


def register_of(text):
    """Majority sentence ending of the prose: '합니다', '해요', '개조' (~함, ~음), '다' or ''."""
    votes = Counter()
    lines = text.splitlines()
    qs = quote_lines(lines)  # someone else's words, not the author's register
    for i, line in enumerate(lines):
        line = strip_inline(BULLET.sub(r"\1", line)).rstrip("\"')]」』”’ ")
        if i in qs or FENCE.match(line) or HEADING.match(line) or not HANGUL.search(line):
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
    Beyond numbers and tokens: code spans and blocks, quoted text, commit prefix and trailers,
    layout, register, meaning markers sentence pair by sentence pair, symptoms the correction
    introduced, and how much of the text changed."""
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
    b_q, a_q = quoted(before), quoted(after)
    if b_q != a_q:
        out.append(("error", "quote-span", None, "text in quotes and '>' quote lines (UI strings, error messages, "
                    "quoted words) must stay byte for byte; missing %s, added %s" % (
                        sorted((b_q - a_q).elements())[:6], sorted((a_q - b_q).elements())[:6])))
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

    # sentence pair by sentence pair, so a loss in one sentence cannot hide behind a gain in another
    groups = marker_groups(before, after)
    for n, gr in enumerate(groups):
        if n == MAX_MARKER_WARNINGS:
            out.append(("warn", "meaning-marker", None, "%d more sentence pairs changed negation, modality, certainty "
                        "or status words: compare them with the original yourself" % (len(groups) - n)))
            break
        out.append(("warn", "meaning-marker", gr["line"], marker_message(gr)))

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
    kind: 'text', 'bullet', 'heading', 'quote' (a '>' line quoting someone else, left as it is) or
    'blank'. The trail is 'H1 > H2 > H3' of the headings above the line."""
    rows, stack = [], []
    if first_heading:
        stack = [(0, h) for h in first_heading.split(kdb.HEADING_SEP) if h.strip()]
    in_code = in_comment = False
    qs = quote_lines([x.rstrip("\n") for x in lines])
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
        if no - 1 in qs:
            rows.append((no, "quote", "", trail))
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
    trail_at = {no: trail for no, kind, _, trail in rows if kind != "quote"}
    long_sym = next((k for k, v in g["symptoms"].items() if v.get("max_len")), None)
    for no, raw in enumerate(lines, 1):
        if no not in trail_at:  # code block, comment, quote line
            continue
        trail = trail_at[no]
        # the guards lock text in backticks and quotes: a word found there could not be changed anyway
        raw = blank(raw, protected_spans(raw))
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


def write_like(path, text, like=None):
    """Write text to path in UTF-8 with the BOM and, line by line, the line endings of the file already
    at path (or of the file `like` when path is new). The text was read with universal newlines, and
    restoring changes sentences inside lines, never the number of lines, so line N keeps the ending
    it had: a file that mixes CRLF and LF stays mixed."""
    ref = path if os.path.exists(path) else like
    raw = b""
    if ref and ref != "-" and os.path.isfile(ref):
        with open(ref, "rb") as f:
            raw = f.read()
    seps = re.findall(r"\r\n|\r|\n", raw.decode("utf-8", errors="replace"))
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if len(seps) != len(lines) - 1:  # not the same lines after all: the file's most common ending for every line
        seps = [Counter(seps).most_common(1)[0][0] if seps else "\n"] * (len(lines) - 1)
    data = "".join(x + y for x, y in zip(lines, seps + [""])).encode("utf-8")
    if raw.startswith(codecs.BOM_UTF8):
        data = codecs.BOM_UTF8 + data
    with open(path, "wb") as f:
        f.write(data)


def same_file(a, b):
    return os.path.exists(a) and os.path.exists(b) and os.path.samefile(a, b)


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
    ap.add_argument("--restore", action="store_true",
                    help="with --pair or --before: put back the original sentence wherever a sure sentence pair lost a "
                         "meaning marker, check the restored text, and print it after a line %s at the end" % RESTORE_MARK)
    ap.add_argument("--restore-to", metavar="PATH",
                    help="like --restore, but write the restored text to PATH instead of printing it (the corrected file "
                         "itself is fine: its line endings and BOM are kept)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--top", type=int, default=40)
    a = ap.parse_args(argv)
    if a.file == "-":
        # the same universal newlines a file gets, or CRLF input would print back as \r\r\n on Windows
        source = sys.stdin.buffer.read().decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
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
    restoring, restored = a.restore or bool(a.restore_to), []
    if restoring:
        if before is None:
            sys.exit("--restore needs --pair or --before")
        source, restored = restore(before, source)
    cfg = kdb.load_config()
    g, info = kdb.load_guidelines(cfg)
    r = lint(source, g, a.doctype, before, a.heading, load_learned(cfg), a.top, "<stdin>" if a.file == "-" else a.file)
    r["guidelines"] = info
    if restoring:
        r["restored"] = restored
        # Written only once the check ran, so a failure leaves the file alone. The corrected file itself
        # is rewritten only when something was restored; any other PATH always gets the text.
        if a.restore_to and (restored or a.file == "-" or not same_file(a.restore_to, a.file)):
            write_like(a.restore_to, source, a.file)
            r["restored_to"] = a.restore_to
        elif restored:
            r["restored_text"] = source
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
        for i in restored:
            print("[restored] meaning-marker (line %s): %s; the original sentence is back\n    original:  %s\n"
                  "    yours was: %s" % (i["line"], i["markers"], i["original"], i["corrected"]))
        for sev, items in (("error", r["errors"]), ("warn", r["warnings"]), ("keep", r["kept"])):
            for i in items:
                print("[%s] %s (line %s): %s" % (sev, i["kind"], i["line"], i["message"]))
        if d:
            print("\n".join(guide_lines(r, d, g)))
        if a.words or sum(1 for x in source.splitlines() if x.strip()) >= WORDS_MIN_LINES:
            print("--- vocabulary: scan for coined terms, purist words, literal idioms")
            print("words:", " ".join("%s(%d)" % (w, c) for w, c in r["vocab"]["words"]))
            print("pairs:", " ".join("%s(%d)" % (w, c) for w, c in r["vocab"]["pairs"]))
        if restoring and restored:
            if a.restore_to:
                print("restored text written to %s" % a.restore_to)
            else:
                print(RESTORE_MARK)
                print(source, end="" if source.endswith("\n") else "\n")
        elif restoring and r.get("restored_to"):
            print("restore: no sentence to put back; the corrected text was written to %s as it is" % a.restore_to)
        elif restoring:
            print("restore: no sentence to put back")
    sys.exit(1 if r["errors"] else 0)


if __name__ == "__main__":
    main()
