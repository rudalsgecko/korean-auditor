"""Pull request bot against a fake GitHub API and a real local git repository: majority,
re-approval after an edit, rejection, expiry, files the bot must not merge, automation."""
import datetime
import json

import pytest

from conftest import APPROVERS, T0, git
from kdbsrv import autonomy
from kdbsrv import compile as C
from kdbsrv import db, ghbot

PATH = "nodes/pr/change/light-verb.md"
KEEP = C.format_rx("기능 동사", "그대로", "PR의 변경 내용에서는 '진행하다'를 그대로 둔다", "테스트를 진행했습니다.", "",
                   "문제 8개, 5명, 그대로 100% (θ 0.17, 2026-12-07)")


def queue(conn, branch="pr/change", symptom="light-verb", content=KEEP, kind="exception", n=8, theta=0.17, strength=0.5,
          source="votes", grp="default", action="그대로"):
    return conn.execute(
        "INSERT INTO proposals(branch, symptom, kind, action, path, content, title, body, grp, n, theta, people, strength, source, "
        "state, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,'queued',?)",
        (branch, symptom, kind, action, C.rx_path(branch, symptom), content,
         "[%s] %s %s: 문제 %d개, 5명" % (branch or "뿌리", symptom, action, n), "본문", grp, n, theta, 5, strength, source,
         db.stamp(T0))).lastrowid


def prop(conn, pid):
    return conn.execute("SELECT * FROM proposals WHERE id=?", (pid,)).fetchone()


def opened(conn, cfg, repo, gh, **kw):
    pid = queue(conn, **kw)
    events = ghbot.open_queued(conn, cfg, repo, gh, T0)
    return pid, prop(conn, pid)["pr_number"], events


def main_file(remote, path=PATH):
    import subprocess
    p = subprocess.run(["git", "-C", str(remote), "show", "refs/heads/main:" + path], capture_output=True)
    return p.stdout.decode("utf-8") if p.returncode == 0 else None


def dist_has(remote, text):
    return text in git(remote, "show", "refs/heads/dist:guidelines.json")


# ----------------------------------------------------------------- opening

def test_opening_pushes_one_file_and_asks_the_group(conn, cfg, repo, gh, remote):
    pid, n, events = opened(conn, cfg, repo, gh)
    p = prop(conn, pid)
    assert p["state"] == "open" and events[0]["action"] == "opened"
    pr = gh.prs[n]
    assert pr["title"].startswith("[pr/change] light-verb 그대로") and pr["labels"] == ["가지 예외"]
    assert pr["requested"] == [APPROVERS]
    assert git(remote, "diff", "--name-only", "refs/heads/main", "refs/heads/" + p["pr_branch"]).splitlines() == [PATH]
    assert main_file(remote) is None  # not merged yet


def test_at_most_three_open_per_group_strongest_first(conn, cfg, repo, gh):
    ids = [queue(conn, branch=b, strength=s) for b, s in
           [("pr/change", 0.2), ("pr/test", 0.9), ("defect/repro", 0.5), ("weekly/status", 0.7), ("design", 0.1)]]
    ghbot.open_queued(conn, cfg, repo, gh, T0)
    states = [prop(conn, i)["state"] for i in ids]
    assert states == ["queued", "open", "open", "open", "queued"]  # 0.9, 0.7, 0.5 opened; the rest wait
    gh.review(prop(conn, ids[1])["pr_number"], "a1")
    gh.review(prop(conn, ids[1])["pr_number"], "a2")
    ghbot.poll(conn, cfg, repo, gh, T0)
    ghbot.open_queued(conn, cfg, repo, gh, T0)
    assert [prop(conn, i)["state"] for i in ids] == ["open", "merged", "open", "open", "queued"]


def test_proposal_main_already_has_is_dropped(conn, cfg, repo, gh, remote):
    seed = main_file(remote, "nodes/light-verb.md")
    pid = queue(conn, branch="", content=seed)
    ghbot.open_queued(conn, cfg, repo, gh, T0)
    assert prop(conn, pid)["state"] == "closed" and gh.prs == {}


# ----------------------------------------------------------------- majority

def test_more_than_half_approving_merges_and_rebuilds_dist(conn, cfg, repo, gh, remote):
    pid, n, _ = opened(conn, cfg, repo, gh)
    gh.review(n, "a1")
    assert [e["action"] for e in ghbot.poll(conn, cfg, repo, gh, T0)] == []
    assert prop(conn, pid)["state"] == "open"  # 1 of 3
    gh.review(n, "a2")
    events = ghbot.poll(conn, cfg, repo, gh, T0)
    assert [e["action"] for e in events] == ["merged", "dist-published"]
    p = prop(conn, pid)
    assert p["state"] == "merged" and p["edited"] == 0 and p["note"] == "찬성 2/3"
    assert main_file(remote) == KEEP and gh.prs[n]["merged"]
    assert dist_has(remote, "PR의 변경 내용에서는 '진행하다'를 그대로 둔다")


def test_only_listed_approvers_count_and_only_their_last_review(conn, cfg, repo, gh):
    pid, n, _ = opened(conn, cfg, repo, gh)
    gh.review(n, "outsider")
    gh.review(n, "someone-else")
    gh.review(n, "a1")
    gh.review(n, "a2")
    gh.review(n, "a2", "CHANGES_REQUESTED")  # a2 changed their mind
    ghbot.poll(conn, cfg, repo, gh, T0)
    assert prop(conn, pid)["state"] == "open"
    gh.review(n, "a2", "COMMENTED")  # a plain comment does not replace the vote
    gh.review(n, "a3")
    ghbot.poll(conn, cfg, repo, gh, T0)
    assert prop(conn, pid)["state"] == "merged"


def test_half_or_more_against_closes(conn, cfg, repo, gh, remote):
    pid, n, _ = opened(conn, cfg, repo, gh)
    gh.review(n, "a1", "CHANGES_REQUESTED")
    ghbot.poll(conn, cfg, repo, gh, T0)
    assert prop(conn, pid)["state"] == "open"  # 1 of 3 is under half
    gh.review(n, "a2", "CHANGES_REQUESTED")
    assert [e["action"] for e in ghbot.poll(conn, cfg, repo, gh, T0)] == ["rejected"]
    assert prop(conn, pid)["state"] == "rejected" and gh.prs[n]["state"] == "closed" and not gh.prs[n]["merged"]
    assert main_file(remote) is None


def test_seven_days_expire(conn, cfg, repo, gh):
    pid, n, _ = opened(conn, cfg, repo, gh)
    gh.review(n, "a1")
    ghbot.poll(conn, cfg, repo, gh, T0 + datetime.timedelta(days=6, hours=23))
    assert prop(conn, pid)["state"] == "open"
    events = ghbot.poll(conn, cfg, repo, gh, T0 + datetime.timedelta(days=7))
    assert [e["action"] for e in events] == ["expired"] and prop(conn, pid)["state"] == "expired"
    assert gh.prs[n]["state"] == "closed"


# ----------------------------------------------------------------- wording changes

EDITED = KEEP.replace("그대로 둔다", "고치지 않는다")


def test_edit_drops_earlier_approvals_counts_the_editor_and_asks_again(conn, cfg, repo, gh, remote):
    pid, n, _ = opened(conn, cfg, repo, gh)
    gh.review(n, "a1")
    gh.edit(n, PATH, EDITED, "a2")  # a2 rewrites the wording after a1 approved the old one
    events = ghbot.poll(conn, cfg, repo, gh, T0)
    assert [e["action"] for e in events] == ["asked-again"]
    p = prop(conn, pid)
    assert p["state"] == "open" and p["edited"] == 1  # a1's approval was for the old wording: only a2 counts
    assert gh.prs[n]["requested"][-1] == ["a1", "a3"]
    assert [e["action"] for e in ghbot.poll(conn, cfg, repo, gh, T0)] == []  # asked once per wording
    gh.review(n, "a1")  # a1 approves the new wording
    events = ghbot.poll(conn, cfg, repo, gh, T0)
    assert events[0]["action"] == "merged" and events[0]["edited"] is True
    assert main_file(remote) == EDITED and prop(conn, pid)["edited"] == 1


def test_approval_survives_a_commit_that_leaves_the_wording_alone(conn, cfg, repo, gh):
    pid, n, _ = opened(conn, cfg, repo, gh)
    gh.review(n, "a1")
    gh.edit(n, PATH, EDITED, "a3")
    gh.edit(n, PATH, KEEP, "a3")  # put back: the file reads as when a1 approved it
    ghbot.poll(conn, cfg, repo, gh, T0)
    gh.review(n, "a2")
    ghbot.poll(conn, cfg, repo, gh, T0)
    assert prop(conn, pid)["state"] == "merged"  # a1 (same wording) + a2


def test_broken_wording_is_not_merged(conn, cfg, repo, gh, remote):
    pid, n, _ = opened(conn, cfg, repo, gh)
    gh.edit(n, PATH, KEEP.replace("- 처방: 그대로", "- 처방: 가끔"), "a1")
    gh.review(n, "a2")
    events = ghbot.poll(conn, cfg, repo, gh, T0)
    assert events[0]["action"] == "invalid" and "처방 must be one of" in events[0]["note"]
    assert prop(conn, pid)["state"] == "open" and main_file(remote) is None
    n_comments = len(gh.prs[n]["comments"])
    ghbot.poll(conn, cfg, repo, gh, T0)
    assert len(gh.prs[n]["comments"]) == n_comments  # the same complaint is not repeated


@pytest.mark.parametrize("path,text", [
    ("approvers.json", json.dumps({"default": ["a1"]})),
    ("nodes/pr/_node.md", "# PR 설명\n\n- 질문: 이 단락은 무슨 일을 하나?\n- 판별: 제목\n- 가지: change | 변경 내용 | 변경\n"),
    ("nodes/pr/recap.md", C.format_rx("반복 요약", "그대로", "둔다", "결론적으로 캐시를 도입했습니다", "", "")),
])
def test_other_files_in_the_pull_request_are_left_for_people(conn, cfg, repo, gh, remote, path, text):
    pid, n, _ = opened(conn, cfg, repo, gh)
    gh.edit(n, path, text, "a1")
    gh.review(n, "a1")
    gh.review(n, "a2")
    gh.review(n, "a3")
    events = ghbot.poll(conn, cfg, repo, gh, T0)
    assert events[0]["action"] == "left-for-people"
    assert prop(conn, pid)["state"] == "open" and not gh.prs[n]["merged"] and main_file(remote) is None
    gh.prs[n].update(state="closed", merged=True)  # a person merges it
    ghbot.poll(conn, cfg, repo, gh, T0)
    assert prop(conn, pid)["state"] == "merged" and prop(conn, pid)["manual"] == 1


def test_comment_votes_count_only_when_enabled_and_after_the_last_commit(conn, cfg, repo, gh):
    pid, n, _ = opened(conn, cfg, repo, gh)
    gh.say(n, "a1", "/찬성")
    gh.say(n, "a2", "/찬성 좋습니다")
    ghbot.poll(conn, cfg, repo, gh, T0)
    assert prop(conn, pid)["state"] == "open"  # comment approval is off
    cfg["github"]["comment_approval"] = True
    gh.prs[n]["comments"] = []
    gh.say(n, "a1", "/찬성", at="2000-01-01T00:00:00Z")  # older than the commit: not a vote on this wording
    gh.say(n, "outsider", "/찬성")
    gh.say(n, "a2", "/찬성")
    ghbot.poll(conn, cfg, repo, gh, T0)
    assert prop(conn, pid)["state"] == "open"
    gh.say(n, "a3", "/반대")
    gh.say(n, "a3", "/찬성")  # the last word counts
    ghbot.poll(conn, cfg, repo, gh, T0)
    assert prop(conn, pid)["state"] == "merged"


def test_group_of_the_document_type_decides(conn, cfg, repo, gh, remote):
    r = gh.edit  # commit an approvers.json with a pr group straight to main
    from kdbsrv import gitrepo
    g = gitrepo.GuidelinesRepo(str(remote), name="admin")
    main = git(remote, "rev-parse", "refs/heads/main")
    c = g._commit(main, {"approvers.json": json.dumps({"default": APPROVERS, "pr": ["b1", "b2", "b3", "b4"]})}, "승인 그룹")
    git(remote, "update-ref", "refs/heads/main", c)
    pid, n, _ = opened(conn, cfg, repo, gh, grp="pr")
    assert gh.prs[n]["requested"] == [["b1", "b2", "b3", "b4"]]
    for login in ("a1", "a2", "a3", "b1", "b2"):
        gh.review(n, login)
    ghbot.poll(conn, cfg, repo, gh, T0)
    assert prop(conn, pid)["state"] == "open"  # 2 of 4 is not more than half; a1-a3 are not in this group
    gh.review(n, "b3")
    ghbot.poll(conn, cfg, repo, gh, T0)
    assert prop(conn, pid)["state"] == "merged" and prop(conn, pid)["note"] == "찬성 3/4"


def test_deleting_a_prescription(conn, cfg, repo, gh, remote):
    pid, n, _ = opened(conn, cfg, repo, gh)
    gh.review(n, "a1"); gh.review(n, "a2")
    ghbot.poll(conn, cfg, repo, gh, T0)
    assert main_file(remote) == KEEP
    rid, rn, _ = opened(conn, cfg, repo, gh, content=None, kind="retract", action="삭제")
    gh.review(rn, "a1"); gh.review(rn, "a3")
    ghbot.poll(conn, cfg, repo, gh, T0)
    assert prop(conn, rid)["state"] == "merged" and main_file(remote) is None
    assert not dist_has(remote, "PR의 변경 내용에서는 '진행하다'를 그대로 둔다")


# ----------------------------------------------------------------- automation

def reviewed(conn, kind, n, clean=True, when=T0):
    for _ in range(n):
        conn.execute("INSERT INTO proposals(branch, symptom, kind, action, path, title, source, state, pr_number, edited, created_at, resolved_at) "
                     "VALUES ('pr','recap',?,'그대로','p','t','votes',?,?,?,?,?)",
                     (kind, "merged" if clean else "rejected", 1, 0, db.stamp(when), db.stamp(when)))


def test_level_one_after_twenty_reviews_ninety_percent_clean(conn, cfg):
    reviewed(conn, "exception", 17)
    reviewed(conn, "exception", 2, clean=False)
    assert autonomy.refresh(conn, cfg, T0)["exception"] == 0  # 19 reviews
    reviewed(conn, "exception", 1)
    assert autonomy.refresh(conn, cfg, T0) == {"exception": 1, "new": 0, "wording": 0}  # 18 of 20
    conn.execute("UPDATE proposals SET edited=1 WHERE id IN (SELECT id FROM proposals WHERE kind='exception' AND state='merged' LIMIT 3)")
    conn.execute("DELETE FROM autonomy")
    assert autonomy.refresh(conn, cfg, T0)["exception"] == 0  # edited approvals are not clean


def test_strong_proposal_is_merged_at_once_and_weak_one_waits(conn, cfg, repo, gh, remote):
    reviewed(conn, "exception", 20)
    autonomy.refresh(conn, cfg, T0)
    strong = queue(conn, n=12, theta=0.12)
    weak = queue(conn, branch="pr/test", n=9, theta=0.25)
    events = ghbot.open_queued(conn, cfg, repo, gh, T0)
    assert [e["action"] for e in events] == ["auto-merged", "opened"]
    p = prop(conn, strong)
    assert p["state"] == "auto-merged" and main_file(remote) == KEEP
    pr = gh.prs[p["pr_number"]]
    assert pr["labels"] == ["가지 예외", "auto"] and pr["requested"] == []  # no review request
    assert dist_has(remote, "PR의 변경 내용에서는 '진행하다'를 그대로 둔다")
    assert prop(conn, weak)["state"] == "open"


def test_seed_proposals_are_never_merged_automatically(conn, cfg, repo, gh):
    reviewed(conn, "exception", 20)
    autonomy.refresh(conn, cfg, T0)
    pid = queue(conn, n=12, theta=0.1, source="seed")
    ghbot.open_queued(conn, cfg, repo, gh, T0)
    assert prop(conn, pid)["state"] == "open"


def test_revert_request_undoes_the_merge_and_demotes_the_kind(conn, cfg, repo, gh, remote):
    reviewed(conn, "exception", 20)
    autonomy.refresh(conn, cfg, T0)
    pid = queue(conn, n=12, theta=0.12)
    ghbot.open_queued(conn, cfg, repo, gh, T0)
    n = prop(conn, pid)["pr_number"]
    gh.say(n, "a1", "/되돌리기 예문이 이상합니다")
    assert [e["action"] for e in ghbot.poll(conn, cfg, repo, gh, T0) if e["action"] == "reverted"] == []  # 1 of 3
    gh.say(n, "a2", "/되돌리기")
    later = T0 + datetime.timedelta(days=1)
    events = ghbot.poll(conn, cfg, repo, gh, later)
    assert "reverted" in [e["action"] for e in events]
    assert prop(conn, pid)["state"] == "reverted" and main_file(remote) is None
    assert not dist_has(remote, "PR의 변경 내용에서는 '진행하다'를 그대로 둔다")
    rev = conn.execute("SELECT * FROM proposals WHERE kind='revert'").fetchone()
    assert rev["state"] == "merged" and rev["reverts"] == pid and gh.prs[rev["pr_number"]]["labels"] == ["되돌리기"]
    assert autonomy.level(conn, "exception", later) == 0
    # stays at level 0 for thirty days, whatever the old record says
    assert autonomy.refresh(conn, cfg, later + datetime.timedelta(days=29))["exception"] == 0
    again = queue(conn, branch="pr/test", n=14, theta=0.1)
    ghbot.open_queued(conn, cfg, repo, gh, later + datetime.timedelta(days=2))
    assert prop(conn, again)["state"] == "open"
    # after the hold it must earn level 1 again with new reviews
    after = later + datetime.timedelta(days=31)
    assert autonomy.refresh(conn, cfg, after)["exception"] == 0
    reviewed(conn, "exception", 20, when=after)
    assert autonomy.refresh(conn, cfg, after)["exception"] == 1


def test_notice_creates_the_pinned_issue_once(conn, cfg, gh):
    n1 = ghbot.notice(conn, cfg, gh, "2026-12-07", ["오늘 문제가 열렸습니다."])
    n2 = ghbot.notice(conn, cfg, gh, "2026-12-08", ["오늘 문제가 열렸습니다."])
    assert n1 == n2 and len(gh.issues) == 1 and len(gh.issues[n1]["comments"]) == 2
