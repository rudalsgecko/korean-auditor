"""install.py into a temporary home folder: files, settings merge, options, and uninstall."""
import json
import os
import re

import install


def run(home, *args):
    assert install.main(["--home", str(home), "--skip-task"] + list(args)) == 0


def settings(home):
    return json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))


def config(home):
    return json.loads((home / ".humanizer-ko" / "config.json").read_text(encoding="utf-8"))


def test_install_places_agent_scripts_and_config(tmp_path, capsys):
    run(tmp_path, "--guidelines", "https://git.example.com/team/ko-guidelines.git")
    hk = tmp_path / ".humanizer-ko"
    for name in ("kdb.py", "ko_lint.py", "harvest.py", "html_text.py", "audit_report.py", "html_apply.py", "rebase_lines.py"):
        assert (hk / "scripts" / name).exists()
    assert (hk / "seed-guidelines.json").exists()
    cfg = config(tmp_path)
    assert cfg["guidelines"] == "https://git.example.com/team/ko-guidelines.git"
    assert cfg["harvest"]["enabled"] is False  # guidelines only: no collection
    agent = (tmp_path / ".claude" / "agents" / "korean-auditor.md").read_text(encoding="utf-8")
    assert "${CLAUDE_PLUGIN_ROOT}" not in agent and "\nmodel: inherit\n" in agent
    assert agent.startswith("---\nname: korean-auditor\n")
    out = capsys.readouterr().out
    assert "설치했습니다" in out and "금지어 33" in out  # kdb.py status ran from the installed copy


def test_agent_commands_match_the_allow_rules(tmp_path):
    run(tmp_path)
    agent = (tmp_path / ".claude" / "agents" / "korean-auditor.md").read_text(encoding="utf-8")
    rules = settings(tmp_path)["permissions"]["allow"]
    assert len(rules) == 3
    prefixes = [re.match(r"^Bash\((.*) \*\)$", r).group(1) for r in rules]
    commands = [line.strip() for line in agent.splitlines() if "/scripts/" in line and line.strip().startswith('"')]
    assert len(commands) == 5  # show, lint, pair check, pair check on files, submit-feedback
    for cmd in commands:
        assert any(cmd.startswith(p + " ") for p in prefixes), cmd
    scripts = (tmp_path / ".humanizer-ko" / "scripts").as_posix()
    assert all(scripts in p for p in prefixes)


def test_settings_merge_keeps_what_was_there_and_is_idempotent(tmp_path):
    sdir = tmp_path / ".claude"
    sdir.mkdir()
    original = {"model": "opus", "permissions": {"defaultMode": "auto", "allow": ["Bash(git status)"]}, "env": {"A": "1"}}
    (sdir / "settings.json").write_text(json.dumps(original), encoding="utf-8")
    run(tmp_path)
    s = settings(tmp_path)
    assert s["model"] == "opus" and s["env"] == {"A": "1"} and s["permissions"]["defaultMode"] == "auto"
    assert s["permissions"]["allow"][0] == "Bash(git status)" and len(s["permissions"]["allow"]) == 4
    backups = [f for f in os.listdir(sdir) if ".bak-humanizer-ko-" in f]
    assert len(backups) == 1 and json.loads((sdir / backups[0]).read_text(encoding="utf-8")) == original
    run(tmp_path)  # again: nothing to change, no second backup
    assert len(settings(tmp_path)["permissions"]["allow"]) == 4
    assert len([f for f in os.listdir(sdir) if ".bak-humanizer-ko-" in f]) == 1


def test_server_and_token_turn_collection_on_and_off(tmp_path):
    run(tmp_path, "--guidelines", "g", "--server", "http://kdb-host:8765/", "--token", "tok123")
    cfg = config(tmp_path)
    assert cfg["server"] == "http://kdb-host:8765" and cfg["token"] == "tok123" and cfg["harvest"]["enabled"] is True
    cfg["harvest"]["exclude_cwd"] = ["C:/work/secret"]
    (tmp_path / ".humanizer-ko" / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    run(tmp_path, "--harvest", "off")
    cfg = config(tmp_path)
    assert cfg["harvest"]["enabled"] is False and cfg["harvest"]["exclude_cwd"] == ["C:/work/secret"]
    assert cfg["token"] == "tok123" and cfg["guidelines"] == "g"  # an update keeps the earlier answers
    run(tmp_path, "--harvest", "on", "--harvest-dry-run", "on")
    assert config(tmp_path)["harvest"] == {"exclude_cwd": ["C:/work/secret"], "max_per_day": 30, "enabled": True, "dry_run": True}


def test_collection_cannot_be_on_without_a_server(tmp_path):
    run(tmp_path, "--harvest", "on")
    assert config(tmp_path)["harvest"]["enabled"] is False


def test_model_personal_rules_codex_and_claude_md(tmp_path):
    rules = tmp_path / "learned-rules.md"
    rules.write_text("## 규칙\n", encoding="utf-8")
    cdx = tmp_path / ".codex"
    cdx.mkdir()
    (cdx / "config.toml").write_text('model = "gpt-x"\n\n[features]\nmulti_agent = true\n', encoding="utf-8")
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "CLAUDE.md").write_text("# 전역 작업 지침\n\n- 기존 줄\n", encoding="utf-8")
    run(tmp_path, "--model", "opus", "--personal-rules", str(rules), "--codex", "--claude-md")
    run(tmp_path, "--model", "opus", "--codex", "--claude-md")  # twice: still one of each
    agent = (tmp_path / ".claude" / "agents" / "korean-auditor.md").read_text(encoding="utf-8")
    assert "\nmodel: opus\n" in agent
    assert config(tmp_path)["personal_rules"] == rules.as_posix()
    toml = (cdx / "agents" / "korean-auditor.toml").read_text(encoding="utf-8")
    assert toml.count("developer_instructions = '''") == 1 and "## Every run" in toml and "${CLAUDE_PLUGIN_ROOT}" not in toml
    assert "\nname: korean-auditor" not in toml  # the front matter stays out of the instructions
    conf = (cdx / "config.toml").read_text(encoding="utf-8")
    assert conf.count("[agents.korean-auditor]") == 1 and conf.startswith('model = "gpt-x"') and "multi_agent = true" in conf
    assert 'description = "Audit and correct Korean text' in conf
    md = (tmp_path / ".claude" / "CLAUDE.md").read_text(encoding="utf-8")
    assert md.count("korean-auditor") == 1 and md.startswith("# 전역 작업 지침\n\n- 기존 줄\n")


def test_uninstall_puts_everything_back(tmp_path):
    sdir = tmp_path / ".claude"
    sdir.mkdir()
    original = {"model": "opus", "permissions": {"defaultMode": "auto"}}
    (sdir / "settings.json").write_text(json.dumps(original), encoding="utf-8")
    (sdir / "CLAUDE.md").write_text("# 지침\n", encoding="utf-8")
    cdx = tmp_path / ".codex"
    cdx.mkdir()
    (cdx / "config.toml").write_text('model = "gpt-x"\n', encoding="utf-8")
    run(tmp_path, "--guidelines", "g", "--server", "http://h:8765", "--token", "t", "--codex", "--claude-md")
    run(tmp_path, "--uninstall")
    assert settings(tmp_path) == original
    assert not (sdir / "agents" / "korean-auditor.md").exists()
    assert not (tmp_path / ".humanizer-ko").exists()
    assert (sdir / "CLAUDE.md").read_text(encoding="utf-8") == "# 지침\n"
    assert (cdx / "config.toml").read_text(encoding="utf-8") == 'model = "gpt-x"\n'
    assert not (cdx / "agents" / "korean-auditor.toml").exists()


def test_uninstall_can_keep_data(tmp_path):
    run(tmp_path, "--guidelines", "g")
    (tmp_path / ".humanizer-ko" / "sent").mkdir()
    run(tmp_path, "--uninstall", "--keep-data")
    hk = tmp_path / ".humanizer-ko"
    assert (hk / "config.json").exists() and (hk / "sent").exists() and not (hk / "scripts").exists()
