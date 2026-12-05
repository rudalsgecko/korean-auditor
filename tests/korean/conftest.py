"""Shared fixtures: the client scripts on sys.path, an isolated home folder, the bundled
guideline tree compiled, and a copy of that tree to edit."""
import copy
import json
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
KOREAN = os.path.join(ROOT, "korean")
SCRIPTS = os.path.join(KOREAN, "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, KOREAN)

import kdb  # noqa: E402
import tree as tree_mod  # noqa: E402

GUIDELINES = os.path.join(ROOT, "guidelines")


@pytest.fixture(scope="session")
def _bundled():
    g, errs = tree_mod.load_dir(GUIDELINES)
    assert not errs, errs
    return g


@pytest.fixture
def seed(_bundled):
    """The guideline tree shipped in guidelines/, compiled."""
    return copy.deepcopy(_bundled)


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


@pytest.fixture
def tree_dir(tmp_path):
    """A copy of guidelines/ to edit; point config.json's guidelines_dir at it."""
    d = tmp_path / "guidelines"
    shutil.copytree(GUIDELINES, str(d))
    return d


def write_config(home, **cfg):
    (home / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
