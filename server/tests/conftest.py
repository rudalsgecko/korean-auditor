"""Shared fixtures: an isolated data folder, a local git repository that plays the guideline
remote, a fake GitHub API that merges into that repository, and a fake LLM."""
import copy
import datetime
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "seed"))

from kdbsrv import config, db, evidence, gitrepo  # noqa: E402

T0 = datetime.datetime(2026, 12, 7, 8, 0, 0)
APPROVERS = ["a1", "a2", "a3"]


def git(path, *args):
    return subprocess.run(["git", "-C", str(path)] + list(args), check=True, capture_output=True).stdout.decode("utf-8").strip()


@pytest.fixture(scope="session")
def seed_bare(tmp_path_factory):
    """Built once: a bare repository with main (seed tree) and dist."""
    import build_seed
    base = tmp_path_factory.mktemp("seed")
    src = base / "seed-src"
    gitrepo.create_seed_repo(str(src), build_seed.build(APPROVERS))
    bare = base / "remote.git"
    subprocess.run(["git", "clone", "--quiet", "--bare", str(src), str(bare)], check=True, capture_output=True)
    return bare


@pytest.fixture
def remote(tmp_path, seed_bare):
    """A fresh copy of the seed repository for each test, as the guideline remote."""
    import shutil
    bare = tmp_path / "remote.git"
    shutil.copytree(str(seed_bare), str(bare))
    return bare


@pytest.fixture(scope="session")
def seed_g(seed_bare):
    guidelines, errs, _ = gitrepo.GuidelinesRepo(str(seed_bare)).guidelines()
    assert not errs, errs
    return guidelines


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    """Configuration with its own data folder. The guideline remote is tmp_path/remote.git, which
    exists only in tests that ask for the `remote` fixture; without it the server falls back to
    the client's seed guidelines, and no git work is done."""
    monkeypatch.setenv("KDB_NO_POLLER", "1")
    monkeypatch.delenv("KDB_GITHUB_TOKEN", raising=False)
    c = copy.deepcopy(config.load(os.path.join(ROOT, "config.toml")))
    c["paths"]["data"] = str(tmp_path / "data")
    c["paths"]["logs"] = str(tmp_path / "logs")
    c["github"].update(repo="org/ko-guidelines", git_url=str(tmp_path / "remote.git"), token_cmd="",
                       comment_approval=False, bot_login="kdb-bot", notice_issue=0)
    c["llm"]["daily_budget_usd"] = 5.0
    return c


@pytest.fixture
def conn(cfg):
    c = db.connect(config.db_path(cfg))
    yield c
    c.close()


@pytest.fixture
def repo(cfg, remote):
    r = gitrepo.GuidelinesRepo.from_config(cfg)
    r.sync()
    return r


@pytest.fixture
def g(seed_g):
    return copy.deepcopy(seed_g)


@pytest.fixture
def client_lib():
    return config.client()


class FakeGitHub:
    """In-memory pull requests on top of the real bare repository: merge really moves main."""

    def __init__(self, remote, login="kdb-bot"):
        self.remote, self.login = str(remote), login
        self.prs, self.issues, self.calls = {}, {}, []
        self.next = 1
        self.refuse_merge = False

    def _sha(self, ref):
        return git(self.remote, "rev-parse", ref)

    def whoami(self):
        return self.login

    def create_pr(self, title, body, head, base):
        n, self.next = self.next, self.next + 1
        self.prs[n] = {"number": n, "title": title, "body": body, "head_ref": head, "base": base, "state": "open",
                       "merged": False, "reviews": [], "comments": [], "labels": [], "requested": [],
                       "html_url": "https://example.test/pr/%d" % n}
        return {"number": n, "html_url": self.prs[n]["html_url"]}

    def get_pr(self, n):
        pr = self.prs[n]
        sha = pr.get("final_sha") or self._sha("refs/heads/" + pr["head_ref"])
        return {"number": n, "state": pr["state"], "merged": pr["merged"], "head": {"sha": sha}, "user": {"login": self.login}}

    def list_reviews(self, n):
        return list(self.prs[n]["reviews"])

    def list_commits(self, n):
        pr = self.prs[n]
        out = git(self.remote, "log", "--reverse", "--format=%H|%an|%cI", "%s..refs/heads/%s" % (pr["base"], pr["head_ref"]))
        return [{"sha": s, "author": {"login": a}, "commit": {"committer": {"date": d}}}
                for s, a, d in (line.split("|") for line in out.splitlines() if line)]

    def list_comments(self, n):
        return list((self.prs.get(n) or self.issues.get(n) or {"comments": []})["comments"])

    def comment(self, n, body):
        target = self.prs.get(n) or self.issues.setdefault(n, {"comments": []})
        target["comments"].append({"user": {"login": self.login}, "body": body, "created_at": "2000-01-01T00:00:00Z"})

    def request_reviewers(self, n, logins):
        self.prs[n]["requested"].append(list(logins))

    def add_labels(self, n, labels):
        self.prs[n]["labels"] += labels

    def merge(self, n, sha, title):
        pr = self.prs[n]
        head = self._sha("refs/heads/" + pr["head_ref"])
        if self.refuse_merge or sha != head:
            return False, "head moved" if sha != head else "refused"
        main = self._sha("refs/heads/" + pr["base"])
        tree = git(self.remote, "merge-tree", "--write-tree", main, head).splitlines()[0]
        commit = subprocess.run(["git", "-C", self.remote, "-c", "user.name=merge", "-c", "user.email=m@example.com",
                                 "commit-tree", tree, "-p", main, "-m", title], check=True, capture_output=True).stdout.decode().strip()
        git(self.remote, "update-ref", "refs/heads/" + pr["base"], commit)
        pr.update(state="closed", merged=True, final_sha=head)
        return True, ""

    def close(self, n):
        pr = self.prs[n]
        pr.update(state="closed", final_sha=self._sha("refs/heads/" + pr["head_ref"]))

    def create_issue(self, title, body):
        n, self.next = self.next, self.next + 1
        self.issues[n] = {"title": title, "body": body, "comments": []}
        return n

    # ---- what people do
    def review(self, n, login, state="APPROVED", sha=None):
        pr = self.prs[n]
        pr["reviews"].append({"user": {"login": login}, "state": state,
                              "commit_id": sha or self._sha("refs/heads/" + pr["head_ref"])})

    def say(self, n, login, body, at="2099-01-01T00:00:00Z"):
        self.prs[n]["comments"].append({"user": {"login": login}, "body": body, "created_at": at})

    def edit(self, n, path, text, login):
        """A person pushes a wording change to the pull request branch."""
        pr = self.prs[n]
        r = gitrepo.GuidelinesRepo(self.remote, name=login, email=login + "@example.com")
        return r.commit_on_branch(pr["head_ref"], self._sha("refs/heads/" + pr["head_ref"]), {path: text}, "문구 수정")


@pytest.fixture
def gh(remote):
    return FakeGitHub(remote)


class FakeLLM:
    """Stands in for llm.run_json: answers from a function and records to the ledger like the real one."""

    def __init__(self, answer=None, cost=0.01):
        self.answer, self.cost, self.calls = answer, cost, []

    def __call__(self, cfg, conn, day, purpose, system, prompt, schema, model=None, effort=None, now=None):
        self.calls.append((purpose, prompt))
        data = self.answer(purpose, prompt) if callable(self.answer) else self.answer
        conn.execute("INSERT INTO ledger(day, purpose, model, cost_usd, ok, created_at) VALUES (?,?,?,?,?,?)",
                     (day, purpose, "fake", self.cost, 1 if data else 0, db.stamp(now)))
        return data, {"ok": bool(data), "cost_usd": self.cost, "note": "", "model": "fake"}


@pytest.fixture
def fake_llm():
    return FakeLLM


# ----------------------------------------------------------------- builders

def add_people(conn, n, consent=True, start=1):
    return [db.add_person(conn, "p%d" % i, consent=consent, github="u%d" % i, now=T0)[0] for i in range(start, start + n)]


def make_problem(conn, branch="pr", symptom="light-verb", target="테스트를 진행했습니다.", a="테스트했습니다.",
                 b="테스트를 돌렸습니다.", owner=None, kind="evidence", heading=""):
    options = [{"key": "orig", "text": target, "side": "keep", "sentence": target},
               {"key": "a", "text": a, "side": "fix", "sentence": a},
               {"key": "b", "text": b, "side": "fix", "sentence": b}]
    if kind != "evidence":
        options = options[:2]
    return conn.execute(
        "INSERT INTO problems(kind, owner_id, doctype, branch, symptom, heading, prev, original, target, options, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (kind, owner, branch.split("/")[0], branch, symptom if kind == "evidence" else None, heading, "", target, target,
         json.dumps(options, ensure_ascii=False), db.stamp(T0))).lastrowid


def cast(conn, cfg, g, problem_id, votes, now=T0):
    """votes: [(person_id, choice)]. Creates the assignment each vote needs."""
    for person_id, choice in votes:
        aid = conn.execute("INSERT INTO assignments(person_id, problem_id, day, position, order_json) VALUES (?,?,?,?,?)",
                           (person_id, problem_id, now.strftime("%Y-%m-%d"), 0, '["orig","a","b"]')).lastrowid
        res = evidence.record_vote(conn, cfg, g, person_id, aid, choice, now=now)
        assert res["ok"], res


def decide(conn, cfg, g, people, branch, symptom, verdict, n=1, **kw):
    """n closed problems in a cell, each decided 3:0. The voters rotate through `people`."""
    ids = []
    start = conn.execute("SELECT COUNT(*) FROM problems").fetchone()[0]
    for i in range(n):
        pid = make_problem(conn, branch, symptom, **kw)
        voters = [people[(start + i + k) % len(people)] for k in range(3)]
        cast(conn, cfg, g, pid, [(p, "orig" if verdict == "keep" else "a") for p in voters])
        ids.append(pid)
    return ids
