"""harvest.py: what is taken from a transcript, what is left out, and secret removal."""
import json
import random

import harvest
import kdb
from conftest import write_config

KOREAN_ANSWER = ("캐시 만료 시간을 10초에서 60초로 늘렸습니다. 해당 변경으로 DB 조회가 줄어듭니다.\n\n"
                 "## 테스트\n\n부하 시험을 진행했습니다. 응답 시간은 평균 120ms에서 80ms로 줄었습니다.")


def rec(kind="assistant", entrypoint="cli", cwd="C:/work/app", content=None, **extra):
    d = {"type": kind, "entrypoint": entrypoint, "cwd": cwd, "timestamp": "2099-01-01T00:00:00.000Z",
         "isSidechain": False, "message": {"role": "assistant", "content": content or []}}
    d.update(extra)
    return d


def text(t):
    return {"type": "text", "text": t}


def tool(name, **inp):
    return {"type": "tool_use", "name": name, "input": inp}


def write_transcript(folder, name, records):
    proj = folder / "C--work-app"
    proj.mkdir(parents=True, exist_ok=True)
    path = proj / name
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")
    return path


def read_all(path, exclude=None):
    entry = {}
    return list(harvest.read_transcript(str(path), 0, "", exclude, entry)), entry


# ----------------------------------------------------------------- what is taken

def test_takes_answer_md_write_pr_body_and_commit(tmp_path):
    pr_cmd = "gh pr create --title \"캐시\" --body \"$(cat <<'EOF'\n## 변경 사항\n\n캐시 만료 시간을 늘렸습니다.\nEOF\n)\""
    path = write_transcript(tmp_path, "s1.jsonl", [
        rec(content=[text(KOREAN_ANSWER)]),
        rec(content=[tool("Write", file_path="C:/work/app/docs/design.md", content="# 캐시 설계\n\n캐시는 10초마다 갱신된다.")]),
        rec(content=[tool("Edit", file_path="C:/work/app/README.md", old_string="x", new_string="설치는 아래 명령으로 합니다.")]),
        rec(content=[tool("Bash", command=pr_cmd)]),
        rec(content=[tool("Bash", command="git commit -m \"fix(cache): 만료 시간을 60초로 늘림\" -m \"조회 수를 줄이기 위함\"")]),
    ])
    items, _ = read_all(path)
    assert [(r, h) for r, h, _ in items] == [("answer", ""), ("doc", "design.md"), ("doc", "README.md"), ("pr", ""), ("commit", "")]
    assert items[3][2].startswith("## 변경 사항") and "EOF" not in items[3][2]
    assert items[4][2] == "fix(cache): 만료 시간을 60초로 늘림\n\n조회 수를 줄이기 위함"


def test_leaves_out_people_thinking_headless_sidechain_and_other_files(tmp_path):
    path = write_transcript(tmp_path, "s2.jsonl", [
        rec(kind="user", content=[text("사용자가 쓴 한국어 문장입니다.")]),
        rec(content=[{"type": "thinking", "thinking": "생각 블록의 한국어 문장입니다."}]),
        rec(entrypoint="sdk-cli", content=[text("헤드리스 실행의 한국어 답변입니다.")]),
        rec(isSidechain=True, content=[text("서브에이전트 사이드체인의 답변입니다.")]),
        rec(content=[tool("Write", file_path="C:/work/app/main.py", content="# 한국어 주석이 있는 코드")]),
        rec(content=[tool("Bash", command="echo \"한국어를 출력하는 명령\"")]),
        rec(content=[text("English only answer.")]),
    ])
    items, _ = read_all(path)
    assert items == []


def test_auditor_session_is_skipped_for_good(tmp_path):
    path = write_transcript(tmp_path, "s3.jsonl", [
        {"type": "agent-setting", "agentSetting": "korean-auditor", "sessionId": "x"},
        rec(content=[text(KOREAN_ANSWER)]),
    ])
    items, entry = read_all(path)
    assert items == [] and entry["skip"] is True
    # a later run starts after the marker and must still skip
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec(content=[text(KOREAN_ANSWER)]), ensure_ascii=False) + "\n")
    assert list(harvest.read_transcript(str(path), entry["offset"], "", None, entry)) == []


def test_excluded_working_folder(tmp_path):
    path = write_transcript(tmp_path, "s4.jsonl", [
        rec(cwd="C:\\work\\secret-project\\sub", content=[text(KOREAN_ANSWER)]),
        rec(cwd="C:/work/app", content=[text(KOREAN_ANSWER)]),
    ])
    items, _ = read_all(path, exclude=["c:/work/secret-project"])
    assert len(items) == 1
    assert harvest.excluded_cwd("C:/work/secret-project", ["C:\\Work\\Secret-Project\\"])
    assert not harvest.excluded_cwd("C:/work/secret-project2", ["C:/work/secret-project"])
    assert harvest.excluded_cwd("C:/clients/acme/app", ["C:/clients/*"])


def test_offset_means_nothing_is_read_twice(tmp_path):
    path = write_transcript(tmp_path, "s5.jsonl", [rec(content=[text(KOREAN_ANSWER)])])
    items, entry = read_all(path)
    assert len(items) == 1
    assert list(harvest.read_transcript(str(path), entry["offset"], "", None, entry)) == []


# ----------------------------------------------------------------- excerpts

def test_excerpts_carry_heading_and_previous_sentence():
    ex = harvest.excerpts_of(KOREAN_ANSWER)
    assert [e["heading"] for e in ex] == ["", "테스트"]
    assert ex[1]["text"].startswith("부하 시험을 진행했습니다.") and ex[1]["prev"] == ""  # a heading resets the context
    long = " ".join("문장 %d번입니다." % i for i in range(1, 7))
    ex = harvest.excerpts_of(long)
    assert [len(e["text"].split(". ")) for e in ex] == [4, 2]
    assert ex[1]["prev"] == "문장 4번입니다."


def test_code_blocks_and_tables_are_dropped():
    md = "설명 문장입니다.\n\n```python\nprint('코드 안의 한국어')\n```\n\n| 표 | 안의 글 |\n| - | - |\n| 가 | 나 |\n\n- 첫째 항목임\n- 둘째 항목임\n"
    ex = harvest.excerpts_of(md)
    assert [e["text"] for e in ex] == ["설명 문장입니다.", "- 첫째 항목임\n- 둘째 항목임"]


def test_short_and_mostly_english_excerpts_are_not_usable():
    assert not harvest.acceptable("짧음.")
    assert not harvest.acceptable("The cache TTL moved from 10s to 60s in production 설정.")
    assert harvest.acceptable("캐시 만료 시간을 10초에서 60초로 늘렸습니다.")


# ----------------------------------------------------------------- secrets

def test_scrub_replaces_addresses_paths_and_names():
    t, risky = harvest.scrub("문의는 dev.kim@example.com, 서버는 10.20.30.40, 로그는 C:\\Users\\Hong Gildong\\app\\run.log, "
                             "문서는 https://wiki.example.com/x?id=3 에 있고 honggd가 확인함", names=["honggd"])
    assert not risky
    assert "<EMAIL>" in t and "<IP>" in t and "<URL>" in t and "C:\\Users\\<USER>\\app" in t and "<USER>가 확인함" in t
    for leaked in ("example.com", "10.20.30.40", "Hong Gildong", "honggd"):
        assert leaked not in t


def test_secrets_make_an_excerpt_risky():
    for secret in ["토큰은 ghp_abcdefghijklmnopqrstuvwxyz0123456789 입니다",
                   "API_KEY=sk-ant-abcdefghijklmnop1234 로 설정함",
                   "비밀번호: hunter2-long 로 접속함",
                   "password = \"s3cretValue\" 를 넣음",
                   "키는 AKIAIOSFODNN7EXAMPLE 임",
                   "해시는 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08 임",
                   "접속 주소는 postgres://admin:pw1234@db.internal:5432/app 임",
                   "Authorization: Bearer abcdefghijklmnopqrstuvwx 를 붙임"]:
        assert harvest.scrub(secret)[1], secret
    for fine in ["커밋 a1b2c3d에서 고쳤습니다", "retry_count를 3으로 바꿨습니다", "토큰 수가 2,000개를 넘습니다",
                 "src/components/auth/login_form/index.tsx 파일을 고쳤습니다", "test_resolve_branch_with_heading_trail 테스트를 더했습니다"]:
        assert not harvest.scrub(fine)[1], fine


def test_collect_drops_risky_and_duplicate_excerpts(seed):
    items = [("answer", "", "배포 스크립트에서 쓰는 토큰은 ghp_abcdefghijklmnopqrstuvwxyz0123456789 로 설정했고 운영 서버에도 같은 값을 넣어 두었습니다."),
             ("answer", "", "부하 시험을 진행했습니다. 응답 시간이 줄었습니다."),
             ("answer", "", "부하 시험을 진행했습니다. 응답 시간이 줄었습니다."),
             ("pr", "", "## 변경 사항\n\n이 변경은 재시도를 추가하기 위한 것입니다.")]
    out, counts = harvest.collect(items, seed, [], set())
    assert counts["secret"] == 1 and counts["duplicate"] == 1
    assert [(e["doctype"], e["heading"], e["hits"]) for e in out] == [
        ("answer", "", ["light-verb"]), ("pr", "변경 사항", ["purpose-frame"])]


def test_choose_prefers_findings_spreads_symptoms_and_mixes_clean():
    flagged = [{"hits": ["light-verb"], "id": i} for i in range(40)] + [{"hits": ["recap"], "id": 100 + i} for i in range(3)]
    clean = [{"hits": [], "id": 200 + i} for i in range(20)]
    picked = harvest.choose(flagged + clean, 30, random.Random(1))
    assert len(picked) == 30
    assert sum(1 for e in picked if not e["hits"]) == 6
    assert sum(1 for e in picked if e["hits"] == ["recap"]) == 3  # the rare symptom is not crowded out
    assert len(harvest.choose(clean, 30, random.Random(1))) == 6  # clean ones never fill the day


# ----------------------------------------------------------------- run

def test_dry_run_sends_and_records_nothing(home, tmp_path, capsys):
    write_transcript(tmp_path, "s6.jsonl", [rec(content=[text(KOREAN_ANSWER)])])
    write_config(home, harvest={"enabled": True})
    assert harvest.main(["--dry-run", "--projects", str(tmp_path), "--show", "2"]) == 0
    out = capsys.readouterr().out
    assert "dry run" in out and "부하 시험을 진행했습니다" in out
    assert not (home / "harvest-state.json").exists() and not (home / "sent").exists()


def test_run_sends_once_and_remembers(home, tmp_path, monkeypatch):
    write_transcript(tmp_path, "s7.jsonl", [rec(content=[text(KOREAN_ANSWER)])])
    write_config(home, harvest={"enabled": True}, server="http://127.0.0.1:1", token="t")
    posted = []
    monkeypatch.setattr(kdb, "post_json", lambda cfg, route, payload, timeout=15: (posted.append((route, payload)) or (True, {"accepted": 2})))
    assert harvest.main(["--projects", str(tmp_path)]) == 0
    assert posted[0][0] == "/api/v1/segments" and len(posted[0][1]["segments"]) == 2
    assert set(posted[0][1]["segments"][0]) == {"doctype", "route", "heading", "prev", "text", "hits", "hash"}
    assert len((home / "sent").glob("*.jsonl").__next__().read_text(encoding="utf-8").splitlines()) == 2
    assert harvest.main(["--projects", str(tmp_path)]) == 0
    assert len(posted) == 1  # nothing new, nothing sent


def test_failed_send_keeps_the_position(home, tmp_path, monkeypatch):
    write_transcript(tmp_path, "s8.jsonl", [rec(content=[text(KOREAN_ANSWER)])])
    write_config(home, harvest={"enabled": True}, server="http://127.0.0.1:1", token="t")
    monkeypatch.setattr(kdb, "post_json", lambda *a, **k: (False, "connection refused"))
    assert harvest.main(["--projects", str(tmp_path)]) == 1
    assert not (home / "harvest-state.json").exists()


def test_off_by_default(home, tmp_path, monkeypatch):
    write_transcript(tmp_path, "s9.jsonl", [rec(content=[text(KOREAN_ANSWER)])])
    monkeypatch.setattr(kdb, "post_json", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not send")))
    assert harvest.main(["--projects", str(tmp_path)]) == 0
