"""Pull request bot for the guideline repository.

One proposal is one pull request that changes one prescription file. The bot opens it, asks the
document type's approver group for review, and counts:

  * only people listed in approvers.json on main; the denominator is the group's size
  * each person's last 찬성 (APPROVED) or 변경 요청 (CHANGES_REQUESTED) review, and only if
    the prescription file at the reviewed commit is the same as it is now: when the wording
    changes, earlier reviews drop out and the others are asked again
  * whoever edited the file on the branch counts as approving the wording they wrote

More than half approving merges it (at the checked commit, after the tree validates); half or
more against closes it; seven days expire it. A pull request that touches approvers.json or a
_node.md, or any file other than its prescription, is left for people to merge.

While the bot borrows a person's token, that person cannot review the bot's pull requests on
GitHub, so with `comment_approval = true` a comment `/찬성` or `/반대` from an approver counts
as a review of the current wording. `/되돌리기` on an auto-merged pull request asks to undo it.
"""
import datetime
import json
import re

import httpx

from . import autonomy
from . import compile as C
from . import db

APPROVE, REJECT, REVERT = "/찬성", "/반대", "/되돌리기"
LABELS = {"exception": "가지 예외", "new": "새 처방", "wording": "문구 수정", "retract": "철회", "revert": "되돌리기"}


class GitHub:
    """The few REST calls the bot needs. Works with github.com and GitHub Enterprise
    (api_url https://HOST/api/v3)."""

    def __init__(self, api_url, repo, token, timeout=30):
        self.repo = repo
        self.http = httpx.Client(base_url=api_url.rstrip("/"), timeout=timeout, headers={
            "Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "humanizer-kdb"})

    def _req(self, method, path, ok=(200, 201, 204), **kw):
        r = self.http.request(method, path, **kw)
        if r.status_code not in ok:
            raise RuntimeError("GitHub %s %s -> %s %s" % (method, path, r.status_code, r.text[:300]))
        return r.json() if r.content else {}

    def _all(self, path):
        out, page = [], 1
        while True:
            chunk = self._req("GET", path, params={"per_page": 100, "page": page})
            out.extend(chunk)
            if len(chunk) < 100:
                return out
            page += 1

    def whoami(self):
        return self._req("GET", "/user")["login"]

    def create_pr(self, title, body, head, base):
        return self._req("POST", "/repos/%s/pulls" % self.repo, json={"title": title, "body": body, "head": head, "base": base})

    def get_pr(self, n):
        return self._req("GET", "/repos/%s/pulls/%d" % (self.repo, n))

    def list_reviews(self, n):
        return self._all("/repos/%s/pulls/%d/reviews" % (self.repo, n))

    def list_commits(self, n):
        return self._all("/repos/%s/pulls/%d/commits" % (self.repo, n))

    def list_comments(self, n):
        return self._all("/repos/%s/issues/%d/comments" % (self.repo, n))

    def comment(self, n, body):
        return self._req("POST", "/repos/%s/issues/%d/comments" % (self.repo, n), json={"body": body})

    def request_reviewers(self, n, logins):
        if logins:
            self._req("POST", "/repos/%s/pulls/%d/requested_reviewers" % (self.repo, n), json={"reviewers": logins},
                      ok=(200, 201, 422))  # 422: the author or a non-collaborator is in the list

    def add_labels(self, n, labels):
        self._req("POST", "/repos/%s/issues/%d/labels" % (self.repo, n), json={"labels": labels}, ok=(200, 201, 404, 422))

    def merge(self, n, sha, title):
        r = self._req("PUT", "/repos/%s/pulls/%d/merge" % (self.repo, n), ok=(200, 405, 409, 422),
                      json={"sha": sha, "merge_method": "squash", "commit_title": title})
        return bool(r.get("merged")), r.get("message", "")

    def close(self, n):
        self._req("PATCH", "/repos/%s/pulls/%d" % (self.repo, n), json={"state": "closed"})

    def create_issue(self, title, body):
        return self._req("POST", "/repos/%s/issues" % self.repo, json={"title": title, "body": body})["number"]


def from_config(cfg, token):
    gh = cfg["github"]
    return GitHub(gh["api_url"], gh["repo"], token)


# ----------------------------------------------------------------- opening

def pr_branch(p):
    slug = re.sub(r"[^a-z0-9]+", "-", (p["branch"] or "root").lower()).strip("-")
    return "kdb/%d-%s-%s" % (p["id"], slug, p["symptom"])


def open_count(conn, grp):
    return conn.execute("SELECT COUNT(*) FROM proposals WHERE state='open' AND grp=?", (grp,)).fetchone()[0]


def validate(repo, sha, proposal=None, base=None):
    """Problems that forbid merging the commit: the tree must compile, and a bot pull request
    must change its own prescription file and nothing else."""
    _, errs = C.compile_tree(repo.read(sha), commit=sha)
    manual = []
    if proposal is not None and base:
        for path in repo.changed_paths(base, sha):
            if path == "approvers.json" or path.endswith("/_node.md"):
                manual.append("%s is changed: approver groups and branch structure are merged by people" % path)
            elif path != proposal["path"]:
                manual.append("%s is changed too: the bot merges one prescription file per pull request" % path)
    return errs, manual


def open_queued(conn, cfg, repo, gh, now=None):
    """Daily step 4: open pull requests for queued proposals, strongest first, at most
    `max_open_per_group` open per approver group. Strong proposals of a kind at automation
    level 1 are merged at once. Returns a list of what happened."""
    now = now or datetime.datetime.now()
    out = []
    rows = conn.execute("SELECT * FROM proposals WHERE state='queued' ORDER BY strength DESC, id").fetchall()
    if not rows:
        return out
    repo.sync()
    approvers = repo.approvers()
    bot = cfg["github"].get("bot_login") or ""
    for p in rows:
        auto = autonomy.may_auto_merge(conn, cfg, p, now)
        if not auto and open_count(conn, p["grp"]) >= cfg["github"]["max_open_per_group"]:
            continue
        base = repo.main_sha()
        current = repo.show(base, p["path"])
        if (p["content"] is None and current is None) or (p["content"] is not None and current == p["content"]):
            conn.execute("UPDATE proposals SET state='closed', resolved_at=?, note=? WHERE id=?",
                         (db.stamp(now), "main already has this", p["id"]))
            continue
        branch = pr_branch(p)
        try:
            head = repo.commit_on_branch(branch, base, {p["path"]: p["content"]}, p["title"])
            errs, _ = validate(repo, head)
            if errs:
                raise RuntimeError("does not validate: " + "; ".join(errs[:3]))
            repo.push(branch, force=True)
            pr = gh.create_pr(p["title"], p["body"], branch, repo.main)
        except RuntimeError as e:
            conn.execute("UPDATE proposals SET state='failed', resolved_at=?, note=? WHERE id=?",
                         (db.stamp(now), str(e)[:500], p["id"]))
            out.append({"id": p["id"], "action": "failed", "note": str(e)[:200]})
            continue
        number = pr["number"]
        conn.execute("UPDATE proposals SET state='open', pr_number=?, pr_url=?, pr_branch=?, head_sha=?, opened_at=?, asked_sha=? WHERE id=?",
                     (number, pr.get("html_url", ""), branch, head, db.stamp(now), head, p["id"]))
        gh.add_labels(number, [LABELS.get(p["kind"], p["kind"])] + (["auto"] if auto else []))
        if auto:
            merged, msg = gh.merge(number, head, p["title"])
            if merged:
                conn.execute("UPDATE proposals SET state='auto-merged', resolved_at=? WHERE id=?", (db.stamp(now), p["id"]))
                gh.comment(number, "자동 병합했습니다(자동화 1단계: 문제 %d개, θ %.2f). 되돌리려면 승인자가 이 PR에 `%s`를 댓글로 남기세요. "
                           "승인 그룹 과반이면 되돌립니다." % (p["n"], p["theta"], REVERT))
                repo.delete_branch(branch)
                repo.sync()  # main moved: the next proposal branches from the new main
                out.append({"id": p["id"], "action": "auto-merged", "pr": number, "title": p["title"]})
                continue
            conn.execute("UPDATE proposals SET note=? WHERE id=?", ("auto-merge refused: " + msg[:200], p["id"]))
        _, group = C.approver_group(approvers, p["branch"])
        gh.request_reviewers(number, [u for u in group if u.lower() != bot.lower()])
        out.append({"id": p["id"], "action": "opened", "pr": number, "title": p["title"]})
    if any(o["action"] == "auto-merged" for o in out):
        repo.publish_dist()
    return out


# ----------------------------------------------------------------- counting

def count_votes(repo, p, group, reviews, commits, comments, head, comment_approval, bot_login=""):
    """({login: True (for) | False (against)}, editors) for the wording at `head`."""
    members = {u.lower(): u for u in group}
    current = repo.show(head, p["path"]) if repo.fetch_sha(head) else None
    votes = {}
    for r in reviews:  # oldest first: the last one of each person wins
        login = ((r.get("user") or {}).get("login") or "").lower()
        if login not in members or r.get("state") not in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            continue
        if r["state"] == "DISMISSED":
            votes.pop(login, None)
            continue
        sha = r.get("commit_id") or ""
        same = bool(sha) and repo.fetch_sha(sha) and repo.show(sha, p["path"]) == current
        if same:
            votes[login] = r["state"] == "APPROVED"
        else:
            votes.pop(login, None)  # reviewed an earlier wording
    last_commit_at = max([(c.get("commit") or {}).get("committer", {}).get("date", "") for c in commits] or [""])
    if comment_approval:
        for c in comments:
            login = ((c.get("user") or {}).get("login") or "").lower()
            body = (c.get("body") or "").strip()
            if login in members and c.get("created_at", "") >= last_commit_at:
                if body.startswith(APPROVE):
                    votes[login] = True
                elif body.startswith(REJECT):
                    votes[login] = False
    editors = set()
    for c in commits[1:]:  # the bot makes only the first commit; whatever follows is a person's edit
        login = ((c.get("author") or {}).get("login") or "").lower()
        if login:
            editors.add(login)
    if current != p["content"]:
        for login in editors:
            if login in members:
                votes[login] = True  # they wrote the wording that is there now
    return votes, editors, current


def poll(conn, cfg, repo, gh, now=None):
    """Look at every open pull request of the bot: merge, close, expire, or ask again. Also
    handles requests to undo auto-merged ones, and keeps dist in step with main."""
    now = now or datetime.datetime.now()
    out = []
    repo.sync()
    approvers = repo.approvers()
    ghc = cfg["github"]
    bot = ghc.get("bot_login") or ""
    main_before = repo.main_sha()
    for p in conn.execute("SELECT * FROM proposals WHERE state='open' ORDER BY id").fetchall():
        n = p["pr_number"]
        try:
            pr = gh.get_pr(n)
            if pr.get("merged"):
                conn.execute("UPDATE proposals SET state='merged', manual=1, resolved_at=? WHERE id=?", (db.stamp(now), p["id"]))
                out.append({"id": p["id"], "action": "merged-by-hand", "pr": n})
                continue
            if pr.get("state") == "closed":
                conn.execute("UPDATE proposals SET state='closed', resolved_at=? WHERE id=?", (db.stamp(now), p["id"]))
                out.append({"id": p["id"], "action": "closed-by-hand", "pr": n})
                continue
            head = pr["head"]["sha"]
            _, group = C.approver_group(approvers, p["branch"])
            reviews, commits = gh.list_reviews(n), gh.list_commits(n)
            comments = gh.list_comments(n) if ghc.get("comment_approval") else []
            votes, editors, current = count_votes(repo, p, group, reviews, commits, comments, head,
                                                  ghc.get("comment_approval"), bot)
            edited = current != p["content"]
            yes = sum(1 for v in votes.values() if v)
            no = sum(1 for v in votes.values() if not v)
            size = max(1, len(group))
            conn.execute("UPDATE proposals SET head_sha=?, edited=? WHERE id=?", (head, 1 if edited else 0, p["id"]))
            age = (now - db.parse_stamp(p["opened_at"])).days
            if yes * 2 > size:
                errs, manual = validate(repo, head, p, repo.main_sha())
                if manual:
                    if not p["manual"]:
                        gh.comment(n, "과반이 찬성했지만 서버가 병합하지 않습니다. 사람이 병합해 주세요.\n\n- " + "\n- ".join(manual))
                        conn.execute("UPDATE proposals SET manual=1, note=? WHERE id=?", ("; ".join(manual)[:500], p["id"]))
                    out.append({"id": p["id"], "action": "left-for-people", "pr": n})
                    continue
                if errs:
                    note = "; ".join(errs)[:500]
                    if p["note"] != note:
                        gh.comment(n, "과반이 찬성했지만 형식 검사에 걸려 병합하지 못했습니다. 고친 뒤 다시 승인해 주세요.\n\n- " + "\n- ".join(errs[:8]))
                        conn.execute("UPDATE proposals SET note=? WHERE id=?", (note, p["id"]))
                    out.append({"id": p["id"], "action": "invalid", "pr": n, "note": note})
                    continue
                merged, msg = gh.merge(n, head, p["title"])
                if merged:
                    conn.execute("UPDATE proposals SET state='merged', resolved_at=?, note=? WHERE id=?",
                                 (db.stamp(now), "찬성 %d/%d" % (yes, size), p["id"]))
                    repo.delete_branch(p["pr_branch"])
                    out.append({"id": p["id"], "action": "merged", "pr": n, "yes": yes, "of": size, "edited": edited})
                else:
                    conn.execute("UPDATE proposals SET note=? WHERE id=?", ("merge refused: " + msg[:300], p["id"]))
                    out.append({"id": p["id"], "action": "merge-refused", "pr": n, "note": msg})
                continue
            if no * 2 >= size:
                gh.comment(n, "승인 그룹의 절반 이상이 반대해 닫습니다 (반대 %d/%d)." % (no, size))
                gh.close(n)
                conn.execute("UPDATE proposals SET state='rejected', resolved_at=?, note=? WHERE id=?",
                             (db.stamp(now), "반대 %d/%d" % (no, size), p["id"]))
                repo.delete_branch(p["pr_branch"])
                out.append({"id": p["id"], "action": "rejected", "pr": n})
                continue
            if age >= ghc["pr_expire_days"]:
                gh.comment(n, "%d일 동안 과반에 이르지 못해 닫습니다 (찬성 %d, 반대 %d, 그룹 %d명)." % (ghc["pr_expire_days"], yes, no, size))
                gh.close(n)
                conn.execute("UPDATE proposals SET state='expired', resolved_at=? WHERE id=?", (db.stamp(now), p["id"]))
                repo.delete_branch(p["pr_branch"])
                out.append({"id": p["id"], "action": "expired", "pr": n})
                continue
            if edited and p["asked_sha"] != head:
                others = [u for u in group if u.lower() not in votes and u.lower() != bot.lower()]
                gh.request_reviewers(n, others)
                gh.comment(n, "문구가 바뀌었습니다. 이전 승인은 세지 않으니 바뀐 문구를 다시 리뷰해 주세요. "
                           "고친 분(%s)은 찬성으로 셉니다." % ", ".join(sorted(editors)) if editors else "문구가 바뀌었습니다. 다시 리뷰해 주세요.")
                conn.execute("UPDATE proposals SET asked_sha=? WHERE id=?", (head, p["id"]))
                out.append({"id": p["id"], "action": "asked-again", "pr": n})
        except RuntimeError as e:
            out.append({"id": p["id"], "action": "error", "pr": n, "note": str(e)[:200]})
    out.extend(check_reverts(conn, cfg, repo, gh, approvers, now))
    repo.sync()
    status, detail = repo.publish_dist()
    if status == "published":
        out.append({"action": "dist-published", "main": detail[:7]})
    elif status == "invalid":
        out.append({"action": "dist-invalid", "note": detail})
    return out


def check_reverts(conn, cfg, repo, gh, approvers, now):
    """Undo an auto-merged prescription when more than half of its approver group asked for it."""
    out = []
    since = db.stamp(now - datetime.timedelta(days=cfg["autonomy"]["demote_days"]))
    for p in conn.execute("SELECT * FROM proposals WHERE state='auto-merged' AND resolved_at>=?", (since,)).fetchall():
        _, group = C.approver_group(approvers, p["branch"])
        members = {u.lower() for u in group}
        try:
            asked = {((c.get("user") or {}).get("login") or "").lower() for c in gh.list_comments(p["pr_number"])
                     if (c.get("body") or "").strip().startswith(REVERT)} & members
            if len(asked) * 2 <= max(1, len(group)):
                continue
            repo.sync()
            base = repo.main_sha()
            merge_commit = repo.git("log", "-1", "--format=%H", base, "--", p["path"]).strip()
            before = repo.show(merge_commit + "^", p["path"]) if merge_commit else None
            title = "[%s] %s 되돌리기: #%d 자동 병합 취소" % (p["branch"] or "뿌리", p["symptom"], p["pr_number"])
            body = "승인자 %s의 요청으로 #%d을 되돌립니다. '%s' 종류는 자동화 0단계로 내려가 %d일간 머뭅니다." % (
                ", ".join(sorted(asked)), p["pr_number"], LABELS.get(p["kind"], p["kind"]), cfg["autonomy"]["demote_days"])
            grp, _ = C.approver_group(approvers, p["branch"])
            rid = conn.execute(
                "INSERT INTO proposals(branch, symptom, kind, action, path, content, title, body, grp, n, theta, people, source, "
                "state, reverts, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'revert','queued',?,?)",
                (p["branch"], p["symptom"], "revert", "삭제" if before is None else C.parse_rx(before)["action"], p["path"], before,
                 title, body, grp, p["n"], p["theta"], p["people"], p["id"], db.stamp(now))).lastrowid
            branch = "kdb/%d-revert-%d" % (rid, p["pr_number"])
            head = repo.commit_on_branch(branch, base, {p["path"]: before}, title)
            repo.push(branch, force=True)
            pr = gh.create_pr(title, body, branch, repo.main)
            gh.add_labels(pr["number"], [LABELS["revert"]])
            merged, msg = gh.merge(pr["number"], head, title)
            if not merged:
                raise RuntimeError("revert merge refused: " + msg)
            conn.execute("UPDATE proposals SET state='merged', pr_number=?, pr_url=?, pr_branch=?, head_sha=?, opened_at=?, resolved_at=? WHERE id=?",
                         (pr["number"], pr.get("html_url", ""), branch, head, db.stamp(now), db.stamp(now), rid))
            conn.execute("UPDATE proposals SET state='reverted', note=? WHERE id=?", ("reverted by #%d" % pr["number"], p["id"]))
            repo.delete_branch(branch)
            until = autonomy.demote(conn, cfg, p["kind"], now)
            gh.comment(p["pr_number"], "되돌렸습니다 (#%d). '%s' 종류의 자동 병합은 %s까지 멈춥니다." % (
                pr["number"], LABELS.get(p["kind"], p["kind"]), until[:10]))
            out.append({"id": p["id"], "action": "reverted", "pr": p["pr_number"], "by": pr["number"], "kind": p["kind"]})
        except RuntimeError as e:
            out.append({"id": p["id"], "action": "error", "pr": p["pr_number"], "note": str(e)[:200]})
    return out


# ----------------------------------------------------------------- notice

def notice(conn, cfg, gh, day, lines):
    """Daily step 7: one comment on the pinned issue. People subscribed to it get GitHub's mail."""
    number = cfg["github"].get("notice_issue") or db.get_meta(conn, "notice_issue")
    if not number:
        number = gh.create_issue("한국어 지침 투표 알림",
                                 "매일 아침 오늘의 투표 문제와 지침 변경 요약이 이 이슈에 댓글로 올라옵니다. "
                                 "메일로 받으려면 이 이슈를 구독(Subscribe)하세요.")
        db.set_meta(conn, "notice_issue", number)
    gh.comment(int(number), "\n".join(lines))
    return int(number)
