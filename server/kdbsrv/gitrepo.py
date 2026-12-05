"""Git side of the guideline repository: the server's clone, one-file commits, and the dist branch.

Commits are built with plumbing commands and a temporary index, so the clone needs no working
tree and nothing is ever checked out.
"""
import base64
import os
import tempfile

from . import compile as C
from . import config

BOT_NAME = "humanizer-kdb"
BOT_EMAIL = "humanizer-kdb@localhost"
_TREES = {}      # (repository, commit) -> {path: text}; a commit never changes
_COMPILED = {}   # (repository, commit) -> (guidelines, errors)


class GuidelinesRepo:
    def __init__(self, path, url="", token="", main="main", dist="dist", name=BOT_NAME, email=BOT_EMAIL):
        self.path, self.url, self.token, self.main, self.dist = path, url, token, main, dist
        self.name, self.email = name, email

    @classmethod
    def from_config(cls, cfg):
        gh = cfg["github"]
        return cls(config.repo_dir(cfg), gh.get("git_url", ""), config.github_token(cfg), gh["main"], gh["dist"],
                   gh.get("bot_name") or BOT_NAME, gh.get("bot_email") or BOT_EMAIL)

    # ------------------------------------------------------------- plumbing
    def env(self, index=None):
        env = dict(os.environ)
        env.update({"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never",
                    "GIT_AUTHOR_NAME": self.name, "GIT_AUTHOR_EMAIL": self.email,
                    "GIT_COMMITTER_NAME": self.name, "GIT_COMMITTER_EMAIL": self.email})
        if index:
            env["GIT_INDEX_FILE"] = index
        if self.token and self.url.startswith("http"):
            basic = base64.b64encode(("x-access-token:" + self.token).encode()).decode()
            env.update({"GIT_CONFIG_COUNT": "2",
                        "GIT_CONFIG_KEY_0": "http.extraheader", "GIT_CONFIG_VALUE_0": "Authorization: Basic " + basic,
                        "GIT_CONFIG_KEY_1": "credential.helper", "GIT_CONFIG_VALUE_1": ""})
        return env

    def git(self, *args, check=True, input=None, index=None, timeout=120):
        return C.git(self.path, *args, check=check, input=input, env=self.env(index), timeout=timeout)

    def ensure(self):
        """Create the bare clone on first use."""
        if os.path.isdir(os.path.join(self.path, "objects")):
            return
        os.makedirs(self.path, exist_ok=True)
        C.git(self.path, "init", "--quiet", "--bare")

    def sync(self):
        """Fetch main, dist and every pull request branch the bot pushed."""
        self.ensure()
        if not self.url:
            return
        self.git("fetch", "--quiet", "--prune", self.url, "+refs/heads/*:refs/remotes/origin/*")

    def sha(self, ref):
        out = self.git("rev-parse", "--verify", "--quiet", ref + "^{commit}", check=False).strip()
        return out or ""

    def main_ref(self):
        return "refs/remotes/origin/" + self.main if self.url else "refs/heads/" + self.main

    def main_sha(self):
        return self.sha(self.main_ref())

    def dist_ref(self):
        return "refs/remotes/origin/" + self.dist if self.url else "refs/heads/" + self.dist

    def fetch_sha(self, sha):
        """Make a commit of a pull request available locally (forks or edited branches)."""
        if self.sha(sha):
            return True
        self.git("fetch", "--quiet", self.url, sha, check=False)
        return bool(self.sha(sha))

    def read(self, ref):
        sha = self.sha(ref)
        key = (self.path, sha)
        if not sha:
            return {}
        if key not in _TREES:
            if len(_TREES) > 64:
                _TREES.clear()
            _TREES[key] = C.read_git(self.path, sha)
        return dict(_TREES[key])

    def show(self, ref, path):
        """Content of a file at a commit, or None when it does not exist there."""
        try:
            return C.git_raw(self.path, "show", "%s:%s" % (ref, path)).decode("utf-8", "replace")
        except RuntimeError:
            return None

    def changed_paths(self, base, head):
        out = self.git("diff", "--name-only", "-z", "%s...%s" % (base, head), check=False)
        return [p for p in out.split("\0") if p]

    def _commit(self, parent, changes, message, replace_tree=False):
        """Commit {path: text or None (delete)} on top of `parent` ('' for a root commit)."""
        fd, index = tempfile.mkstemp(prefix="kdb-index-")
        os.close(fd)
        os.remove(index)
        try:
            if parent and not replace_tree:
                self.git("read-tree", parent, index=index)
            else:
                self.git("read-tree", "--empty", index=index)
            for path, text in changes.items():
                if text is None:  # mode 0 removes the entry; works in a bare repository
                    line = "0 %s%s%s%s" % ("0" * 40, chr(9), path, chr(10))
                    self.git("update-index", "--index-info", input=line.encode("utf-8"), index=index)
                    continue
                blob = self.git("hash-object", "-w", "--stdin", input=text.encode("utf-8")).strip()
                self.git("update-index", "--add", "--cacheinfo", "100644,%s,%s" % (blob, path), index=index)
            tree = self.git("write-tree", index=index).strip()
            args = ["commit-tree", tree, "-m", message]
            if parent:
                args += ["-p", parent]
            return self.git(*args).strip()
        finally:
            if os.path.exists(index):
                os.remove(index)

    # ------------------------------------------------------------- bot operations
    def commit_on_branch(self, branch, base, changes, message):
        """New branch `branch` = `base` plus one commit. Returns the commit."""
        commit = self._commit(base, changes, message)
        self.git("update-ref", "refs/heads/" + branch, commit)
        return commit

    def push(self, branch, force=False):
        if not self.url:
            return
        spec = "%srefs/heads/%s:refs/heads/%s" % ("+" if force else "", branch, branch)
        self.git("push", "--quiet", self.url, spec)

    def delete_branch(self, branch):
        self.git("update-ref", "-d", "refs/heads/" + branch, check=False)
        if self.url:
            self.git("push", "--quiet", self.url, ":refs/heads/" + branch, check=False)

    def publish_dist(self, force=False):
        """Compile main and move dist to the result. Returns (status, detail):
        'published', 'current' (dist already built from this main), 'invalid' (main does not compile)."""
        main = self.main_sha()
        if not main:
            return "invalid", "no %s branch" % self.main
        old = self.sha(self.dist_ref())
        if old and not force:
            cur = self.show(old, "guidelines.json")
            if cur and '"source_commit": "%s"' % main in cur:
                return "current", main
        g, errs = C.compile_tree(self.read(main), commit=main)
        if errs:
            return "invalid", "; ".join(errs[:5])
        commit = self._commit(old, {"guidelines.json": C.dump(g), "TREE.md": C.tree_md(g)},
                              "dist: main %s 컴파일" % main[:7], replace_tree=True)
        self.git("update-ref", "refs/heads/" + self.dist, commit)
        self.push(self.dist)
        if self.url:
            self.git("update-ref", "refs/remotes/origin/" + self.dist, commit)
        return "published", main

    def guidelines(self):
        """(compiled guidelines of main, errors, main sha)."""
        main = self.main_sha()
        if not main:
            return {}, ["no main branch"], main
        key = (self.path, main)
        if key not in _COMPILED:
            if len(_COMPILED) > 16:
                _COMPILED.clear()
            _COMPILED[key] = C.compile_tree(self.read(main), commit=main)
        g, errs = _COMPILED[key]
        return g, errs, main

    def approvers(self):
        import json
        main = self.main_sha()
        text = self.show(main, "approvers.json") if main else None
        try:
            return json.loads(text or "{}")
        except ValueError:
            return {}


def create_seed_repo(path, files, name=BOT_NAME, email=BOT_EMAIL):
    """A new non-bare repository at `path` with main = the seed tree and dist = its compiled form."""
    os.makedirs(path, exist_ok=True)
    if os.path.exists(os.path.join(path, ".git")):
        raise RuntimeError("%s is already a git repository" % path)
    C.git(path, "init", "--quiet", "-b", "main")
    for rel, text in files.items():
        full = os.path.join(path, rel)
        os.makedirs(os.path.dirname(full) or path, exist_ok=True)
        with open(full, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    repo = GuidelinesRepo(os.path.join(path, ".git"), name=name, email=email)
    C.git(path, "add", "-A")
    C.git(path, "-c", "user.name=" + name, "-c", "user.email=" + email, "commit", "--quiet", "-m",
          "시드 지침: 금지어, 증상 사전, 뿌리 처방, 문서 유형 가지")
    status, detail = repo.publish_dist()
    if status != "published":
        raise RuntimeError("seed tree does not compile: " + detail)
    return repo
