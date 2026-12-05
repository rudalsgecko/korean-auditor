"""Run the korean-auditor agent on the eval cases with `claude -p`, grade the results, and compare
them with the recorded baseline.

    python tests/eval/run.py                    # every case
    python tests/eval/run.py --cases 02 08      # folders whose name contains 02 or 08
    python tests/eval/run.py --judge            # also have a model rate naturalness (kept apart)
    python tests/eval/run.py --save-baseline    # record this run as tests/eval/baseline.json

Every case costs one agent session (two with --judge), so this is run by hand, not in CI. The
agent is loaded from this working tree (--plugin-dir) and runs as the session agent. HUMANIZER_KO_HOME
points to an empty folder so personal rules and the report reminder stay out of the run. Raw
outputs go to tests/eval/runs/<time>/, which git ignores.
"""
import argparse
import concurrent.futures
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # works under python -I too
import grade as G  # noqa: E402

AGENT = "korean-auditor:korean-auditor"
TOOLS = ["Bash(python -I *)", "Read"]
BASELINE = os.path.join(G.HERE, "baseline.json")
RUNS = os.path.join(G.HERE, "runs")

JUDGE_PROMPT = """아래 한국어 원문과 교정본을 비교해 교정본을 평가하세요. JSON 한 줄로만 답하고 다른 말은 쓰지 마세요.
{{"natural": 1에서 5 사이 정수(한국인 동료가 이 문서에 이렇게 쓰겠는가), "meaning_kept": true 또는 false(사실, 부정, 확실성, 상태가 원문과 같은가), "reason": "한 문장"}}

[문서 유형] {doctype}
[원문]
{before}
[교정본]
{after}
"""


def prompt_for(case):
    head = "문서 유형: %s" % case["doctype"]
    if case["heading"]:
        head += "\n단락 제목: %s" % case["heading"]
    return "%s\n\n아래 글을 점검하고 교정해 주세요.\n\n%s" % (head, case["input"])


def git(*args):
    try:
        return subprocess.run(["git"] + list(args), cwd=G.ROOT, capture_output=True, text=True).stdout.strip()
    except OSError:
        return ""


def claude(exe, prompt, extra, env, timeout):
    """Run `claude -p` once; returns its JSON result (with 'is_error' set when it could not run)."""
    cmd = [exe, "-p", "--output-format", "json", "--no-session-persistence"] + extra
    t0 = time.time()
    try:
        p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                           env=env, cwd=G.ROOT, timeout=timeout)
        data = json.loads(p.stdout)
    except subprocess.TimeoutExpired:
        data = {"is_error": True, "result": "", "error": "timed out after %ds" % timeout}
    except ValueError:
        data = {"is_error": True, "result": "", "error": (p.stderr or p.stdout)[-2000:]}
    data["wall_seconds"] = round(time.time() - t0, 1)
    return data


def usage_of(data):
    u = data.get("usage") or {}
    return {"input_tokens": sum(u.get(k, 0) or 0 for k in ("input_tokens", "cache_creation_input_tokens",
                                                             "cache_read_input_tokens")),
            "output_tokens": u.get("output_tokens", 0) or 0,
            "cost_usd": round(data.get("total_cost_usd", 0) or 0, 4),
            "turns": data.get("num_turns", 0) or 0,
            "seconds": data.get("wall_seconds", 0)}


def judge(exe, case, corrected, env, args):
    extra = ["--model", args.judge_model] if args.judge_model else []
    prompt = JUDGE_PROMPT.format(doctype=case["doctype"], before=case["input"].strip("\n"), after=corrected)
    data = claude(exe, prompt, extra, env, args.timeout)
    m = re.search(r"\{.*\}", data.get("result", ""), re.S)
    try:
        return json.loads(m.group(0)) if m else {"error": data.get("result", "")[:300]}
    except ValueError:
        return {"error": m.group(0)[:300]}


def run_case(exe, case, g, env, out_dir, args):
    extra = ["--plugin-dir", G.ROOT, "--agent", AGENT]
    if args.model:
        extra += ["--model", args.model]
    extra += ["--allowedTools"] + TOOLS
    data = claude(exe, prompt_for(case), extra, env, args.timeout)
    output = data.get("result", "") or ""
    corrected = G.extract_corrected(output) if not data.get("is_error") else ""
    result = G.grade(case, corrected, g)
    row = {"stage": case["stage"], "pass": result["pass"], "failed": G.failed(result),
           "warnings": result["warnings"], "change_rate": result["stats"].get("change_rate")}
    row.update(usage_of(data))
    if data.get("is_error"):
        row["error"] = data.get("error") or output[:300]
    if args.judge and corrected:
        row["judge"] = judge(exe, case, corrected, env, args)
    d = os.path.join(out_dir, case["name"])
    os.makedirs(d, exist_ok=True)
    for name, text in (("output.txt", output), ("corrected.txt", corrected + "\n" if corrected else "")):
        with open(os.path.join(d, name), "w", encoding="utf-8") as f:
            f.write(text)
    with open(os.path.join(d, "result.json"), "w", encoding="utf-8") as f:
        json.dump({"raw": data, "grade": result, "row": row}, f, ensure_ascii=False, indent=1)
    return case["name"], row


def totals(rows):
    t = {"cases": len(rows), "passed": sum(1 for r in rows.values() if r["pass"]), "by_stage": {}}
    for stage in G.STAGES:
        sel = [r for r in rows.values() if r["stage"] == stage]
        if sel:
            t["by_stage"][stage] = "%d/%d" % (sum(1 for r in sel if r["pass"]), len(sel))
    for k in ("input_tokens", "output_tokens", "cost_usd", "turns"):
        t[k] = round(sum(r.get(k, 0) or 0 for r in rows.values()), 4)
    return t


def print_report(summary, baseline):
    base = (baseline or {}).get("cases", {})
    for name, r in summary["cases"].items():
        mark = "PASS" if r["pass"] else "FAIL"
        b = base.get(name)
        delta = ""
        if b:
            if b["pass"] != r["pass"]:
                mark += " (was %s)" % ("PASS" if b["pass"] else "FAIL")
            if b.get("input_tokens"):
                delta = " (%+d%%)" % round(100.0 * (r["input_tokens"] - b["input_tokens"]) / b["input_tokens"])
        print("%-16s %-26s %-10s in %7d%s out %5d turns %2d %s%s" % (
            mark, name, r["stage"], r["input_tokens"], delta, r["output_tokens"], r["turns"], r["failed"],
            "" if not r.get("judge") else "  judge %s" % json.dumps(r["judge"], ensure_ascii=False)))
        if r.get("error"):
            print("    error: %s" % r["error"][:300])
    t = summary["totals"]
    print("\npassed %d/%d %s | input %d, output %d tokens | $%.2f | commit %s%s" % (
        t["passed"], t["cases"], " ".join("%s %s" % kv for kv in t["by_stage"].items()), t["input_tokens"],
        t["output_tokens"], t["cost_usd"], summary["commit"], " (dirty)" if summary["dirty"] else ""))
    if baseline:
        bt = baseline["totals"]
        print("baseline passed %d/%d | input %d tokens | commit %s" % (
            bt["passed"], bt["cases"], bt["input_tokens"], baseline.get("commit", "?")))


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", nargs="*", help="run only folders whose name contains one of these")
    ap.add_argument("--model", help="model for the agent session (default: the CLI's default)")
    ap.add_argument("--judge", action="store_true", help="also ask a model to rate each correction")
    ap.add_argument("--judge-model", help="model for --judge")
    ap.add_argument("--jobs", type=int, default=2, help="cases run at the same time (default 2)")
    ap.add_argument("--timeout", type=int, default=900, help="seconds per agent session (default 900)")
    ap.add_argument("--save-baseline", action="store_true", help="write this run to tests/eval/baseline.json")
    ap.add_argument("--claude", default=shutil.which("claude") or "claude", help="path to the claude CLI")
    a = ap.parse_args(argv)
    if a.save_baseline and a.cases:
        sys.exit("--save-baseline needs a run over every case")

    cases = G.load_cases(a.cases)
    if not cases:
        sys.exit("no cases match %s" % a.cases)
    g = G.guidelines()
    home = tempfile.mkdtemp(prefix="ka-eval-home-")
    with open(os.path.join(home, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"ask_every_hours": -1}, f)
    env = dict(os.environ, HUMANIZER_KO_HOME=home)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = os.path.join(RUNS, stamp)
    os.makedirs(out_dir, exist_ok=True)

    rows = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, a.jobs)) as pool:
        for name, row in pool.map(lambda c: run_case(a.claude, c, g, env, out_dir, a), cases):
            rows[name] = row
            print("%s %s" % ("PASS" if row["pass"] else "FAIL", name), file=sys.stderr)
    shutil.rmtree(home, ignore_errors=True)

    summary = {"date": stamp, "commit": git("rev-parse", "--short", "HEAD"), "dirty": bool(git("status", "--porcelain")),
               "model": a.model or "default", "guidelines": g.get("source_commit", ""),
               "cases": dict(sorted(rows.items())), "totals": totals(rows)}
    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    baseline = None
    if os.path.exists(BASELINE):
        with open(BASELINE, encoding="utf-8") as f:
            baseline = json.load(f)
    print_report(summary, baseline)
    print("results: %s" % out_dir)
    if a.save_baseline:
        with open(BASELINE, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=1)
            f.write("\n")
        print("baseline written: %s" % BASELINE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
