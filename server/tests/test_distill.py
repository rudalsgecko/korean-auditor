"""Cells -> proposals: adoption, specialization only against the inherited prescription,
confirmation, retraction, and the rules that keep the tree from flapping."""
import copy
import datetime

from conftest import APPROVERS, T0, add_people, decide
from kdbsrv import compile as C
from kdbsrv import db, distill, evidence

DAY = "2026-12-07"
APP = {"default": APPROVERS}


def cands(conn, cfg, g):
    evidence.recompute_cells(conn, cfg, g, T0)
    return [(c["branch"], c["symptom"], c["kind"], c["action"]) for c in distill.candidates(conn, cfg, g)]


def no_llm(*a, **k):
    return None, {"ok": False, "cost_usd": 0.0, "model": ""}


# ----------------------------------------------------------------- which proposals

def test_exception_lands_on_the_branch_that_supplied_the_evidence(conn, cfg, g):
    people = add_people(conn, 5)
    decide(conn, cfg, g, people, "pr/change", "light-verb", "keep", n=8)
    # pr and the root also hold these eight problems, but all of them come from one branch below
    assert cands(conn, cfg, g) == [("pr/change", "light-verb", "exception", "그대로")]


def test_no_branch_file_when_the_branch_agrees_with_what_it_inherits(conn, cfg, g):
    people = add_people(conn, 5)
    decide(conn, cfg, g, people, "pr/change", "light-verb", "fix", n=9)  # the root seed already says 고침
    assert cands(conn, cfg, g) == []


def test_document_type_concludes_when_several_paragraph_roles_agree(conn, cfg, g):
    people = add_people(conn, 5)
    decide(conn, cfg, g, people, "pr/change", "light-verb", "keep", n=5)
    decide(conn, cfg, g, people, "pr/test", "light-verb", "keep", n=5)
    assert cands(conn, cfg, g) == [("pr", "light-verb", "exception", "그대로")]


def test_root_flip_replaces_the_repeats_below_it(conn, cfg, g):
    people = add_people(conn, 5)
    decide(conn, cfg, g, people, "pr", "light-verb", "keep", n=8)
    decide(conn, cfg, g, people, "design", "light-verb", "keep", n=8)
    assert cands(conn, cfg, g) == [("", "light-verb", "new", "그대로")]


def test_root_seed_is_confirmed_with_real_evidence(conn, cfg, g):
    people = add_people(conn, 5)
    decide(conn, cfg, g, people, "pr", "light-verb", "fix", n=8)
    decide(conn, cfg, g, people, "design", "light-verb", "fix", n=8)
    assert cands(conn, cfg, g) == [("", "light-verb", "wording", "고침")]
    built = distill.build(conn, cfg, g, distill.candidates(conn, cfg, g)[0], DAY, no_llm, T0)
    rx = C.parse_rx(built["content"])
    assert rx["method"] == g["nodes"][""]["rx"]["light-verb"]["method"]  # the wording stays; evidence and example change
    assert rx["evidence"].startswith("문제 16개, 5명, 고침 100%") and rx["as_is"] == "테스트를 진행했습니다."


def test_candidate_symptom_gets_its_first_prescription_at_the_root(conn, cfg, g):
    people = add_people(conn, 5)
    kw = dict(target="실패하면 다시 시도하고, 그래도 실패하면 멈춥니다.", a="실패하면 다시 시도하고 그래도 실패하면 멈춥니다.",
              b="실패하면 다시 시도합니다. 그래도 실패하면 멈춥니다.")
    decide(conn, cfg, g, people, "pr", "comma", "fix", n=8, **kw)
    decide(conn, cfg, g, people, "answer", "comma", "fix", n=8, **kw)
    assert "comma" not in g["nodes"][""]["rx"]
    assert cands(conn, cfg, g) == [("", "comma", "new", "고침")]


def test_branch_without_anything_to_oppose_proposes_nothing(conn, cfg, g):
    people = add_people(conn, 5)
    kw = dict(target="실패하면 다시 시도하고, 그래도 실패하면 멈춥니다.", a="실패하면 다시 시도하고 그래도 실패하면 멈춥니다.",
              b="실패하면 다시 시도합니다. 그래도 실패하면 멈춥니다.")
    decide(conn, cfg, g, people, "pr/change", "comma", "keep", n=8, **kw)
    assert cands(conn, cfg, g) == []  # no prescription is inherited, and the root has too narrow a base to conclude


def tree_with_exception(g):
    g = copy.deepcopy(g)
    g["nodes"]["pr/change"]["rx"]["light-verb"] = {"action": "그대로", "method": "m", "as_is": "", "to_be": "",
                                                    "evidence": "문제 8개, 5명, 그대로 100%"}
    return g


def merged(conn, branch, symptom, kind, n, when, state="merged"):
    conn.execute("INSERT INTO proposals(branch, symptom, kind, action, path, content, title, n, theta, people, source, state, "
                 "pr_number, created_at, resolved_at) VALUES (?,?,?,?,?,?,?,?,?,?,'votes',?,?,?,?)",
                 (branch, symptom, kind, "그대로", C.rx_path(branch, symptom), "x", "t", n, 0.2, 5, state, 1,
                  db.stamp(when), db.stamp(when)))


def test_retraction_when_theta_comes_back(conn, cfg, g):
    g2 = tree_with_exception(g)
    people = add_people(conn, 5)
    merged(conn, "pr/change", "light-verb", "exception", 8, T0 - datetime.timedelta(days=60))
    decide(conn, cfg, g2, people, "pr/change", "light-verb", "keep", n=8)
    assert cands(conn, cfg, g2) == []  # still clearly 'keep', and the evidence has not grown by half
    decide(conn, cfg, g2, people, "pr/change", "light-verb", "fix", n=10)
    evidence.recompute_cells(conn, cfg, g2, T0)
    c = conn.execute("SELECT * FROM cells WHERE branch='pr/change' AND symptom='light-verb'").fetchone()
    assert 0.45 < c["theta"] < 0.70 and c["state"] == ""
    assert cands(conn, cfg, g2) == [("pr/change", "light-verb", "retract", "삭제")]
    built = distill.build(conn, cfg, g2, distill.candidates(conn, cfg, g2)[0], DAY, no_llm, T0)
    assert built["content"] is None and built["path"] == "nodes/pr/change/light-verb.md"


def test_seed_prescriptions_are_not_retracted_by_weak_evidence(conn, cfg, g):
    people = add_people(conn, 5)
    decide(conn, cfg, g, people, "pr", "light-verb", "keep", n=4)
    decide(conn, cfg, g, people, "pr", "light-verb", "fix", n=4)
    decide(conn, cfg, g, people, "design", "light-verb", "keep", n=4)
    decide(conn, cfg, g, people, "design", "light-verb", "fix", n=4)
    assert cands(conn, cfg, g) == []  # theta is 0.5: a seed is flipped by strong evidence only, never just dropped


def test_branch_file_that_now_repeats_its_parent_is_removed(conn, cfg, g):
    g2 = tree_with_exception(g)
    people = add_people(conn, 5)
    g2["nodes"][""]["rx"]["light-verb"]["action"] = "그대로"  # the root has flipped since
    decide(conn, cfg, g2, people, "pr/change", "light-verb", "fix", n=9)
    assert cands(conn, cfg, g2) == [("pr/change", "light-verb", "exception", "고침")]
    g2["nodes"][""]["rx"]["light-verb"]["action"] = "고침"  # the root is 고침 again: the opposite file only repeats it once flipped
    assert cands(conn, cfg, g2) == [("pr/change", "light-verb", "retract", "삭제")]


# ----------------------------------------------------------------- flapping

def test_one_proposal_per_cell_in_thirty_days(conn, cfg, g):
    people = add_people(conn, 5)
    decide(conn, cfg, g, people, "pr/change", "light-verb", "keep", n=8)
    evidence.recompute_cells(conn, cfg, g, T0)
    first = distill.enqueue(conn, cfg, g, APP, DAY, T0, runner=no_llm)
    assert [q["kind"] for q in first["queued"]] == ["exception"]
    again = distill.enqueue(conn, cfg, g, APP, DAY, T0, runner=no_llm)
    assert again["queued"] == [] and "already queued" in again["skipped"][0]
    conn.execute("UPDATE proposals SET state='merged'")
    later = distill.enqueue(conn, cfg, g, APP, "2026-12-27", T0 + datetime.timedelta(days=20), runner=no_llm)
    assert later["queued"] == [] and "20 days ago" in later["skipped"][0]


def test_rejected_proposal_needs_half_as_many_problems_again(conn, cfg, g):
    people = add_people(conn, 5)
    decide(conn, cfg, g, people, "pr/change", "light-verb", "keep", n=8)
    evidence.recompute_cells(conn, cfg, g, T0)
    distill.enqueue(conn, cfg, g, APP, DAY, T0, runner=no_llm)
    conn.execute("UPDATE proposals SET state='rejected'")
    after = T0 + datetime.timedelta(days=40)
    res = distill.enqueue(conn, cfg, g, APP, "2027-01-16", after, runner=no_llm)
    assert res["queued"] == [] and "needs 12" in res["skipped"][0]
    decide(conn, cfg, g, people, "pr/change", "light-verb", "keep", n=4)
    evidence.recompute_cells(conn, cfg, g, after)
    res = distill.enqueue(conn, cfg, g, APP, "2027-01-16", after, runner=no_llm)
    assert len(res["queued"]) == 1


# ----------------------------------------------------------------- what a proposal says

def test_proposal_file_validates_and_title_carries_the_evidence(conn, cfg, g, client_lib, fake_llm):
    kdb, _ = client_lib
    people = add_people(conn, 5)
    decide(conn, cfg, g, people, "pr/change", "light-verb", "keep", n=8)
    evidence.recompute_cells(conn, cfg, g, T0)
    llm = fake_llm({"method": "PR의 변경 내용에서는 '진행하다'를 그대로 둔다."})
    distill.enqueue(conn, cfg, g, APP, DAY, T0, runner=llm)
    p = conn.execute("SELECT * FROM proposals").fetchone()
    assert p["title"] == "[pr/change] light-verb 그대로: 문제 8개, 5명, 그대로 100%"
    assert (p["path"], p["kind"], p["grp"], p["state"]) == ("nodes/pr/change/light-verb.md", "exception", "default", "queued")
    rx = C.parse_rx(p["content"])
    assert rx["action"] == "그대로" and rx["method"] == "PR의 변경 내용에서는 '진행하다'를 그대로 둔다" and rx["to_be"] == ""
    assert rx["as_is"] == "테스트를 진행했습니다." and "문제 8개, 5명, 그대로 100%" in rx["evidence"]
    assert C.check_rx(kdb, g["symptoms"], "pr/change", "light-verb", rx, "x") == []
    assert "| 테스트를 진행했습니다. |" in p["body"] and "물려받는 처방: [고침]" in p["body"]
    assert [c[0] for c in llm.calls] == ["method"]


def test_method_falls_back_without_a_model(conn, cfg, g):
    people = add_people(conn, 5)
    decide(conn, cfg, g, people, "pr/change", "light-verb", "keep", n=8)
    evidence.recompute_cells(conn, cfg, g, T0)
    distill.enqueue(conn, cfg, g, APP, DAY, T0, runner=no_llm)
    rx = C.parse_rx(conn.execute("SELECT content FROM proposals").fetchone()[0])
    assert rx["method"] == "PR 설명 > 변경 내용에서는 이 증상을 고치지 않는다"


def test_seed_branch_prescriptions_are_queued_once(conn, cfg, g):
    import build_seed
    ids = distill.enqueue_seeds(conn, g, APP, build_seed.BRANCH_SEEDS, T0)
    assert len(ids) == len(build_seed.BRANCH_SEEDS) == 5
    assert distill.enqueue_seeds(conn, g, APP, build_seed.BRANCH_SEEDS, T0) == []
    rows = conn.execute("SELECT * FROM proposals ORDER BY id").fetchall()
    assert {r["source"] for r in rows} == {"seed"} and rows[0]["path"] == "nodes/pr/change/purpose-frame.md"
    assert rows[0]["title"] == "[pr/change] purpose-frame 고침: 시드 (투표 전)"
