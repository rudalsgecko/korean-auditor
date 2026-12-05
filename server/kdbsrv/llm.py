"""LLM calls through the `claude` CLI in print mode, cut off from the operator's own setup.

There is no API key on this PC, so the logged-in Claude Code does the work:

    claude -p --safe-mode --system-prompt-file F --tools "" --model M --effort E
           --no-session-persistence --output-format json --json-schema S      (prompt on stdin)

--safe-mode leaves out CLAUDE.md, skills, plugins, hooks and custom agents but keeps the login;
--tools "" removes every tool; the answer comes back in `structured_output` and the price in
`total_cost_usd`. Each call is written to the ledger, and callers ask budget_left() first.
"""
import json
import os
import shutil
import subprocess
import tempfile
import time

from . import db


def claude_path(cfg):
    path = cfg["llm"].get("claude") or shutil.which("claude") or ""
    if not path or not os.path.exists(path):
        raise RuntimeError("claude CLI not found; set [llm] claude to its absolute path in config.toml")
    return os.path.abspath(path)


def spent(conn, day):
    return conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM ledger WHERE day=?", (day,)).fetchone()[0]


def budget_left(cfg, conn, day):
    return float(cfg["llm"]["daily_budget_usd"]) - spent(conn, day)


def _kill_tree(p):
    if os.name == "nt":
        subprocess.call(["taskkill", "/T", "/F", "/PID", str(p.pid)], stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, creationflags=0x08000000)
    else:
        p.kill()


def run_json(cfg, conn, day, purpose, system, prompt, schema, model=None, effort=None, now=None):
    """Ask for JSON matching `schema`. Returns (data or None, info); info has cost_usd, ok, note."""
    model = model or cfg["llm"]["model"]
    effort = effort or cfg["llm"]["effort"]
    info = {"ok": False, "cost_usd": 0.0, "note": "", "model": model}
    started = time.time()
    data = None
    usage = {}
    try:
        exe = claude_path(cfg)
        with tempfile.TemporaryDirectory(prefix="kdb-llm-") as tmp:
            sp = os.path.join(tmp, "system.txt")
            with open(sp, "w", encoding="utf-8", newline="\n") as f:
                f.write(system)
            cmd = [exe, "-p", "--safe-mode", "--system-prompt-file", sp, "--tools", "", "--model", model,
                   "--effort", effort, "--no-session-persistence", "--output-format", "json",
                   "--json-schema", json.dumps(schema, ensure_ascii=False)]
            flags = 0x08000000 if os.name == "nt" else 0
            p = subprocess.Popen(cmd, cwd=tmp, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, creationflags=flags)
            try:
                out, err = p.communicate(prompt.encode("utf-8"), timeout=cfg["llm"]["timeout"])
            except subprocess.TimeoutExpired:
                _kill_tree(p)
                p.communicate()
                raise RuntimeError("no answer in %ss" % cfg["llm"]["timeout"])
        res = json.loads(out.decode("utf-8", "replace") or "{}")
        info["cost_usd"] = float(res.get("total_cost_usd") or 0)
        usage = res.get("usage") or {}
        if res.get("is_error") or p.returncode != 0:
            raise RuntimeError("claude failed: %s" % str(res.get("result") or err.decode("utf-8", "replace"))[:200])
        data = res.get("structured_output")
        if data is None and res.get("result"):
            data = json.loads(res["result"])
        if not isinstance(data, dict):
            raise RuntimeError("no structured output")
        info["ok"] = True
    except (RuntimeError, OSError, ValueError) as e:
        info["note"] = str(e)[:300]
        data = None
    conn.execute(
        "INSERT INTO ledger(day, purpose, model, cost_usd, in_tokens, out_tokens, duration_ms, ok, note, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (day, purpose, model, info["cost_usd"],
         (usage.get("input_tokens") or 0) + (usage.get("cache_creation_input_tokens") or 0) + (usage.get("cache_read_input_tokens") or 0),
         usage.get("output_tokens") or 0, int((time.time() - started) * 1000), 1 if info["ok"] else 0, info["note"], db.stamp(now)))
    return data, info
