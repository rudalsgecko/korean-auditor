#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Install, update or remove the korean-auditor agent (standard library only).

    python korean/install.py --guidelines <git URL of the guideline repository>
    python korean/install.py --guidelines <URL> --server http://<host>:8765 --token <personal token>
    python korean/install.py --harvest off
    python korean/install.py --uninstall

With only --guidelines the agent reads the team's guidelines with your existing git login.
Adding --server and --token also joins the voting: a scheduled task collects short excerpts of
what Claude Code wrote on this PC each night and sends them to the server (agree first on your
personal page; `--harvest off` stops it).

What it does
  ~/.humanizer-ko/                  scripts, config.json, guideline cache, harvest state, logs
  ~/.claude/agents/korean-auditor.md   the agent, with the script paths filled in
  ~/.claude/settings.json           three allow rules so the agent may run its scripts (backup kept)
  scheduled task HumanizerKo-Harvest   only when collection is on (Windows; cron line printed elsewhere)

Options
  --model opus          model for the agent (default: inherit, the session's model)
  --personal-rules F    a learned-rules.md of your own; it overrides the team guidelines
  --codex               also write ~/.codex/agents/korean-auditor.toml and register it in config.toml
  --claude-md           add one line to ~/.claude/CLAUDE.md telling Claude to use the agent
  --keep-data           with --uninstall: keep ~/.humanizer-ko (config, logs, what was sent)
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TASK = "HumanizerKo-Harvest"
SCRIPTS = ("kdb.py", "ko_lint.py", "harvest.py", "html_text.py", "audit_report.py", "html_apply.py", "rebase_lines.py")
PLACEHOLDER = "${CLAUDE_PLUGIN_ROOT}/korean/scripts/"
MARK = "<!-- humanizer-ko -->"
CLAUDE_MD_LINE = ("- 다른 사람이 읽을 한국어 글(PR 설명, 커밋 메시지, 설계 문서, 보고)을 쓴 뒤에는 보여 주거나 올리기 전에 "
                  "korean-auditor 에이전트에게 점검을 맡긴다. " + MARK)
CODEX_BEGIN = "# >>> humanizer-ko managed: agents.korean-auditor >>>"
CODEX_END = "# <<< humanizer-ko managed: agents.korean-auditor <<<"


def fwd(path):
    return os.path.abspath(path).replace("\\", "/")


def say(msg):
    print(msg)


def read(path):
    with open(path, encoding="utf-8-sig") as f:
        return f.read()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def backup(path):
    if not os.path.exists(path):
        return ""
    bak = "%s.bak-humanizer-ko-%s" % (path, datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(path, bak)
    return bak


class Paths:
    def __init__(self, home, explicit=False):
        """`explicit`: the caller named the home folder (--home), so HUMANIZER_KO_HOME is ignored."""
        self.home = os.path.abspath(home)
        self.hk = (None if explicit else os.environ.get("HUMANIZER_KO_HOME")) or os.path.join(self.home, ".humanizer-ko")
        self.scripts = os.path.join(self.hk, "scripts")
        self.config = os.path.join(self.hk, "config.json")
        self.claude = os.path.join(self.home, ".claude")
        self.agent = os.path.join(self.claude, "agents", "korean-auditor.md")
        self.settings = os.path.join(self.claude, "settings.json")
        self.claude_md = os.path.join(self.claude, "CLAUDE.md")
        self.codex = os.path.join(self.home, ".codex")
        self.codex_agent = os.path.join(self.codex, "agents", "korean-auditor.toml")
        self.codex_config = os.path.join(self.codex, "config.toml")


def python_for_agent():
    return fwd(sys.executable)


def windowless_python():
    exe = sys.executable
    if os.name == "nt":
        w = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(w):
            return w
    return exe


def allow_rules(p):
    py = python_for_agent()
    return ['Bash("%s" -I "%s/%s" *)' % (py, fwd(p.scripts), name) for name in ("kdb.py", "ko_lint.py", "html_text.py")]


# ----------------------------------------------------------------- pieces

def agent_text(p, model):
    """The agent file with the plugin placeholder replaced by this PC's interpreter and paths."""
    text = read(os.path.join(REPO, "agents", "korean-auditor.md"))
    text = text.replace('python -I "' + PLACEHOLDER, '"%s" -I "%s/' % (python_for_agent(), fwd(p.scripts)))
    text = text.replace(PLACEHOLDER, fwd(p.scripts) + "/")
    return re.sub(r"(?m)^model:.*$", "model: " + model, text, count=1)


def split_agent(text):
    m = re.match(r"\A---\n(.*?)\n---\n(.*)\Z", text, re.S)
    front, body = m.group(1), m.group(2)
    desc = re.search(r"(?m)^description:\s*(.*)$", front).group(1).strip()
    return desc, body.strip() + "\n"


def install_files(p):
    os.makedirs(p.scripts, exist_ok=True)
    for name in SCRIPTS:
        shutil.copy2(os.path.join(HERE, "scripts", name), os.path.join(p.scripts, name))
    shutil.copy2(os.path.join(HERE, "seed-guidelines.json"), os.path.join(p.hk, "seed-guidelines.json"))
    for sub in ("cache", "logs"):
        os.makedirs(os.path.join(p.hk, sub), exist_ok=True)


def update_config(p, a):
    cfg = {}
    if os.path.exists(p.config):
        cfg = json.loads(read(p.config) or "{}")
    if a.guidelines:
        cfg["guidelines"] = a.guidelines
    if a.server:
        cfg["server"] = a.server.rstrip("/")
    if a.token:
        cfg["token"] = a.token
    if a.personal_rules:
        cfg["personal_rules"] = fwd(os.path.expanduser(a.personal_rules))
    hv = cfg.setdefault("harvest", {})
    hv.setdefault("exclude_cwd", [])
    hv.setdefault("max_per_day", 30)
    if a.harvest == "off":
        hv["enabled"] = False
    elif a.harvest == "on" or (a.harvest is None and a.server and a.token):
        hv["enabled"] = bool(cfg.get("server") and cfg.get("token"))
    else:
        hv.setdefault("enabled", False)
    if a.harvest_dry_run is not None:
        hv["dry_run"] = a.harvest_dry_run == "on"
    write(p.config, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
    return cfg


def merge_settings(p, add=True):
    """Add or remove the allow rules in settings.json. Returns the backup path, or ''."""
    rules = allow_rules(p)
    settings = {}
    if os.path.exists(p.settings):
        settings = json.loads(read(p.settings) or "{}")
    allow = list((settings.get("permissions") or {}).get("allow") or [])
    ours = [r for r in allow if re.search(r"\.humanizer-ko/scripts/(kdb|ko_lint|html_text)\.py", r.replace("\\", "/"))]
    wanted = [r for r in allow if r not in ours] + (rules if add else [])
    if wanted == allow:
        return ""
    bak = backup(p.settings)
    perms = settings.setdefault("permissions", {})
    if wanted:
        perms["allow"] = wanted
    else:
        perms.pop("allow", None)
        if not perms:
            settings.pop("permissions", None)
    write(p.settings, json.dumps(settings, ensure_ascii=False, indent=2) + "\n")
    return bak


def powershell(script):
    exe = shutil.which("pwsh") or shutil.which("powershell")
    if not exe:
        return 1, "PowerShell not found"
    r = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True)
    return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace").strip()


def register_task(p):
    """Daily at 00:00 with up to 30 minutes of random delay; runs once at the next start if the
    PC was off; no window."""
    harvest = os.path.join(p.scripts, "harvest.py")
    if os.name != "nt":
        say("  예약 작업은 Windows에서만 자동으로 등록합니다. cron에 아래 줄을 직접 넣으세요.")
        say('  %d 0 * * * "%s" -I "%s"' % (hash(p.home) % 30, sys.executable, harvest))
        return False
    ps = (
        "$ErrorActionPreference='Stop';"
        "$a = New-ScheduledTaskAction -Execute '%s' -Argument '-I \"%s\"';"
        "$t = New-ScheduledTaskTrigger -Daily -At '00:00' -RandomDelay (New-TimeSpan -Minutes 30);"
        "$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
        "-ExecutionTimeLimit (New-TimeSpan -Minutes 30) -MultipleInstances IgnoreNew;"
        "Register-ScheduledTask -TaskName '%s' -Action $a -Trigger $t -Settings $s -Force "
        "-Description 'humanizer-ko: collects short excerpts of Korean text written by Claude Code' | Out-Null"
    ) % (windowless_python().replace("'", "''"), harvest.replace("'", "''"), TASK)
    rc, out = powershell(ps)
    if rc != 0:
        say("  예약 작업을 등록하지 못했습니다: %s" % out[-300:])
    return rc == 0


def unregister_task():
    if os.name != "nt":
        return False
    rc, _ = powershell("if (Get-ScheduledTask -TaskName '%s' -ErrorAction SilentlyContinue) "
                       "{ Unregister-ScheduledTask -TaskName '%s' -Confirm:$false; exit 0 } else { exit 3 }" % (TASK, TASK))
    return rc == 0


def toml_literal(text):
    return "'''\n" + text + "'''" if "'''" not in text else json.dumps(text, ensure_ascii=False)


def strip_block(text):
    return re.sub(r"\n*%s.*?%s\n?" % (re.escape(CODEX_BEGIN), re.escape(CODEX_END)), "\n", text, flags=re.S)


def install_codex(p, model):
    desc, body = split_agent(agent_text(p, model))
    write(p.codex_agent, "# generated by humanizer-ko install.py; edit agents/korean-auditor.md and run install.py again\n"
          "developer_instructions = %s\n" % toml_literal(body))
    old = read(p.codex_config) if os.path.exists(p.codex_config) else ""
    block = "%s\n[agents.korean-auditor]\ndescription = %s\nconfig_file = '%s'\n%s\n" % (
        CODEX_BEGIN, json.dumps(desc, ensure_ascii=False), p.codex_agent, CODEX_END)
    new = strip_block(old).rstrip("\n") + ("\n\n" if old.strip() else "") + block
    if new != old:
        backup(p.codex_config)
        write(p.codex_config, new)


def uninstall_codex(p):
    if os.path.exists(p.codex_agent):
        os.remove(p.codex_agent)
    if os.path.exists(p.codex_config):
        old = read(p.codex_config)
        new = strip_block(old)
        if new != old:
            backup(p.codex_config)
            write(p.codex_config, new.rstrip("\n") + "\n")


def claude_md(p, add=True):
    old = read(p.claude_md) if os.path.exists(p.claude_md) else ""
    lines = [line for line in old.splitlines() if MARK not in line]
    if add:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(CLAUDE_MD_LINE)
    new = "\n".join(lines).rstrip("\n") + "\n" if lines else ""
    if new != old:
        backup(p.claude_md)
        if new:
            write(p.claude_md, new)
        elif os.path.exists(p.claude_md):
            os.remove(p.claude_md)


# ----------------------------------------------------------------- commands

def install(p, a):
    install_files(p)
    cfg = update_config(p, a)
    write(p.agent, agent_text(p, a.model))
    bak = merge_settings(p, add=True)
    say("설치했습니다.")
    say("  에이전트: %s (model: %s)" % (p.agent, a.model))
    say("  스크립트와 설정: %s" % p.hk)
    say("  지침 저장소: %s" % (cfg.get("guidelines") or "설정 없음 (같이 들어 있는 시드 지침을 씁니다)"))
    say("  실행 허용 규칙: %s%s" % (p.settings, " (백업 %s)" % os.path.basename(bak) if bak else " (이미 있음)"))
    hv = cfg.get("harvest") or {}
    if hv.get("enabled"):
        if a.skip_task:
            say("  수집: 켜짐. 예약 작업 등록은 건너뛰었습니다 (--skip-task).")
        elif register_task(p):
            say("  수집: 켜짐. 예약 작업 %s가 매일 00:00~00:30에 돕니다%s." % (
                TASK, " (지금은 보내지 않고 기록만 합니다)" if hv.get("dry_run") else ""))
        say("  개인 페이지에서 수집에 동의해야 서버가 문장을 받습니다. 제외할 폴더는 config.json의 harvest.exclude_cwd에 적으세요.")
    else:
        if not a.skip_task and unregister_task():
            say("  수집: 꺼짐. 예약 작업 %s를 지웠습니다." % TASK)
        else:
            say("  수집: 꺼짐.")
    if a.codex:
        install_codex(p, a.model)
        say("  Codex: %s" % p.codex_agent)
    if a.claude_md:
        claude_md(p, add=True)
        say("  CLAUDE.md: korean-auditor를 쓰라는 한 줄을 더했습니다 (%s)" % p.claude_md)
    r = subprocess.run([sys.executable, "-I", os.path.join(p.scripts, "kdb.py"), "status"], capture_output=True,
                       env=dict(os.environ, HUMANIZER_KO_HOME=p.hk))
    say("")
    say(r.stdout.decode("utf-8", "replace").strip())
    say("\nClaude Code를 다시 시작하면 korean-auditor가 보입니다.")


def uninstall(p, a):
    if os.path.exists(p.agent):
        os.remove(p.agent)
    bak = merge_settings(p, add=False)
    if not a.skip_task:
        unregister_task()
    uninstall_codex(p)
    claude_md(p, add=False)
    if a.keep_data:
        for name in ("scripts", "cache"):
            shutil.rmtree(os.path.join(p.hk, name), ignore_errors=True)
    else:
        shutil.rmtree(p.hk, ignore_errors=True)
    say("지웠습니다: 에이전트 파일, 실행 허용 규칙%s, 예약 작업 %s, %s" % (
        " (백업 %s)" % os.path.basename(bak) if bak else "", TASK,
        "스크립트와 캐시 (설정과 기록은 %s에 남김)" % p.hk if a.keep_data else p.hk))


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--guidelines", help="git URL (or path) of the guideline repository")
    ap.add_argument("--server", help="collection server, e.g. http://host:8765")
    ap.add_argument("--token", help="your personal token (the last part of your personal link)")
    ap.add_argument("--harvest", choices=["on", "off"], help="turn nightly collection on or off")
    ap.add_argument("--harvest-dry-run", choices=["on", "off"], help="on: the nightly task only logs what it would send")
    ap.add_argument("--model", default="inherit")
    ap.add_argument("--personal-rules")
    ap.add_argument("--codex", action="store_true")
    ap.add_argument("--claude-md", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--keep-data", action="store_true")
    ap.add_argument("--home", help="install under this folder instead of your home folder (for testing)")
    ap.add_argument("--skip-task", action="store_true", help="do not touch the scheduled task (for testing)")
    a = ap.parse_args(argv)
    p = Paths(a.home or os.path.expanduser("~"), explicit=bool(a.home))
    if a.uninstall:
        uninstall(p, a)
    else:
        install(p, a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
