"""Problem generation: the mechanical check of a minimal contrast, target choice, budget."""
import json

from conftest import T0, add_people
from kdbsrv import db, generate, ingest

DAY = "2026-12-07"


def check(client_lib, g, symptom, target, option):
    kdb, ko_lint = client_lib
    return generate.check_option(kdb, ko_lint, g, symptom, target, option)


# ----------------------------------------------------------------- the mechanical check

def test_accepts_a_minimal_fix(client_lib, g):
    assert check(client_lib, g, "light-verb", "부하 시험을 진행했습니다.", "부하 시험을 했습니다.") == ""
    assert check(client_lib, g, "padded-predicate", "로그에서 확인이 가능합니다.", "로그에서 확인할 수 있습니다.") == ""
    assert check(client_lib, g, "announce", "로그를 주기적으로 확인하는 것이 중요합니다.", "로그를 주기적으로 확인해야 합니다.") == ""


def test_refuses_when_the_symptom_is_still_there(client_lib, g):
    assert "symptom still detected" in check(client_lib, g, "light-verb", "부하 시험을 진행했습니다.", "부하 시험을 수행했습니다.")


def test_refuses_changed_facts_and_meaning(client_lib, g):
    assert "facts changed" in check(client_lib, g, "light-verb", "부하 시험을 3회 진행했습니다.", "부하 시험을 5회 했습니다.")
    assert "facts changed" in check(client_lib, g, "light-verb", "`run_load`로 시험을 진행했습니다.", "`runLoad`로 시험했습니다.")
    assert "meaning markers" in check(client_lib, g, "light-verb", "검증을 진행하지 않았습니다.", "검증하지 못했습니다.")
    assert "meaning markers" in check(client_lib, g, "light-verb", "검증을 진행할 예정입니다.", "검증했습니다.")


def test_refuses_new_tics_and_banned_words(client_lib, g):
    assert "introduces symptom" in check(client_lib, g, "light-verb", "부하 시험을 진행했습니다.", "해당 부하 시험을 했습니다.")
    assert "introduces symptom through" in check(client_lib, g, "light-verb", "부하 시험을 진행했습니다.", "부하 시험을 통해 살폈습니다.")
    assert "introduces banned word 금번" in check(client_lib, g, "light-verb", "부하 시험을 진행했습니다.", "금번 부하 시험을 했습니다.")
    assert "introduces banned word 가운뎃점" in check(client_lib, g, "light-verb", "부하와 지연 시험을 진행했습니다.", "부하·지연 시험을 했습니다.")


def test_refuses_no_change_register_change_and_runaway_length(client_lib, g):
    assert check(client_lib, g, "light-verb", "부하 시험을 진행했습니다.", "부하 시험을  진행했습니다.") == "same as the original"
    assert check(client_lib, g, "light-verb", "부하 시험을 진행했습니다.", "부하 시험을 했다.") == "register changed"
    assert check(client_lib, g, "light-verb", "부하 시험을 진행했습니다.", "부하 시험을 했습니다. " + "덧붙인 말입니다. " * 6) == "length out of range"
    assert check(client_lib, g, "light-verb", "부하 시험을 진행했습니다.", "") == "empty"
    assert check(client_lib, g, "light-verb", "캐시 키 이름을 바꾸는 리팩터링을 진행했습니다.",
                 "캐시 키 이름을 바꿨습니다. 동작은 그대로 뒀습니다.") == "sentence added"


def test_long_sentence_fix_must_end_under_the_limit(client_lib, g):
    long = "배포 스크립트가 설정 파일을 읽을 때 환경 변수가 비어 있어도 기본값을 쓰지 않고 그대로 넘어가면서 이후 단계에서 연결 오류가 나고 이 때문에 전체 배포가 중단되는 문제가 있었습니다."
    ok = "배포 스크립트는 환경 변수가 비어 있어도 기본값을 쓰지 않고 넘어갔습니다. 그래서 이후 단계에서 연결 오류가 났고 전체 배포가 중단됐습니다."
    assert check(client_lib, g, "long-sentence", long, ok) == ""
    assert "symptom still detected" in check(client_lib, g, "long-sentence", long, long.replace("있었습니다", "있었고 지금도 남아 있습니다"))


def test_target_is_the_first_sentence_with_the_symptom(client_lib, g):
    kdb, _ = client_lib
    text = "캐시 만료 시간을 늘렸습니다. 부하 시험을 진행했습니다. 응답 시간이 줄었습니다."
    assert generate.target_sentence(kdb, g, text, "light-verb") == "부하 시험을 진행했습니다."
    assert generate.target_sentence(kdb, g, text, "recap") == ""
    assert generate.target_sentence(kdb, g, "- 부하 시험을 진행했음\n- 결과 정리함", "light-verb") == "부하 시험을 진행했음"
    twice = "부하 시험을 진행했습니다. 그리고 다시 부하 시험을 진행했습니다."
    # the first sentence occurs twice, so replacing it would be ambiguous: the next one is taken
    assert generate.target_sentence(kdb, g, twice, "light-verb") == "그리고 다시 부하 시험을 진행했습니다."
    assert generate.target_sentence(kdb, g, "부하 시험을 진행했습니다. 부하 시험을 진행했습니다.", "light-verb") == ""


def test_options_differ_only_in_the_target_sentence():
    original = "캐시를 늘렸습니다. 부하 시험을 진행했습니다. 응답이 빨라졌습니다."
    opts = generate.make_options(original, "부하 시험을 진행했습니다.", "부하 시험을 했습니다.", "부하를 걸어 시험했습니다.")
    assert [o["side"] for o in opts] == ["keep", "fix", "fix"]
    assert opts[1]["text"] == "캐시를 늘렸습니다. 부하 시험을 했습니다. 응답이 빨라졌습니다."
    for o in opts:
        assert o["text"].startswith("캐시를 늘렸습니다. ") and o["text"].endswith(" 응답이 빨라졌습니다.") and o["sentence"] in o["text"]


# ----------------------------------------------------------------- generate()

def send(conn, cfg, g, person, texts, doctype="pr", heading="변경 사항"):
    p = conn.execute("SELECT * FROM people WHERE id=?", (person,)).fetchone()
    body, status = ingest.accept_segments(conn, cfg, p, {"segments": [
        {"doctype": doctype, "route": "pr", "heading": heading, "prev": "", "text": t} for t in texts]}, now=T0)
    assert status == 200, body
    ingest.clean_inbox(conn, cfg, g, T0)


def test_generate_keeps_only_checked_rewrites(conn, cfg, g, fake_llm):
    person = add_people(conn, 1)[0]
    send(conn, cfg, g, person, ["%d번 부하 시험을 진행했습니다." % i for i in range(6)])

    def answer(purpose, prompt):
        n = prompt.split("[대상 문장] ")[1].split("번")[0]
        if n in ("0", "1"):  # keeps the tic
            return {"a": "%s번 부하 시험을 수행했습니다." % n, "b": "%s번 부하 시험을 했습니다." % n}
        if n in ("2", "3"):  # changes the number
            return {"a": "%s번 부하 시험을 했습니다." % n, "b": "9번 부하 시험을 했습니다."}
        return {"a": "%s번 부하 시험을 했습니다." % n, "b": "%s번 부하를 걸어 시험했습니다." % n}

    llm = fake_llm(answer)
    stats = generate.generate(conn, cfg, g, 3, DAY, T0, runner=llm)
    assert (stats["evidence"], stats["refused"], stats["measure"]) == (2, 4, 0)  # only 4번 and 5번 pass
    rows = conn.execute("SELECT * FROM problems ORDER BY id").fetchall()
    assert sorted(r["target"][0] for r in rows) == ["4", "5"]
    assert all(r["kind"] == "evidence" and r["symptom"] == "light-verb" and r["branch"] == "pr/change" for r in rows)
    assert all(r["owner_id"] == person and r["votes_needed"] == 3 for r in rows)
    assert conn.execute("SELECT COUNT(*) FROM segments WHERE status='used'").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM ledger WHERE note LIKE 'refused:%'").fetchone()[0] == 4


def test_generate_stops_at_the_daily_budget(conn, cfg, g, fake_llm):
    person = add_people(conn, 1)[0]
    send(conn, cfg, g, person, ["%d번 부하 시험을 진행했습니다." % i for i in range(6)])
    cfg["llm"]["daily_budget_usd"] = 0.02
    llm = fake_llm(lambda purpose, prompt: {"a": "부하 시험을 했습니다.", "b": "부하 시험했습니다."}, cost=0.01)
    stats = generate.generate(conn, cfg, g, 5, DAY, T0, runner=llm)
    assert len(llm.calls) == 2 and stats["stopped"] == "daily budget reached"


def test_measure_problem_pairs_the_original_with_a_full_correction(conn, cfg, g, fake_llm):
    person = add_people(conn, 1)[0]
    texts = ["%d번 부하 시험을 진행했습니다. 해당 결과는 문서에 정리했습니다." % i for i in range(8)]
    send(conn, cfg, g, person, texts)

    def answer(purpose, prompt):
        if purpose == "measure":
            original = prompt.split("[원문]\n")[1].split("\n\n교정본")[0]
            return {"corrected": original.replace("을 진행했습니다", "을 했습니다").replace("해당 결과는", "결과는")}
        target = prompt.split("[대상 문장] ")[1].split("\n")[0]
        if "해당" in target:
            return {"a": target.replace("해당 결과는", "결과는"), "b": target.replace("해당 결과는", "그 결과는")}
        return {"a": target.replace("을 진행했습니다", "을 했습니다"), "b": target.replace("부하 시험을 진행했습니다", "부하를 걸어 시험했습니다")}

    stats = generate.generate(conn, cfg, g, 7, DAY, T0, runner=fake_llm(answer))
    assert stats["measure"] == 1 and stats["evidence"] == 6 and stats["refused"] == 0
    cells = {r["symptom"] for r in conn.execute("SELECT symptom FROM problems WHERE kind='evidence'")}
    assert cells == {"light-verb", "filler-noun"}  # both cells of these excerpts get problems
    m = conn.execute("SELECT * FROM problems WHERE kind='measure'").fetchone()
    opts = json.loads(m["options"])
    assert [o["side"] for o in opts] == ["keep", "fix"] and m["symptom"] is None and "진행" not in opts[1]["text"]


def test_cells_with_a_conclusion_or_taste_are_asked_less(conn, cfg, g):
    person = add_people(conn, 1)[0]
    send(conn, cfg, g, person, ["%d번 부하 시험을 진행했습니다." % i for i in range(4)])
    send(conn, cfg, g, person, ["결론적으로 %d번 캐시를 도입했습니다." % i for i in range(4)])
    before = generate.cell_priority(conn, g)
    assert before[("pr/change", "light-verb")] == before[("pr/change", "recap")]
    conn.execute("INSERT INTO cells(branch, symptom, n, n_fix, people, theta, prior, state, split, updated_at) "
                 "VALUES ('pr/change','light-verb',9,9,5,0.85,0.5,'fix','',?)", (db.stamp(T0),))
    conn.execute("INSERT INTO cells(branch, symptom, n, n_fix, people, theta, prior, state, split, updated_at) "
                 "VALUES ('pr/change','recap',20,10,5,0.5,0.5,'','taste',?)", (db.stamp(T0),))
    after = generate.cell_priority(conn, g)
    assert after[("pr/change", "light-verb")] < before[("pr/change", "light-verb")]
    assert ("pr/change", "recap") not in after
