"""Plugin layout: an agent Claude calls on its own, skills only people call, and no hooks."""
import os
import re

from conftest import ROOT


def frontmatter(path):
    text = open(path, encoding="utf-8").read()
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert m, path
    return m.group(1)


def test_skills_run_only_when_a_person_calls_them():
    skills = os.path.join(ROOT, "skills")
    names = sorted(os.listdir(skills))
    assert names == ["audit", "report"]
    for name in names:
        fm = frontmatter(os.path.join(skills, name, "SKILL.md"))
        assert "disable-model-invocation: true" in fm, name
        assert "${CLAUDE_PLUGIN_ROOT}/korean/scripts/" in fm, name  # allowed-tools for its own scripts


def test_report_skill_preapproves_only_the_draft():
    fm = frontmatter(os.path.join(ROOT, "skills", "report", "SKILL.md"))
    rules = [line.strip() for line in fm.splitlines() if line.strip().startswith("- Bash(")]
    assert rules and all("--dry-run" in r for r in rules)


def test_agent_is_model_invoked_and_there_are_no_hooks():
    fm = frontmatter(os.path.join(ROOT, "agents", "korean-auditor.md"))
    assert "disable-model-invocation" not in fm and "Use proactively" in fm
    assert not os.path.exists(os.path.join(ROOT, "hooks"))
