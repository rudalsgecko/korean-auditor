#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""link.py: give the plugin's scripts a path that does not change (standard library only).

Claude Code installs each plugin version in its own folder
(~/.claude/plugins/cache/<marketplace>/<plugin>/<version>/), and with no version field every
commit is a version, so the folder changes with every update. The agent and the skill could
follow it through ${CLAUDE_PLUGIN_ROOT}, but permission rules, personal skills and commands
typed by hand cannot.

The plugin's SessionStart hook runs this script. It writes one small launcher per script in
~/.humanizer-ko/bin/ (HUMANIZER_KO_HOME overrides ~/.humanizer-ko) that runs the script of
the version this session loaded, so everything outside the plugin can use

    python -I ~/.humanizer-ko/bin/kdb.py show --doctype pr

A launcher is rewritten only when the version folder changed, and the script prints nothing,
so a session start costs one short Python run.
"""
import os
import sys

SCRIPTS = ("kdb.py", "ko_lint.py", "tree.py", "html_text.py", "audit_report.py", "html_apply.py", "rebase_lines.py")
LAUNCHER = '''# Written by korean-auditor link.py at every session start; do not edit.
# Runs {name} of the installed plugin version, whose folder changes with every update.
import os, runpy, sys
SCRIPTS = {scripts!r}
if not os.path.isfile(os.path.join(SCRIPTS, {name!r})):
    sys.exit("korean-auditor: %s is gone (the plugin was updated or removed). Start a new Claude Code session." % SCRIPTS)
sys.path.insert(0, SCRIPTS)
sys.argv[0] = os.path.join(SCRIPTS, {name!r})
runpy.run_path(sys.argv[0], run_name="__main__")
'''


def home():
    return os.environ.get("HUMANIZER_KO_HOME") or os.path.join(os.path.expanduser("~"), ".humanizer-ko")


def link(scripts_dir=None, bin_dir=None):
    """Write the launchers. Returns the names of the files that changed."""
    scripts_dir = os.path.abspath(scripts_dir or os.path.dirname(os.path.abspath(__file__)))
    bin_dir = bin_dir or os.path.join(home(), "bin")
    os.makedirs(bin_dir, exist_ok=True)
    changed = []
    for name in SCRIPTS:
        text = LAUNCHER.format(name=name, scripts=scripts_dir)
        path = os.path.join(bin_dir, name)
        try:
            with open(path, encoding="utf-8") as f:
                if f.read() == text:
                    continue
        except OSError:
            pass
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
        changed.append(name)
    return changed


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        link(argv[0] if argv else None)
    except OSError as e:  # never block a session start
        print("korean-auditor link.py: %s" % e, file=sys.stderr)


if __name__ == "__main__":
    main()
