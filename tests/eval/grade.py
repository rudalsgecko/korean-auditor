"""Grade korean-auditor corrections against the eval cases, with code checks only.

A case is a folder under cases/ holding input.txt and case.json:

  doctype  document type given to the agent (pr, commit, defect, ...)
  heading  optional section heading given to the agent
  fix      fragments that must be gone from the correction
  keep     fragments that must survive byte for byte
  stage    "capability" (a behaviour the agent does not have yet) or "regression" (must keep passing)
  note     why the case exists

A correction passes when ko_lint's pair check reports no error, every `fix` fragment is gone and
every `keep` fragment is still there. Pair warnings (meaning-marker, over-edit, ...) are recorded
but do not fail a case; a model or a person judges those.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
CASES = os.path.join(HERE, "cases")
sys.path.insert(0, os.path.join(ROOT, "korean", "scripts"))
sys.path.insert(0, os.path.join(ROOT, "korean"))

import kdb  # noqa: E402
import ko_lint  # noqa: E402

STAGES = ("capability", "regression")
CORRECTED_HEAD = re.compile(r"^\s*교정본\s*:?\s*$")
NOTHING_TO_FIX = "점검 결과: 고칠 곳 없음"
REPORT_LINE = "제보 후보:"
FENCED = re.compile(r"^```[^\n]*\n(.*?)\n```$", re.S)


def guidelines():
    """The guideline tree in this working tree (or KOREAN_AUDITOR_GUIDELINES), as the agent sees it."""
    g, _ = kdb.load_guidelines({})
    return g


def load_cases(names=None):
    """Cases in folder order. `names` keeps only folders whose name contains one of the strings."""
    out = []
    for name in sorted(os.listdir(CASES)):
        d = os.path.join(CASES, name)
        if not os.path.isdir(d) or (names and not any(n in name for n in names)):
            continue
        with open(os.path.join(d, "case.json"), encoding="utf-8") as f:
            case = json.load(f)
        with open(os.path.join(d, "input.txt"), encoding="utf-8") as f:
            case["input"] = f.read()
        case["name"] = name
        for key, default in (("fix", []), ("keep", []), ("stage", "capability"), ("heading", ""), ("note", "")):
            case.setdefault(key, default)
        out.append(case)
    return out


def extract_corrected(output):
    """The corrected text inside the agent's final message: what follows the '교정본' line, what
    follows '점검 결과: 고칠 곳 없음', or the whole message (the one-or-two-sentence form)."""
    lines = output.strip("\n").splitlines()
    for i, line in enumerate(lines):
        if CORRECTED_HEAD.match(line):
            lines = lines[i + 1:]
            break
    else:
        if lines and lines[0].strip().startswith(NOTHING_TO_FIX):
            lines = lines[1:]
    text = "\n".join(x for x in lines if not x.startswith(REPORT_LINE)).strip("\n")
    m = FENCED.match(text.strip())
    if m:
        text = m.group(1)
    return text.strip("\n")


def grade(case, corrected, g):
    """{'pass', 'checks': [{'check', 'ok', 'detail'}], 'warnings': [kind], 'stats'} for one correction."""
    before, after = case["input"].strip("\n"), corrected.strip("\n")
    if not after.strip():
        return {"pass": False, "checks": [{"check": "extract", "ok": False, "detail": "no corrected text found"}],
                "warnings": [], "stats": {}}
    issues, stats = ko_lint.pair_checks(before, after, g, case["doctype"])
    errors = [kind for sev, kind, _, _ in issues if sev == "error"]
    checks = [{"check": "pair", "ok": not errors, "detail": ", ".join(errors)}]
    checks += [{"check": "fix", "ok": frag not in after, "detail": frag} for frag in case["fix"]]
    checks += [{"check": "keep", "ok": frag in after, "detail": frag} for frag in case["keep"]]
    return {"pass": all(c["ok"] for c in checks), "checks": checks,
            "warnings": [kind for sev, kind, _, _ in issues if sev != "error"], "stats": stats}


def failed(result):
    """'fix: 해당, keep: ...' for the checks that did not pass, or ''."""
    return ", ".join("%s: %s" % (c["check"], c["detail"]) for c in result["checks"] if not c["ok"])
