"""Assignment rules and the inbox: consent, duplicates, filters, deletion by the sender."""
import datetime
import json

from conftest import T0, add_people, cast, make_problem
from kdbsrv import assign, db, ingest

DAY = "2026-12-07"


def person(conn, pid):
    return conn.execute("SELECT * FROM people WHERE id=?", (pid,)).fetchone()


def assigned(conn, pid, day=DAY):
    return [r["problem_id"] for r in conn.execute(
        "SELECT problem_id FROM assignments WHERE person_id=? AND day=? AND status='assigned' ORDER BY position", (pid, day))]


# ----------------------------------------------------------------- assignment

def test_each_person_gets_n_and_never_their_own_text(conn, cfg):
    people = add_people(conn, 5)
    own = [make_problem(conn, owner=people[0]) for _ in range(4)]
    others = [make_problem(conn, owner=people[1]) for _ in range(12)]
    stats = assign.assign_day(conn, cfg, DAY, T0)
    assert stats["people"] == 5
    for p in people:
        mine = assigned(conn, p)
        assert len(mine) <= 5 and len(set(mine)) == len(mine)
    assert not set(assigned(conn, people[0])) & set(own)
    assert not set(assigned(conn, people[1])) & set(others)


def test_a_problem_goes_to_no_more_people_than_it_needs_votes(conn, cfg):
    add_people(conn, 8)
    pids = [make_problem(conn) for _ in range(2)]
    assign.assign_day(conn, cfg, DAY, T0)
    for pid in pids:
        n = conn.execute("SELECT COUNT(*) FROM assignments WHERE problem_id=? AND status='assigned'", (pid,)).fetchone()[0]
        assert n == 3
    assert conn.execute("SELECT COUNT(*) FROM assignments").fetchone()[0] == 6


def test_problems_closest_to_a_verdict_go_first(conn, cfg, g):
    people = add_people(conn, 6)
    fresh = [make_problem(conn) for _ in range(6)]
    started = make_problem(conn)
    cast(conn, cfg, g, started, [(people[4], "a"), (people[5], "a")], now=T0 - datetime.timedelta(days=1))  # answered yesterday
    cfg["daily"]["problems_per_person"] = 1
    assign.assign_day(conn, cfg, DAY, T0)
    holders = [r["person_id"] for r in conn.execute("SELECT person_id FROM assignments WHERE problem_id=? AND status='assigned'", (started,))]
    assert len(holders) == 1 and holders[0] not in (people[4], people[5])  # one vote missing: one person, not a previous voter
    assert all(len(assigned(conn, p)) == 1 for p in people)


def test_voter_groups_differ_from_problem_to_problem(conn, cfg):
    people = add_people(conn, 5)
    cfg["daily"]["problems_per_person"] = 10
    pids = [make_problem(conn) for _ in range(10)]
    assign.assign_day(conn, cfg, DAY, T0)
    groups = set()
    for pid in pids:
        voters = frozenset(r["person_id"] for r in conn.execute("SELECT person_id FROM assignments WHERE problem_id=?", (pid,)))
        assert len(voters) == 3
        groups.add(voters)
    assert len(groups) >= 4  # not the same three people on every problem
    assert set().union(*groups) == set(people)  # everyone takes part in the cell


def test_running_twice_only_tops_up(conn, cfg):
    people = add_people(conn, 2)
    for _ in range(3):
        make_problem(conn)
    assign.assign_day(conn, cfg, DAY, T0)
    first = {p: assigned(conn, p) for p in people}
    assert all(len(v) == 3 for v in first.values())
    for _ in range(4):
        make_problem(conn)
    assign.assign_day(conn, cfg, DAY, T0)
    for p in people:
        now = assigned(conn, p)
        assert now[:3] == first[p] and len(now) == 5


def test_unanswered_assignments_expire_and_return_to_the_pool(conn, cfg):
    people = add_people(conn, 3)
    pid = make_problem(conn)
    assign.assign_day(conn, cfg, "2026-12-06", T0)
    assert all(assigned(conn, p, "2026-12-06") == [pid] for p in people)
    newcomers = add_people(conn, 3, start=10)
    conn.execute("UPDATE people SET active=0 WHERE id IN (%s)" % ",".join(map(str, people)))
    assign.assign_day(conn, cfg, DAY, T0)
    assert conn.execute("SELECT COUNT(*) FROM assignments WHERE day='2026-12-06' AND status='expired'").fetchone()[0] == 3
    assert all(assigned(conn, p) == [pid] for p in newcomers)


def test_option_order_differs_between_people(conn, cfg):
    people = add_people(conn, 12)
    cfg["votes"]["first_round"] = 12
    pid = make_problem(conn)
    conn.execute("UPDATE problems SET votes_needed=12 WHERE id=?", (pid,))
    assign.assign_day(conn, cfg, DAY, T0)
    orders = {r["order_json"] for r in conn.execute("SELECT order_json FROM assignments WHERE problem_id=?", (pid,))}
    assert len(orders) > 1 and all(sorted(json.loads(o)) == ["a", "b", "orig"] for o in orders)


# ----------------------------------------------------------------- inbox

SEG = {"doctype": "pr", "route": "pr", "heading": "변경 사항", "prev": "", "text": "이 변경은 재시도를 추가하기 위한 것입니다."}


def test_segments_need_consent(conn, cfg):
    no = add_people(conn, 1, consent=False)[0]
    body, status = ingest.accept_segments(conn, cfg, person(conn, no), {"segments": [SEG]}, now=T0)
    assert status == 403 and conn.execute("SELECT COUNT(*) FROM segments").fetchone()[0] == 0


def test_duplicates_are_stored_once(conn, cfg):
    a, b = add_people(conn, 2)
    assert ingest.accept_segments(conn, cfg, person(conn, a), {"segments": [SEG, SEG]}, now=T0)[0] == {"accepted": 1, "duplicate": 1, "rejected": 0}
    spaced = dict(SEG, text=SEG["text"].replace(" ", "  "))
    assert ingest.accept_segments(conn, cfg, person(conn, b), {"segments": [spaced]}, now=T0)[0]["duplicate"] == 1


def test_inbox_step_filters_and_labels(conn, cfg, g):
    a = add_people(conn, 1)[0]
    segs = [SEG,
            dict(SEG, text="배포에 쓰는 토큰은 ghp_abcdefghijklmnopqrstuvwxyz0123456789 로 바꿔 두었고 운영 서버에도 넣었습니다."),
            dict(SEG, text="The cache TTL moved from 10s to 60s in production 설정."),
            dict(SEG, heading="기타", text="문의는 dev.kim@example.com 으로 주시면 확인이 가능합니다.")]
    ingest.accept_segments(conn, cfg, person(conn, a), {"segments": segs}, now=T0)
    assert ingest.clean_inbox(conn, cfg, g, T0) == {"ready": 2, "rejected": 2}
    rows = {r["id"]: r for r in conn.execute("SELECT * FROM segments ORDER BY id")}
    first, secret, english, mail = [rows[i] for i in sorted(rows)]
    assert (first["status"], first["branch"], json.loads(first["hits"])) == ("ready", "pr/change", ["purpose-frame"])
    assert secret["status"] == "rejected" and secret["reason"] == "secret" and secret["text"] == ""  # the text is not kept
    assert english["status"] == "rejected"
    assert mail["branch"] == "pr" and "<EMAIL>" in mail["text"] and "example.com" not in mail["text"]
    assert ingest.clean_inbox(conn, cfg, g, T0) == {"ready": 0, "rejected": 0}


def test_sender_can_delete_and_open_problems_are_withdrawn(conn, cfg, g):
    a, b, c = add_people(conn, 3)
    ingest.accept_segments(conn, cfg, person(conn, a), {"segments": [SEG]}, now=T0)
    ingest.clean_inbox(conn, cfg, g, T0)
    sid = conn.execute("SELECT id FROM segments").fetchone()[0]
    pid = make_problem(conn, owner=a)
    conn.execute("UPDATE problems SET segment_id=? WHERE id=?", (sid, pid))
    assign.assign_day(conn, cfg, DAY, T0)
    assert not ingest.delete_segment(conn, b, sid)  # not the sender
    assert ingest.delete_segment(conn, a, sid)
    seg = conn.execute("SELECT * FROM segments WHERE id=?", (sid,)).fetchone()
    assert seg["status"] == "deleted" and seg["text"] == ""
    prob = conn.execute("SELECT * FROM problems WHERE id=?", (pid,)).fetchone()
    assert prob["status"] == "void" and SEG["text"] not in prob["original"] + prob["options"]
    assert conn.execute("SELECT COUNT(*) FROM assignments WHERE status='assigned'").fetchone()[0] == 0


def test_feedback_case_becomes_a_problem_at_once(conn, cfg):
    a = add_people(conn, 1)[0]
    case = {"doctype": "PR 설명", "heading": "변경 사항", "original": "검증을 수행하도록 변경했습니다.",
            "corrected": "검증을 하도록 변경했습니다.", "final": "검증하도록 바꿨습니다.", "choice": "직접 수정", "reason": "더 짧게"}
    body, status = ingest.accept_feedback(conn, cfg, person(conn, a), case, now=T0)
    assert status == 200 and body["saved"]
    p = conn.execute("SELECT * FROM problems WHERE id=?", (body["problem_id"],)).fetchone()
    assert (p["kind"], p["branch"], p["owner_id"]) == ("feedback", "pr/change", a)
    assert [(o["key"], o["side"]) for o in json.loads(p["options"])] == [("orig", "keep"), ("a", "other"), ("b", "fix")]
    assert ingest.accept_feedback(conn, cfg, person(conn, a), case, now=T0)[0]["saved"] is False  # the same case again
    assert ingest.accept_feedback(conn, cfg, person(conn, a), {"original": "x"}, now=T0)[1] == 400
