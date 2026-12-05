"""kdb.py: branch resolution, inheritance, locked guards, and fetch with cache and seed fallback."""
import copy
import json
import time

import kdb
from conftest import write_config


# ----------------------------------------------------------------- branch resolution

def test_doctype_by_slug_name_and_hint(seed):
    assert kdb.resolve_doctype(seed, "pr") == "pr"
    assert kdb.resolve_doctype(seed, "PR 설명") == "pr"
    assert kdb.resolve_doctype(seed, "불량 보고") == "defect"
    assert kdb.resolve_doctype(seed, "docs/cache-design.md") == "design"
    assert kdb.resolve_doctype(seed, "소설") == ""
    assert kdb.resolve_doctype(seed, "") == ""


def test_route_gives_doctype(seed):
    assert kdb.route_doctype(seed, "pr") == "pr"
    assert kdb.route_doctype(seed, "commit") == "commit"
    assert kdb.route_doctype(seed, "answer") == "answer"
    assert kdb.route_doctype(seed, "doc", "notes.md 회의 메모") == "doc"
    assert kdb.route_doctype(seed, "doc", "주간보고 12월 1주") == "weekly"


def test_heading_picks_paragraph_role(seed):
    assert kdb.resolve_branch(seed, "pr", "변경 사항") == "pr/change"
    assert kdb.resolve_branch(seed, "pr", "## Changes") == "pr/change"
    assert kdb.resolve_branch(seed, "pr", "테스트 방법") == "pr/test"
    assert kdb.resolve_branch(seed, "defect", "재현 절차") == "defect/repro"


def test_unknown_levels_stop_the_descent(seed):
    assert kdb.resolve_branch(seed, "pr", "기타") == "pr"
    assert kdb.resolve_branch(seed, "pr", "") == "pr"
    assert kdb.resolve_branch(seed, "소설", "변경 사항") == ""
    assert kdb.resolve_branch(seed, "", "변경 사항") == ""


def test_ascii_keyword_needs_a_whole_word(seed):
    # 'test' names the 시험 branch, but 'latest' must not
    assert kdb.resolve_branch(seed, "pr", "Test plan") == "pr/test"
    assert kdb.resolve_branch(seed, "pr", "Latest numbers") == "pr"


def test_heading_trail_uses_nearest_heading_that_names_a_branch(seed):
    assert kdb.resolve_branch(seed, "pr", "변경 사항 > 캐시") == "pr/change"
    assert kdb.resolve_branch(seed, "pr", "테스트 > 변경 사항") == "pr/change"
    assert kdb.resolve_branch(seed, "pr", ["개요", "테스트"]) == "pr/test"


# ----------------------------------------------------------------- inheritance

def test_branch_inherits_and_overrides_one_symptom(tree):
    root = kdb.effective(tree, "")
    change = kdb.effective(tree, "pr/change")
    assert change["purpose-frame"]["id"] == "pr/change/purpose-frame"
    assert change["purpose-frame"]["origin"] == "pr/change"
    assert root["purpose-frame"]["id"] == "purpose-frame"
    # every other symptom still comes from the root
    for sym, rx in change.items():
        if sym != "purpose-frame":
            assert rx["origin"] == "", sym
            assert rx["method"] == root[sym]["method"]


def test_override_does_not_leak_to_sibling_or_other_doctype(tree):
    assert kdb.effective(tree, "pr/test")["purpose-frame"]["origin"] == ""
    assert kdb.effective(tree, "design")["purpose-frame"]["origin"] == ""
    assert kdb.effective(tree, "defect/repro")["long-sentence"]["action"] == "그대로"
    assert kdb.effective(tree, "defect/cause")["long-sentence"]["action"] == "고침"
    # a document type prescription reaches the paragraph roles below it
    assert kdb.effective(tree, "defect/repro")["filler-noun"]["id"] == "defect/filler-noun"


def test_guards_are_root_only(tree):
    assert "guard-negation" in kdb.guards(tree)
    assert all("guards" not in node for path, node in tree["nodes"].items() if path)
    assert not any(sym.startswith("guard-") for sym in kdb.effective(tree, "pr/change"))


def test_detect_and_long_sentence(seed):
    assert kdb.has_symptom(seed, "purpose-frame", "문제를 해결하기 위한 것입니다")
    assert not kdb.has_symptom(seed, "purpose-frame", "문제를 해결합니다")
    long = "가" * 81 + "다."
    assert kdb.has_symptom(seed, "long-sentence", long)
    assert not kdb.has_symptom(seed, "long-sentence", "짧은 문장입니다.")
    assert not kdb.has_symptom(seed, "noun-chain", "신규 캐시 도입에 따른 DB 부하 경감")  # no detector: people judge


# ----------------------------------------------------------------- fetch, cache, seed

def test_fetch_from_remote_then_ttl_skips(home, remote):
    path, publish = remote
    write_config(home, guidelines=str(path))
    g, info = kdb.load_guidelines(do_fetch=True)
    assert info["source"] == "remote" and info["fetch"] == "fetched" and len(info["commit"]) == 40
    newer = copy.deepcopy(g)
    newer["nodes"]["pr"]["rx"]["recap"] = {"action": "그대로", "method": "m", "as_is": "", "to_be": "", "evidence": ""}
    publish(newer)
    g2, info2 = kdb.load_guidelines(do_fetch=True)  # fetched a moment ago: skipped
    assert info2["fetch"] == "fresh" and "recap" not in g2["nodes"]["pr"]["rx"]
    g3, info3 = kdb.load_guidelines(do_fetch=True, force=True)
    assert info3["fetch"] == "fetched" and g3["nodes"]["pr"]["rx"]["recap"]["action"] == "그대로"


def test_unreachable_remote_falls_back_to_cache(home, remote, tmp_path):
    path, _ = remote
    write_config(home, guidelines=str(path))
    kdb.load_guidelines(do_fetch=True)
    write_config(home, guidelines=str(tmp_path / "gone"))
    g, info = kdb.load_guidelines(do_fetch=True)
    assert info["source"] == "cache" and info["fetch"].startswith("failed")
    assert kdb.valid_guidelines(g)


def test_no_cache_falls_back_to_seed(home, tmp_path):
    write_config(home, guidelines=str(tmp_path / "gone"))
    g, info = kdb.load_guidelines(do_fetch=True)
    assert info["source"] == "seed" and info["fetch"].startswith("failed")
    assert kdb.valid_guidelines(g)


def test_no_remote_configured_uses_seed(home):
    g, info = kdb.load_guidelines(do_fetch=True)
    assert info["source"] == "seed" and info["fetch"] == "no-remote"


def test_failed_fetch_is_not_retried_at_once(home, tmp_path):
    write_config(home, guidelines=str(tmp_path / "gone"))
    kdb.load_guidelines(do_fetch=True)
    started = time.time()
    _, info = kdb.load_guidelines(do_fetch=True)
    assert info["fetch"].startswith("failed") and time.time() - started < 1.0


def test_broken_remote_file_keeps_cache(home, remote):
    path, publish = remote
    write_config(home, guidelines=str(path))
    kdb.load_guidelines(do_fetch=True)
    publish({"schema": 999})
    g, info = kdb.load_guidelines(do_fetch=True, force=True)
    assert info["source"] == "cache" and "schema" in info["fetch"]
    assert kdb.valid_guidelines(g)


# ----------------------------------------------------------------- show

def test_show_lists_branch_differences_only_for_that_heading(home, remote, tree, capsys):
    path, publish = remote
    publish(tree)
    write_config(home, guidelines=str(path))
    kdb.main(["show", "--doctype", "pr", "--heading", "변경 사항", "--heading", "기타", "--json"])
    d = json.loads(capsys.readouterr().out)
    assert d["base"] == "pr"
    assert [h["branch"] for h in d["headings"]] == ["pr/change", "pr"]
    assert [x["id"] for x in d["deeper"]["pr/change"]] == ["pr/change/purpose-frame"]
    assert all("/" not in x["id"] for x in d["rx"])  # the pr node itself adds nothing in this tree
    kdb.main(["show", "--doctype", "defect", "--json"])
    d = json.loads(capsys.readouterr().out)
    ids = {x["id"] for x in d["rx"]}
    assert "defect/filler-noun" in ids and "pr/change/purpose-frame" not in ids


def test_show_puts_personal_rules_first(home, tmp_path, capsys):
    rules = tmp_path / "learned-rules.md"
    rules.write_text("# 규칙\n\n<!--\n### R-000 예시\n-->\n\n## 규칙\n\n### R-001 고도화는 쓰지 않는다\n"
                     "- 문맥: 공통\n- 원칙: 무엇을 바꿨는지 동사로 쓴다\n- 탐지: `고도화`\n", encoding="utf-8")
    write_config(home, personal_rules=str(rules))
    kdb.main(["show", "--doctype", "pr"])
    out = capsys.readouterr().out
    assert "R-001 고도화는 쓰지 않는다" in out and "R-000" not in out
    assert out.index("개인 규칙") < out.index("지킬 것") < out.index("처방: pr")
