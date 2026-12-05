"""Server configuration: config.toml for settings, .env for secrets, KDB_* environment overrides.

Every path in config.toml is relative to the project folder unless absolute.
"""
import os
import subprocess
import sys

try:
    import tomllib as _toml  # Python 3.11+
except ModuleNotFoundError:  # Python 3.10
    import tomli as _toml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DEFAULTS = {
    "server": {"host": "0.0.0.0", "port": 8765, "public_url": "http://127.0.0.1:8765"},
    "paths": {"data": "data", "logs": "logs", "client": "../korean"},
    "daily": {"problems_per_person": 5, "measure_share": 0.15, "pool_target": 40},
    "votes": {"first_round": 3, "second_round": 5},
    "evidence": {
        "prior_weight": 4, "min_problems": 8, "min_people": 4, "max_child_share": 0.8,
        "fix_at": 0.70, "keep_at": 0.30, "retract_fix_below": 0.55, "retract_keep_above": 0.45,
        "proposal_cooldown_days": 30, "regrow_ratio": 0.5,
        "split_min_problems": 20, "split_low": 0.40, "split_high": 0.60,
    },
    "llm": {
        "claude": "", "model": "sonnet", "effort": "medium", "timeout": 120,
        "daily_budget_usd": 5.0, "measure_model": "", "measure_effort": "",
    },
    "github": {
        "api_url": "https://api.github.com", "repo": "", "git_url": "", "main": "main", "dist": "dist",
        "token_env": "KDB_GITHUB_TOKEN", "token_cmd": "", "notice_issue": 0,
        "pr_expire_days": 7, "max_open_per_group": 3, "poll_minutes": 10,
        "comment_approval": False, "bot_login": "",
    },
    "autonomy": {
        "window": 20, "promote_ratio": 0.90, "strong_problems": 12, "strong_fix": 0.85, "strong_keep": 0.15,
        "demote_days": 30,
    },
    "ingest": {"max_segments_per_post": 200, "min_hangul_ratio": 0.30, "max_chars": 600},
}

_cached = None


def _merge(base, over):
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in base.items()}
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    return out


def load_env_file(path):
    """KEY=VALUE lines of .env go into os.environ unless already set."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def load(path=None, reload=False):
    global _cached
    if _cached is not None and not reload and path is None:
        return _cached
    root = os.environ.get("KDB_ROOT") or ROOT
    load_env_file(os.path.join(root, ".env"))
    cfg_path = path or os.environ.get("KDB_CONFIG") or os.path.join(root, "config.toml")
    data = {}
    if os.path.exists(cfg_path):
        with open(cfg_path, "rb") as f:
            data = _toml.load(f)
    cfg = _merge(DEFAULTS, data)
    cfg["root"] = root
    for key in ("data", "logs", "client"):
        env = os.environ.get("KDB_" + key.upper() + "_DIR")
        p = env or cfg["paths"][key]
        cfg["paths"][key] = os.path.normpath(p if os.path.isabs(p) else os.path.join(root, p))
    if path is None:
        _cached = cfg
    return cfg


def db_path(cfg):
    return os.path.join(cfg["paths"]["data"], "kdb.sqlite3")


def repo_dir(cfg):
    """Local clone of the guideline repository the bot commits from."""
    return os.path.join(cfg["paths"]["data"], "guidelines-repo")


def github_token(cfg):
    gh = cfg["github"]
    token = os.environ.get(gh.get("token_env") or "KDB_GITHUB_TOKEN", "")
    if not token and gh.get("token_cmd"):
        flags = 0x08000000 if os.name == "nt" else 0
        try:
            token = subprocess.run(gh["token_cmd"], shell=True, capture_output=True, timeout=20,
                                   creationflags=flags).stdout.decode("utf-8", "replace").strip()
        except (OSError, subprocess.SubprocessError):
            token = ""
    return token


def client():
    """Import the client scripts (kdb, ko_lint) from korean/ in this repository, so the server labels
    and checks text with the very code the agent runs."""
    scripts = os.path.join(load()["paths"]["client"], "scripts")
    if scripts not in sys.path:
        if not os.path.exists(os.path.join(scripts, "kdb.py")):
            raise RuntimeError("client scripts not found at %s (set [paths] client in config.toml)" % scripts)
        sys.path.insert(0, scripts)
    import kdb
    import ko_lint
    return kdb, ko_lint
