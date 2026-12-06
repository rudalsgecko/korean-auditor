#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ko_lint.py: mechanical check of Korean text against the guideline tree (standard library only).

    ko_lint.py FILE|- [--doctype pr] [--heading "변경 사항"] [--json] [--top N]
    ko_lint.py - --pair [--doctype pr]     original, a line '<<<AFTER>>>', then the corrected text
    ko_lint.py AFTER --before ORIGINAL     the same check on two files, for long texts

The banned words and the symptom regexes come from the guideline tree in guidelines/,
not from this script. Each finding names the prescription that governs it at the place where
it was found, e.g. `pr/change/purpose-frame`. Text in backticks, in quotes and in '>' quote
lines is locked by the guards, so no word or symptom is reported there.

    error  banned words, the user's personal rules, and under --pair a changed number, ASCII
           token, backtick span, quoted text, code block, or (commit messages) prefix or trailer
    warn   a symptom whose prescription says 고침 (or that has no prescription yet), long
           sentences and bullets, mixed registers, a ~다 or ~해요 sentence in a document type that
           sets its register (PR 설명은 ~합니다), and under --pair the numbered meaning-marker
           candidates (below), a changed register or layout, symptoms the correction introduced, and
           a correction that rewrote 30% or more of a longer text
    keep   a symptom whose prescription at this branch says 그대로: leave the text as it is

--pair pairs the sentences of the original and the correction, also where sentences were merged or
split. Every pair whose meaning markers differ (negation, 못, obligation, possibility, a hedge, 예정
or 아직 counted differently; 확인 or 완료 appearing or disappearing) is a numbered candidate, with the
original and corrected sentences side by side. The script changes no text: a regex counts letters,
not senses (잘못 holds 못, 함수가 있다 holds 수가 있), so whoever corrected the text decides each
candidate: put the original sentence back, or keep the correction for a reason they can name.

Exit code 1 when there are errors. Ported from check_report.py of the korean-report skill. The
pair checks for code spans, commit prefix and trailers, register, over-editing and introduced
symptoms, and the sentence alignment follow epoko77-ai/im-not-ai (MIT, Copyright (c) 2026
epoko77-ai); the quoted-text check follows choconyam/humanizer-ko (MIT, Copyright (c) 2025 Siqi
Chen).
"""
import argparse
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
# Meaning markers: words whose change may change what a sentence claims. They are counted by class,
# and words that say the same count as one class, so rewording inside a class is no change (가능성이
# 있다 -> 수 있다, 것 같다 -> 추정된다, 계획입니다 -> 예정입니다). The classes follow the guards: negation and
# 못 (guard-negation: "하지 않았다" chose not to, "하지 못했다" could not), obligation, possibility and hedges
# (guard-certainty), 예정 and 아직 (guard-status), and 확인 and 완료, which may not trade places with 추정 and
# 예정. A regex counts letters, not senses, so a changed count only nominates a sentence pair; the agent
# decides whether the meaning changed, and the script never rewrites text on it. A wider net costs one
# more pair to judge; a hole hides a flipped meaning.
CLASSES = ("부정", "못", "당위", "가능", "추정", "예정", "아직", "확인", "완료")
# 확인 and 완료 are everyday words: one fewer is usually a repeated word dropped. They nominate a pair
# only when they appear or disappear. 확인 -> 추정 and 완료 -> 예정 also show in 추정 and 예정.
EVERYDAY = ("확인", "완료")
# Short negation 안 counts only as a word of its own before another word (재현 안 됨, 안 했다) or glued to any
# syllable of 되 or 돼 (안됩니다, 안된, 안될, 안돼, 안됐다), so that 안에서, 안정, 방안, 제안, 1안 and A안 do not. The other 안
# (inside) also stands alone before a noun (괄호 안 내용, 상자 안 물건); a regex cannot tell a noun from a verb,
# so the nouns that commonly follow it are listed. None of them begins a verb.
# 없애다 (remove: 없애고, 없앤, 없앴다) is a verb of its own, not a negation. 불가능 is one, so that 가능 -> 불가능
# shows and 불가능 -> 할 수 없다 does not.
INSIDE = ("내용|변수|코드|값|요소|항목|문자|글자|텍스트|데이터|파일|숫자|부분|영역|물건|공간|조건|표현식|객체|함수|메서드|"
          "주석|이름|인자|인수|매개변수|목록|배열|원소|노드|태그|속성|필드|버튼|메뉴|이미지|주소|경로|옵션|프로세스|스레드|쪽")
NEGATION = re.compile(r"않|없(?![애앤앨앴앰앱])|아니(?!라)|불(?=가능)"
                      r"|(?<![가-힣0-9A-Za-z])안(?=\s+(?!(?:%s))[가-힣]|[돼-됗되-됳])" % INSIDE)
MODALITY = re.compile(r"수(?:도|는|가)? ?(?:있|없)|가능")  # 가능성 too: 가능성이 있다 -> 수 있다 is the same claim
# Hedges are counted in their predicate forms (것으로 예상, 판단됩니다, 원인으로 보입니다), as im-not-ai
# does, so that the nouns 예상 시간 and 판단 기준 do not count, and neither does the simile 듯이.
HEDGE = re.compile(r"추정|아마|듯(?!이)|것 같|것으로 (?:보|예상|판단|전망|추측|알려)|(?:예상|판단|전망|추측)(?:된다|됩니다|됨)"
                   r"|으?로 보(?:인다|입니다|임)")
PLANNED = re.compile(r"예정|계획(?=입니다|이다|임|이며|이고|이었|이라|인데)")  # 배포 계획을 세웠다 is a noun
# Obligation: 해야 한다, 필요가 있다, 필요합니다. 분야 and 시야 are nouns, not ~야 하다; 필요한 경우 is a
# condition, not an obligation.
DEONTIC = re.compile(r"(?<![분시])야\s?(?:한다|합니다|함|해요|하며|하므로|하지만|하는|할|했)|야만|필요가 있"
                     r"|필요(?:하|합|해|했|함(?![가-힣]))")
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
# A one-to-one pair is taken for one sentence and its rewrite when its plain (unweighted) Dice similarity
# reaches this and its numbers and ASCII tokens are the same (10번 is not 11번). Below, it may be an
# alignment artefact, and the candidate says so. Upstream measured 0.48 for a light correction, 0 for
# unrelated text.
MIN_PAIR_SIM = 0.35
ALIGN_MAX = 10000  # cells of the alignment table for one changed region; beyond it only a band is filled
CHAR_MAX = 1000000  # characters x characters of a changed stretch compared at once; beyond it, line pair by line pair
SHOW = 150  # characters of a sentence shown in a warning


def strip_inline(text):
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # links
    return text.replace("**", "").replace("__", "").replace("`", "").strip()


def marker_classes(text):
    """Meaning-marker counts by class (CLASSES): words that say the same are counted together."""
    return {"부정": len(NEGATION.findall(text)), "못": text.count("못"), "당위": len(DEONTIC.findall(text)),
            "가능": len(MODALITY.findall(text)), "추정": len(HEDGE.findall(text)), "예정": len(PLANNED.findall(text)),
            "아직": text.count("아직"), "확인": len(re.findall(r"확인|확실", text)), "완료": text.count("완료")}


def marker_change(before, after):
    """'부정 1->0, 못 0->1' or '': the classes whose count differs (확인 and 완료 only when they appear or
    disappear)."""
    old, new = marker_classes(before), marker_classes(after)
    keys = [k for k in CLASSES if old[k] != new[k] and (k not in EVERYDAY or not old[k] or not new[k])]
    return ", ".join("%s %d->%d" % (k, old[k], new[k]) for k in keys)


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


def heaviest(pairs, weights):
    """The subsequence of pairs (sorted by their first item) whose second items increase too and whose
    weights add up to the most. A Fenwick tree of (best total, pair) over the ranks of the second items
    keeps it at n log n."""
    rank = {j: r for r, j in enumerate(sorted(j for _, j in pairs), 1)}
    tree, best, prev = [(0, -1)] * (len(pairs) + 1), [], []
    for k, (_, j) in enumerate(pairs):
        top, r = (0, -1), rank[j] - 1
        while r:  # the best chain ending below rank[j]
            top = max(top, tree[r])
            r -= r & -r
        best.append(top[0] + weights[k])
        prev.append(top[1])
        r = rank[j]
        while r < len(tree):
            tree[r] = max(tree[r], (best[k], k))
            r += r & -r
    out, k = [], max(range(len(pairs)), key=best.__getitem__) if pairs else -1
    while k >= 0:
        out.append(pairs[k])
        k = prev[k]
    return out[::-1]


def stretches(xs, ys, weight=len):
    """(anchors, changed) for two sequences: anchors are the (i, j) of equal items that the alignment
    keeps, changed the (i1, i2, j1, j2) of the stretches between them. Anchors are the common head and
    tail, then the items found once on each side, in the common order worth the most weight(item),
    and again inside each stretch between those (patience diff). By characters, of two swapped lines
    the shorter one counts as moved; marker_groups counts sentences instead, so the fewest do.
    A stretch without such items stays unanchored, and align() pairs its repeated items too, at a cost
    that does not grow with how often they repeat. difflib's SequenceMatcher, used before, does: a
    list that repeats one line took minutes (#21)."""
    found, todo = [], [(0, len(xs), 0, len(ys))]
    while todo:
        x0, x1, y0, y1 = todo.pop()
        while x0 < x1 and y0 < y1 and xs[x0] == ys[y0]:
            found.append((x0, y0))
            x0, y0 = x0 + 1, y0 + 1
        while x0 < x1 and y0 < y1 and xs[x1 - 1] == ys[y1 - 1]:
            x1, y1 = x1 - 1, y1 - 1
            found.append((x1, y1))
        if x0 == x1 or y0 == y1:
            continue
        cx, cy = Counter(xs[x0:x1]), Counter(ys[y0:y1])
        once = {ys[j]: j for j in range(y0, y1) if cy[ys[j]] == 1}
        cand = [(i, once[xs[i]]) for i in range(x0, x1) if cx[xs[i]] == 1 and xs[i] in once]
        mid = heaviest(cand, [weight(xs[i]) for i, _ in cand])
        for i, j in mid:
            todo.append((x0, i, y0, j))
            found.append((i, j))
            x0, y0 = i + 1, j + 1
        if mid:
            todo.append((x0, x1, y0, y1))
    found.sort()
    changed, pi, pj = [], 0, 0
    for i, j in found + [(len(xs), len(ys))]:
        if i > pi or j > pj:
            changed.append((pi, i, pj, j))
        pi, pj = i + 1, j + 1
    return found, changed


def marker_groups(before, after):
    """Sentence groups whose meaning markers differ, in the order of the correction: the candidates the
    agent decides on. Sentences that did not change anchor the alignment (stretches()), so only the
    runs between them are paired. Each group: {'b', 'a' (units), 'line' (1-based line in the correction
    or None), 'b_line', 'change', 'why'}; 'why' names what makes the pair less than one sentence and its
    rewrite, or is ''."""
    bu, au = sentence_units(before), sentence_units(after)
    _, changed = stretches([u[3].strip() for u in bu], [u[3].strip() for u in au], lambda s: 1)
    idf = idf_of([u[3] for u in bu + au])
    out = []
    for i1, i2, j1, j2 in changed:
        pairs = align(bu[i1:i2], au[j1:j2], idf)
        for k, (bs, as_) in enumerate(pairs):
            bt, at = " ".join(u[3] for u in bs), " ".join(u[3] for u in as_)
            change = marker_change(bt, at)
            if not change:
                continue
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
                        "b_line": bs[0][0] + 1 if bs else None, "change": change, "why": why})
    return out


def change_rate(before, after):
    """Share of the characters that changed, 0 to 1. A text over CHAR_MAX is not compared at once,
    which took minutes on a list that repeats one line (#21): unchanged lines anchor (stretches()) and
    each stretch between them is compared character by character, or first paired line by line, the
    way sentences are, when it is over CHAR_MAX too."""
    def matched(x, y):
        return sum(m.size for m in difflib.SequenceMatcher(None, x, y, autojunk=False).get_matching_blocks())

    bl, al = before.splitlines(True), after.splitlines(True)
    if len(before) * len(after) <= CHAR_MAX:
        found, changed = [], [(0, len(bl), 0, len(al))]  # the whole text at once, which also sees moved lines
    else:
        found, changed = stretches(bl, al)
    same, idf = sum(len(bl[i]) for i, _ in found), None
    for i1, i2, j1, j2 in changed:
        x, y = "".join(bl[i1:i2]), "".join(al[j1:j2])
        if len(x) * len(y) <= CHAR_MAX:
            same += matched(x, y)
            continue
        idf = idf or idf_of(bl + al)
        for bs, as_ in align([(i, 0, 0, bl[i]) for i in range(i1, i2)], [(j, 0, 0, al[j]) for j in range(j1, j2)], idf):
            same += matched("".join(u[3] for u in bs), "".join(u[3] for u in as_))
    total = len(before) + len(after)
    return 1 - 2 * same / total if total else 0.0


WHY = {
    "dropped": "the original sentence is gone from the correction",
    "added": "the correction added this sentence",
    "merged": "original sentences were merged into one",
    "split": "an original sentence was split",
    "unlike": "the pair is too different to be sure it is the same sentence",
    "next to a gap": "a sentence next to it was dropped or added, so it may have been merged or split",
}


def _joined(units):
    return " ".join(u[3].strip() for u in units)


def _show(units):
    s = _joined(units) or "(none)"
    return s if len(s) <= SHOW else s[:SHOW] + "..."


def marker_message(n, gr):
    """Candidate n: what changed, what makes the pair less than one sentence, the two choices, and the
    original and corrected sentences side by side."""
    if gr["why"] == "dropped":
        todo = "Decide: 되돌림 (put the sentence back), or 그대로 only where a prescription told you to drop it."
    elif gr["why"] == "added":
        todo = "Decide: 되돌림 (delete the sentence), or 그대로 if it claims nothing the original does not."
    else:
        todo = ("Decide: 되돌림 if the meaning changed (take the original sentence%s and redo your other fixes in it), "
                "그대로 if not (say why in one line)." % ("s" if len(gr["b"]) > 1 else ""))
    head = "#%d %s%s. %s" % (n, gr["change"], "; " + WHY[gr["why"]] if gr["why"] else "", todo)
    where = " (original line %s)" % gr["b_line"] if gr["b_line"] and not gr["a"] else ""
    return "%s%s\n    original:  %s\n    corrected: %s" % (head, where, _show(gr["b"]), _show(gr["a"]))


def sentence_register(s):
    """'합니다', '해요', '개조' (~함, ~음), '다' or '' for one sentence, read past closing quotes,
    brackets, bold and the final mark. A noun in 요 (필요, 중요, 개요) is not ~해요."""
    s = strip_inline(s).rstrip("\"')]」』”’.!? ")
    if not s or not HANGUL.match(s[-1]):
        return ""
    if re.search(r"(니다|니까|세요|십시오)$", s):
        return "합니다"
    if re.search(r"(?<![필중주개수])요$|죠$", s):
        return "해요"
    if s.endswith("다"):
        return "다"
    if (ord(s[-1]) - 0xAC00) % 28 == 16:  # final consonant ㅁ: ~함, ~음, ~임
        return "개조"
    return ""


def register_sentences(text):
    """[(line index, sentence, register)] of the prose sentences outside code, headings and '>' quote
    lines (someone else's words, not the author's register), never cut inside quotes."""
    lines = text.splitlines()
    return [(i, s, sentence_register(s)) for i, _, _, s in sentence_units(text) if not HEADING.match(lines[i])]


def register_of(text):
    """Majority sentence ending of the prose: '합니다', '해요', '개조' (~함, ~음), '다' or ''."""
    votes = Counter(r for _, _, r in register_sentences(text) if r)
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
    """Compare a correction with its original. Returns ([(severity, kind, line, message[, fields])], stats).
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
    # the author's register stays, unless the document type sets one (PR 설명은 ~합니다): then ~다 and ~해요
    # move to it, and 개조식 (~함, ~음) still stays
    rb, ra = register_of("\n".join(b_lines)), register_of("\n".join(a_lines))
    target = kdb.register_target(g, doctype)
    if rb and ra and rb != ra and not (ra == target and rb != "개조"):
        out.append(("warn", "register-changed", None, "the register moved from ~%s to ~%s: keep the author's" % (rb, ra)))
    elif target:
        nb, na = (sum(1 for x in register_sentences(t) if x[2] == "개조") for t in (before, after))
        if na < nb:
            out.append(("warn", "register-changed", None, "개조식 (~함, ~음) sentences went from %d to %d: the document "
                        "type's ~%s applies to ~다 and ~해요 only, so leave 개조식 as it is" % (nb, na, target)))

    # sentence pair by sentence pair, so a loss in one sentence cannot hide behind a gain in another. Every
    # candidate is shown, however many: each one needs a decision.
    for n, gr in enumerate(marker_groups(before, after), 1):
        out.append(("warn", "meaning-marker", gr["line"], marker_message(n, gr),
                    {"candidate": n, "change": gr["change"], "why": gr["why"], "original_line": gr["b_line"],
                     "original": _joined(gr["b"]), "corrected": _joined(gr["a"])}))

    b_text, a_text = "\n".join(b_lines), "\n".join(a_lines)
    grew = []
    for sym, sdef in g["symptoms"].items():
        nb, na = len(kdb.detect(sdef, b_text)), len(kdb.detect(sdef, a_text))
        if na > nb:
            grew.append("%s %d->%d" % (sym, nb, na))
    if grew:
        out.append(("warn", "injected", None, "the correction introduced symptoms the original did not have: %s" % ", ".join(grew)))
    if len(before) <= 20000 and len(after) <= 20000:
        rate = change_rate(before, after)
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
        # the guards lock text in backticks and quotes: a word found there could not be changed anyway.
        # A regex may still match across the masked text (이는 [^.\n]{0,40}의미합니다), so the finding
        # shows the line as written: blank() keeps the length, and a match is cut back out of raw (#24)
        masked = blank(raw, protected_spans(raw))
        for w in g["words"]:
            for m in kdb.rx_compile(w["detect"]).finditer(masked):
                found = raw[m.start():m.end()]
                add("error" if w.get("severity", "error") == "error" else "warn", "avoid-word", no,
                    "'%s' -> %s" % (found, w.get("instead", "")), word=w.get("title", ""), match=found)
        for rx, title in personal:
            for m in rx.finditer(masked):
                found = raw[m.start():m.end()]
                add("error", "learned-rule", no, "'%s' -> %s" % (found, title), match=found)
        for sym, sdef in g["symptoms"].items():
            for s, e, _, hint in kdb.detect(sdef, masked):
                add_symptom(sym, no, trail, raw[s:e].strip(" ,."), hint)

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
    target = kdb.register_target(g, doctype)
    if target:
        # the document type sets the register: every ~다 and ~해요 sentence moves to it, 개조식 stays
        for i, s, reg in register_sentences(source):
            if i + 1 in trail_at and reg and reg not in (target, "개조"):
                stats["off_register"] += 1
                end = re.findall(r"\S+", strip_inline(s))[-1].rstrip("\"')]」』”’.!? ")
                add("warn", "register-target", i + 1, "'%s' ends in ~%s: this document type is written in ~%s "
                    "(개조식 stays)" % (s if len(s) <= SHOW else s[:SHOW] + "...", reg, target),
                    register=reg, target=target, match=end)
    elif plain and polite:
        minority = polite if len(polite) < len(plain) else plain
        eg = "; ".join("line %s: %s..." % (n, s[:30]) for n, s in minority[:2])
        add("warn", "register-mixed", minority[0][0],
            "prose mixes ~다 (%d) and ~합니다 (%d); e.g. %s" % (len(plain), len(polite), eg))

    if before is not None:
        found, pstats = pair_checks(before, source, g, doctype)
        for sev, kind, no, msg, *fields in found:
            add(sev, kind, no, msg, **(fields[0] if fields else {}))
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
    if d.get("register"):
        out.append(kdb.register_line(d["register"]))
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
        # the same universal newlines a file gets, so a CR never ends up inside a sentence or a quote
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
