"""Shared fixtures: the client scripts on sys.path, an isolated home folder, and a local git
repository that plays the guideline remote."""
import copy
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
KOREAN = os.path.join(ROOT, "korean")
SCRIPTS = os.path.join(KOREAN, "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, KOREAN)

import kdb  # noqa: E402


@pytest.fixture
def seed():
    with open(os.path.join(KOREAN, "seed-guidelines.json"), encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def tree(seed):
    """Seed guidelines plus branch prescriptions, as the tree looks once votes have grown it."""
    g = copy.deepcopy(seed)
    g["nodes"]["pr/change"]["rx"]["purpose-frame"] = {
        "action": "고침", "method": "기존 동작을 먼저, 바뀐 동작을 다음에 쓴다", "as_is": "", "to_be": "", "evidence": ""}
    g["nodes"]["defect/repro"]["rx"]["long-sentence"] = {
        "action": "그대로", "method": "재현 조건과 횟수는 줄이지 않는다", "as_is": "", "to_be": "", "evidence": ""}
    g["nodes"]["defect"]["rx"]["filler-noun"] = {
        "action": "그대로", "method": "특정 대상을 가리키는 '해당'은 둔다", "as_is": "", "to_be": "", "evidence": ""}
    return g


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HUMANIZER_KO_HOME", str(h))
    return h


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@example.com"] + list(args),
                   check=True, capture_output=True)


@pytest.fixture
def remote(tmp_path, seed):
    """A git repository with a dist branch holding guidelines.json. Returns (path, publish):
    publish(guidelines) commits a new version."""
    path = tmp_path / "remote"
    path.mkdir()
    git(path, "init", "--quiet", "-b", "dist")

    def publish(g):
        (path / "guidelines.json").write_text(json.dumps(g, ensure_ascii=False), encoding="utf-8")
        git(path, "add", "-A")
        git(path, "commit", "--quiet", "-m", "dist")

    publish(seed)
    return path, publish


def write_config(home, **cfg):
    (home / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
