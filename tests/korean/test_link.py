"""link.py: launchers in a fixed folder that run the scripts of the installed plugin version."""
import json
import os
import subprocess
import sys

import link
from conftest import SCRIPTS


def test_launchers_run_the_current_version_and_follow_an_update(home, tmp_path):
    assert set(link.link(SCRIPTS)) == set(link.SCRIPTS)
    assert link.link(SCRIPTS) == []  # same version: nothing rewritten
    out = subprocess.run([sys.executable, "-I", str(home / "bin" / "kdb.py"), "status"], capture_output=True,
                         env=dict(os.environ, HUMANIZER_KO_HOME=str(home)))
    assert out.returncode == 0, out.stderr.decode("utf-8", "replace")
    assert "지침: 플러그인" in out.stdout.decode("utf-8")

    newer = tmp_path / "plugin-v2" / "korean" / "scripts"  # an update moves the plugin to a new folder
    newer.mkdir(parents=True)
    assert set(link.link(str(newer))) == set(link.SCRIPTS)
    assert repr(str(newer)) in (home / "bin" / "kdb.py").read_text(encoding="utf-8")


def test_launcher_of_a_removed_version_says_what_to_do(home, tmp_path):
    gone = tmp_path / "old" / "korean" / "scripts"
    link.link(str(gone))
    out = subprocess.run([sys.executable, "-I", str(home / "bin" / "ko_lint.py"), "-"], capture_output=True,
                         env=dict(os.environ, HUMANIZER_KO_HOME=str(home)))
    assert out.returncode == 1 and "Start a new Claude Code session" in out.stderr.decode("utf-8")


def test_hook_runs_link_with_the_plugin_root():
    root = os.path.dirname(os.path.dirname(SCRIPTS))
    hooks = json.load(open(os.path.join(root, "hooks", "hooks.json"), encoding="utf-8"))
    command = hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"]
    assert "${CLAUDE_PLUGIN_ROOT}/korean/scripts/link.py" in command
