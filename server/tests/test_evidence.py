"""Votes -> verdicts -> cell scores: rounds, theta with the parent prior, adoption zones,
robustness to the busiest voter, and the split report."""
import json

import pytest

from conftest import T0, add_people, cast, decide, make_problem
from kdbsrv import evidence


def verdict(conn, pid):
    row = conn.execute("SELECT * FROM verdicts WHERE problem_id=?", (pid,)).fetchone()
    return (row["verdict"], row["fix_votes"], row["keep_votes"]) if row else None


def status(conn, pid):
    return conn.execute("SELECT status, votes_needed FROM problems WHERE id=?", (pid,)).fetchone()


# ----------------------------------------------------------------- verdicts per problem

def test_three_agreeing_votes_close_the_problem(conn, cfg, g):
    people = add_people(conn, 5)
    pid = make_problem(conn)
    cast(conn, cfg, g, pid, [(people[0], "a"), (people[1], "b")])
    assert verdict(conn, pid) is None
    cast(conn, cfg, g, pid, [(people[2], "a")])
    assert verdict(conn, pid) == ("fix", 3, 0)  # A and B are both 'fixed'
    assert status(conn, pid)["status"] == "closed"


def test_two_to_one_takes_two_more_votes(conn, cfg, g):
    people = add_people(conn, 5)
    pid = make_problem(conn)
    cast(conn, cfg, g, pid, [(people[0], "a"), (people[1], "orig"), (people[2], "a")])
    assert verdict(conn, pid) is None and status(conn, pid)["votes_needed"] == 5
    cast(conn, cfg, g, pid, [(people[3], "orig")])
    assert verdict(conn, pid) is None
    cast(conn, cfg, g, pid, [(people[4], "orig")])
    assert verdict(conn, pid) == ("keep", 2, 3)


def test_skip_does_not_count(conn, cfg, g):
    people = add_people(conn, 5)
    pid = make_problem(conn)
    cast(conn, cfg, g, pid, [(people[0], "skip"), (people[1], "a"), (people[2], "a")])
    assert verdict(conn, pid) is None
    cast(conn, cfg, g, pid, [(people[3], "a")])
    assert verdict(conn, pid) == ("fix", 3, 0)


def test_hand_edit_counts_by_whether_the_symptom_is_gone(conn, cfg, g, client_lib):
    kdb, _ = client_lib
    p = dict(conn.execute("SELECT * FROM problems WHERE id=?", (make_problem(conn),)).fetchone())
    assert evidence.vote_side(kdb, g, p, "custom", "테스트를 마쳤습니다.") == "fix"
    assert evidence.vote_side(kdb, g, p, "custom", "테스트를 빠르게 진행했습니다.") == "keep"
    assert evidence.vote_side(kdb, g, p, "custom", "테스트를  진행했습니다.") == "keep"  # only whitespace differs
    assert evidence.vote_side(kdb, g, p, "skip", "") is None


def test_one_person_votes_once_per_problem(conn, cfg, g):
    people = add_people(conn, 3)
    pid = make_problem(conn)
    cast(conn, cfg, g, pid, [(people[0], "a")])
    aid = conn.execute("SELECT id FROM assignments WHERE person_id=? AND problem_id=?", (people[0], pid)).fetchone()[0]
    assert evidence.record_vote(conn, cfg, g, people[0], aid, "orig")["ok"] is False
    assert evidence.record_vote(conn, cfg, g, people[1], aid, "orig")["ok"] is False  # someone else's assignment


def test_measure_problem_closes_after_three_answers(conn, cfg, g):
    people = add_people(conn, 4)
    pid = make_problem(conn, kind="measure")
    cast(conn, cfg, g, pid, [(people[0], "a"), (people[1], "orig"), (people[2], "a")])
    assert verdict(conn, pid) == ("fix", 2, 1)  # no second round for measure problems
    assert evidence.measure_winrate(conn, now=T0) == (1, 1)


# ----------------------------------------------------------------- theta

def test_theta_formula_and_root_prior():
    s = evidence.cell_scores([("", "fix")] * 6 + [("", "keep")] * 2, ["", "pr"], 4)
    assert s[""]["prior"] == 0.5
    assert s[""]["theta"] == pytest.approx((6 + 4 * 0.5) / (8 + 4))
    assert "pr" not in s  # no problems there


def test_branch_prior_is_the_parent_without_the_branch():
    problems = [("pr/change", "keep")] * 8 + [("pr/test", "fix")] * 6 + [("design", "fix")] * 4
    s = evidence.cell_scores(problems, ["", "pr", "pr/change", "pr/test", "design"], 4)
    root_wo_pr = (4 + 4 * 0.5) / (4 + 4)                      # only the design problems
    assert s["pr"]["prior"] == pytest.approx(root_wo_pr)
    pr_wo_change = (6 + 4 * root_wo_pr) / (6 + 4)             # pr without pr/change
    assert s["pr/change"]["prior"] == pytest.approx(pr_wo_change)
    assert s["pr/change"]["theta"] == pytest.approx((0 + 4 * pr_wo_change) / (8 + 4))
    assert s["pr"]["n"] == 14 and s[""]["n"] == 18  # a node counts everything at or below it


def test_few_problems_follow_the_parent():
    s = evidence.cell_scores([("pr/change", "keep")] * 2 + [("pr", "fix")] * 20, ["", "pr", "pr/change"], 4)
    assert s["pr/change"]["theta"] > 0.5  # two 'keep' problems do not outweigh the parent's twenty 'fix'


# ----------------------------------------------------------------- adoption

def cell(conn, branch, symptom):
    return conn.execute("SELECT * FROM cells WHERE branch=? AND symptom=?", (branch, symptom)).fetchone()


def test_adoption_needs_eight_problems_four_people_and_the_zone(conn, cfg, g):
    people = add_people(conn, 5)
    decide(conn, cfg, g, people, "pr/change", "light-verb", "keep", n=7)
    evidence.recompute_cells(conn, cfg, g, T0)
    assert cell(conn, "pr/change", "light-verb")["state"] == ""  # seven problems
    decide(conn, cfg, g, people, "pr/change", "light-verb", "keep", n=1)
    evidence.recompute_cells(conn, cfg, g, T0)
    c = cell(conn, "pr/change", "light-verb")
    assert (c["n"], c["n_fix"], c["people"]) == (8, 0, 5)
    assert c["theta"] <= 0.30 and c["state"] == "keep"
    assert cell(conn, "pr", "light-verb")["n"] == 8 and cell(conn, "", "light-verb")["n"] == 8


def test_three_people_are_not_enough(conn, cfg, g):
    people = add_people(conn, 3)
    decide(conn, cfg, g, people, "pr", "light-verb", "fix", n=10)
    evidence.recompute_cells(conn, cfg, g, T0)
    c = cell(conn, "pr", "light-verb")
    assert c["theta"] >= 0.70 and c["people"] == 3 and c["state"] == ""


def test_conclusion_must_hold_without_the_busiest_voter(conn, cfg, g):
    people = add_people(conn, 6)
    heavy = people[0]
    # every problem is 2:1 after round one and closes 3:2 for 'fix' only because of the heavy voter
    for i in range(8):
        pid = make_problem(conn, "pr", "recap", target="결론적으로 %d번 캐시를 도입했습니다." % i, a="%d번 캐시를 도입했습니다." % i,
                           b="그래서 %d번 캐시를 도입했습니다." % i)
        others = [p for p in people[1:]]
        cast(conn, cfg, g, pid, [(heavy, "a"), (others[i % 5], "a"), (others[(i + 1) % 5], "orig"),
                                 (others[(i + 2) % 5], "orig"), (others[(i + 3) % 5], "a")])
    evidence.recompute_cells(conn, cfg, g, T0)
    c = cell(conn, "pr", "recap")
    assert c["n"] == 8 and c["n_fix"] == 8 and c["theta"] >= 0.70
    assert c["loo_theta"] < 0.55 and c["state"] == ""  # without the heavy voter every problem is tied or lost


def test_split_cells_are_told_apart(conn, cfg, g):
    people = add_people(conn, 6)
    decide(conn, cfg, g, people, "design", "filler-noun", "fix", n=10)
    decide(conn, cfg, g, people, "design", "filler-noun", "keep", n=10)
    evidence.recompute_cells(conn, cfg, g, T0)
    c = cell(conn, "design", "filler-noun")
    assert 0.40 <= c["theta"] <= 0.60 and c["split"] == "hidden" and c["state"] == ""
    report = evidence.split_report(conn, cfg)
    mine = [r for r in report if r["cell"]["branch"] == "design"][0]
    assert len(mine["fixed"]) == 10 and len(mine["kept"]) == 10

    for i in range(20):  # a cell where every problem ends 3:2 is a matter of taste
        pid = make_problem(conn, "weekly", "empty-modifier", target="다양한 %d번 기능을 더했습니다." % i,
                           a="%d번 기능을 더했습니다." % i, b="여러 %d번 기능을 더했습니다." % i)
        fix_wins = i % 2 == 0
        seq = ["a", "orig", "a", "orig", "a"] if fix_wins else ["orig", "a", "orig", "a", "orig"]
        cast(conn, cfg, g, pid, [(people[(i + k) % 6], seq[k]) for k in range(5)])
    evidence.recompute_cells(conn, cfg, g, T0)
    assert cell(conn, "weekly", "empty-modifier")["split"] == "taste"
