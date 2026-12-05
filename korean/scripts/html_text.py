#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""html_text.py: pull the readable Korean text out of an HTML page, one block per line, so that
ko_lint.py and the korean-auditor agent can check a page the same way they check Markdown.

    html_text.py PAGE.html [--json]

Each paragraph, list item, table cell and heading becomes one line that starts with an
identifier such as [B012]; the identifier survives correction (it is an ASCII token) and ties a
corrected line back to its place in the page. Scripts, styles and drawings are skipped, inline
code is wrapped in backticks, and footnote marks in <sup> are dropped.
"""
import argparse
import json
import re
import sys
from html.parser import HTMLParser

BLOCK = {"h1", "h2", "h3", "h4", "h5", "p", "li", "td", "th", "dt", "dd", "figcaption", "caption", "summary", "blockquote"}
CONTAINER = {"div", "section", "article", "main", "header", "footer", "nav", "aside", "ul", "ol", "table", "tr", "tbody",
             "thead", "figure", "details", "dl", "body"}
SKIP = {"script", "style", "svg", "select", "option", "button", "noscript", "template", "sup", "head"}
HANGUL = re.compile(r"[가-힣]")
MIN_HANGUL = 4


class Extractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []       # {id, line, tag, text, heading}
        self.buf, self.tag, self.line = [], "", 0
        self.skip = 0
        self.heading = []      # [(level, text)]

    def flush(self):
        text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
        self.buf = []
        if text and len(HANGUL.findall(text)) >= MIN_HANGUL:
            tag = self.tag or "div"
            if tag in ("h1", "h2", "h3", "h4", "h5"):
                level = int(tag[1])
                self.heading = [(lv, h) for lv, h in self.heading if lv < level] + [(level, text)]
            trail = " > ".join(h for lv, h in self.heading if not (tag.startswith("h") and h == text))
            self.blocks.append({"id": "B%03d" % (len(self.blocks) + 1), "line": self.line, "tag": tag,
                                "text": text, "heading": trail})
        self.tag = ""

    def handle_starttag(self, tag, attrs):
        if tag in SKIP:
            self.skip += 1
            return
        if self.skip:
            return
        if tag in BLOCK or tag in CONTAINER:
            self.flush()
            if tag in BLOCK:
                self.tag, self.line = tag, self.getpos()[0]
        elif tag == "br":
            self.buf.append(" ")
        elif tag == "code":
            self.buf.append("`")

    def handle_endtag(self, tag):
        if tag in SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if tag in BLOCK or tag in CONTAINER:
            self.flush()
        elif tag == "code":
            self.buf.append("`")

    def handle_data(self, data):
        if self.skip:
            return
        if not self.buf and not self.tag:
            self.line = self.getpos()[0]
        self.buf.append(data)


def extract(html):
    p = Extractor()
    p.feed(html)
    p.flush()
    return p.blocks


def as_text(blocks):
    """Markdown-like text: headings as #, paragraphs as lines, list items and cells as bullets."""
    out = []
    for b in blocks:
        mark = "[%s] " % b["id"]
        if b["tag"] in ("h1", "h2", "h3", "h4", "h5"):
            out += ["", "#" * int(b["tag"][1]) + " " + mark + b["text"], ""]
        elif b["tag"] in ("li", "td", "th", "dt", "dd"):
            out.append("- " + mark + b["text"])
        else:
            out += ["", mark + b["text"], ""]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip() + "\n"


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("page")
    ap.add_argument("--json", action="store_true", help="print the blocks with their line numbers")
    a = ap.parse_args(argv)
    with open(a.page, encoding="utf-8-sig", errors="replace") as f:
        blocks = extract(f.read())
    print(json.dumps(blocks, ensure_ascii=False, indent=1) if a.json else as_text(blocks), end="")


if __name__ == "__main__":
    main()
