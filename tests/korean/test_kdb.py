"""kdb.py: branch resolution, inheritance, locked guards, loading the tree, and slop reports."""
import json
import os

import pytest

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


def test_a_document_type_may_set_its_register(seed):
    import tree as tree_mod
    assert kdb.register_target(seed, "pr") == "합니다" and kdb.register_target(seed, "PR 설명") == "합니다"
    assert kdb.register_target(seed, "design") == "" and kdb.register_target(seed, "") == ""
    assert "문체: ~합니다" in tree_mod.tree_md(seed)
    assert kdb.build_show(seed, {}, "pr", [], {})["register"] == "합니다"
    assert kdb.build_show(seed, {}, "design", [], {})["register"] == ""


def test_only_a_document_type_sets_a_register(tree_dir):
    import tree as tree_mod
    pr = tree_dir / "nodes" / "pr" / "_node.md"
    pr.write_text(pr.read_text(encoding="utf-8").replace("~합니다", "~합쇼"), encoding="utf-8")
    change = tree_dir / "nodes" / "pr" / "change" / "_node.md"
    change.write_text(change.read_text(encoding="utf-8") + "- 문체: ~다\n", encoding="utf-8")
    _, errs = tree_mod.load_dir(str(tree_dir))
    assert any("nodes/pr/_node.md: 문체 must be one of" in e for e in errs), errs
    assert any("nodes/pr/change/_node.md: 문체 belongs in a document type" in e for e in errs), errs


def test_detect_and_long_sentence(seed):
    assert kdb.has_symptom(seed, "purpose-frame", "문제를 해결하기 위한 것입니다")
    assert not kdb.has_symptom(seed, "purpose-frame", "문제를 해결합니다")
    long = "가" * 81 + "다."
    assert kdb.has_symptom(seed, "long-sentence", long)
    assert not kdb.has_symptom(seed, "long-sentence", "짧은 문장입니다.")
    assert not kdb.has_symptom(seed, "noun-chain", "신규 캐시 도입에 따른 DB 부하 경감")  # no detector: people judge


# ----------------------------------------------------------------- loading the tree

def test_bundled_tree_is_used_by_default(home):
    g, info = kdb.load_guidelines()
    assert info["source"] == "plugin" and len(info["version"]) == 7
    assert kdb.valid_guidelines(g)
    assert kdb.load_guidelines()[1]["version"] == info["version"]  # same files, same version


def test_local_tree_from_config_and_its_prescriptions_apply(home, tree_dir):
    (tree_dir / "nodes" / "pr" / "recap.md").write_text(
        "# 요약 반복\n\n- 처방: 그대로\n- 방법: PR 설명 끝의 요약은 둔다\n", encoding="utf-8")
    write_config(home, guidelines_dir=str(tree_dir))
    g, info = kdb.load_guidelines()
    assert info["source"] == "local" and info["dir"] == str(tree_dir)
    assert kdb.effective(g, "pr/change")["recap"]["id"] == "pr/recap"
    assert kdb.effective(g, "design")["recap"]["id"] == "recap"


def test_broken_tree_stops_with_the_problems(home, tree_dir):
    (tree_dir / "nodes" / "pr" / "recap.md").write_text("# 요약 반복\n\n- 처방: 아마도\n", encoding="utf-8")
    write_config(home, guidelines_dir=str(tree_dir))
    with pytest.raises(SystemExit) as e:
        kdb.load_guidelines()
    assert "does not compile" in str(e.value) and "nodes/pr/recap.md" in str(e.value)


# ----------------------------------------------------------------- asking to report

def test_ask_says_yes_once_per_interval(home):
    assert kdb.should_ask({}, now=1000.0)
    assert not kdb.should_ask({}, now=1000.0 + 3600)
    assert kdb.should_ask({}, now=1000.0 + 25 * 3600)
    assert kdb.should_ask({"ask_every_hours": 0}, now=1.0) and kdb.should_ask({"ask_every_hours": 0}, now=1.0)
    assert not kdb.should_ask({"ask_every_hours": -1})


# ----------------------------------------------------------------- slop reports

CASE = {"doctype": "PR 설명", "heading": "변경 사항", "symptom": "purpose-frame", "action": "고침",
        "original": "신규 캐시 도입을 통해 DB 부하를 경감하기 위한 것입니다.",
        "corrected": "신규 캐시를 도입해 DB 부하를 줄이기 위한 것입니다.",
        "final": "신규 캐시를 도입해 DB 부하를 줄였습니다.", "choice": "직접 수정", "reason": "결과를 쓴다"}


def test_issue_body_has_the_form_headings_and_what_the_checker_saw(seed):
    title, body, problems = kdb.build_issue(CASE, seed, {"source": "plugin", "version": "abc1234"})
    assert not problems
    assert title.startswith("[slop] pr/purpose-frame: 신규 캐시")
    for heading in ("### 문서 유형", "### 단락 제목", "### 증상", "### 원문", "### 에이전트 교정",
                    "### 원하는 문구", "### 선택", "### 이유", "### 제안", "### 환경"):
        assert heading in body
    assert "- 가지: pr/change" in body and "purpose-frame [고침]" in body and "through [고침]" in body
    assert "- 지침: 플러그인 abc1234" in body and body.startswith(kdb.ISSUE_MARK)


def test_issue_form_uses_the_same_headings():
    form = os.path.join(os.path.dirname(os.path.dirname(kdb.SCRIPT_DIR)), ".github", "ISSUE_TEMPLATE", "slop.yml")
    text = open(form, encoding="utf-8").read()
    for label in ("문서 유형", "단락 제목", "증상", "원문", "에이전트 교정", "원하는 문구", "선택", "이유", "제안"):
        assert "label: %s\n" % label in text


def test_issue_hides_addresses_and_refuses_secrets(seed):
    case = dict(CASE, original="설정은 C:/Users/someone/app.md 참고, 문의는 dev@example.com")
    _, body, problems = kdb.build_issue(case, seed, {"source": "plugin", "version": "x"})
    assert not problems and "someone" not in body and "dev@example.com" not in body
    assert "<USER>" in body and "<EMAIL>" in body
    _, _, problems = kdb.build_issue(dict(CASE, original="token = ghp_" + "a1" * 15), seed, {})
    assert any("secret" in p for p in problems)
    _, _, problems = kdb.build_issue({"doctype": "pr", "original": ""}, seed, {})
    assert any("original" in p for p in problems) and any("final" in p for p in problems)


def test_issue_without_gh_is_kept_in_the_outbox(home, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(kdb, "run", lambda *a, **k: (127, b"", b"not found"))
    case = tmp_path / "case.json"
    case.write_text(json.dumps(CASE, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        kdb.main(["issue", str(case)])
    assert e.value.code == 1
    assert "gh (GitHub CLI) is not installed" in capsys.readouterr().out
    files = os.listdir(os.path.join(str(home), "outbox"))
    assert len(files) == 1 and files[0].startswith("slop-")


def test_issue_dry_run_prints_without_calling_gh(home, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(kdb, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("gh called")))
    case = tmp_path / "case.json"
    case.write_text(json.dumps(CASE, ensure_ascii=False), encoding="utf-8")
    kdb.main(["issue", str(case), "--dry-run"])
    out = capsys.readouterr().out
    assert "저장소: rudalsgecko/korean-auditor" in out and "### 원하는 문구" in out


# ----------------------------------------------------------------- show

def test_show_lists_branch_differences_only_for_that_heading(home, tree, monkeypatch, capsys):
    monkeypatch.setattr(kdb, "load_guidelines", lambda cfg=None: (tree, {"source": "plugin", "version": "t", "dir": ""}))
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
