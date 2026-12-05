"""ko_lint.py: findings carry the governing prescription, and the pair gates catch a correction
that changed meaning, tokens, register or layout.

The golden folders follow the layout of epoko77-ai/im-not-ai: input.txt, good_output.txt (must
pass), bad_output.txt (must fail) and expected_failures.json (which gates the bad one trips)."""
import json
import os

import pytest

import kdb
import ko_lint

GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden")
GATES = {"fact-mismatch", "code-span", "code-block", "commit-prefix", "commit-trailer", "meaning-marker",
         "injected", "over-edit", "layout", "register-changed"}


def read(case, name):
    with open(os.path.join(GOLDEN, case, name), encoding="utf-8") as f:
        return f.read()


def kinds(result):
    return {i["kind"] for i in result["errors"] + result["warnings"]}


# ----------------------------------------------------------------- lint

def test_findings_name_the_prescription_for_the_branch(tree):
    text = "## 변경 사항\n\n이 변경은 재시도를 추가하기 위한 것입니다.\n\n## 테스트\n\n이 스크립트는 로그를 지우기 위한 것입니다.\n"
    r = ko_lint.lint(text, tree, "pr")
    found = {(i["line"], i["rx"]) for i in r["warnings"] if i.get("symptom") == "purpose-frame"}
    assert found == {(3, "pr/change/purpose-frame"), (7, "purpose-frame")}


def test_keep_prescription_moves_finding_to_kept(tree):
    text = "## 재현 절차\n\n해당 LBA에서만 읽기 오류가 발생함.\n"
    r = ko_lint.lint(text, tree, "defect")
    assert [i["rx"] for i in r["kept"]] == ["defect/filler-noun"]
    assert not [i for i in r["warnings"] if i.get("symptom") == "filler-noun"]
    # the same sentence in a PR description is a warning
    r = ko_lint.lint(text, tree, "pr")
    assert [i["rx"] for i in r["warnings"] if i.get("symptom") == "filler-noun"] == ["filler-noun"]


def test_long_sentence_follows_the_branch(tree):
    long = "전원을 켠 뒤 30초 안에 4KB 임의 쓰기를 QD32로 10분간 실행하고 곧바로 전원을 차단하는 절차를 동일 조건에서 10회 반복했으나 불량이 재현되지 않았음."
    r = ko_lint.lint("## 재현 조건\n\n" + long + "\n", tree, "defect")
    assert [i["rx"] for i in r["kept"]] == ["defect/repro/long-sentence"]
    r = ko_lint.lint("## 원인\n\n" + long + "\n", tree, "defect")
    assert [i["rx"] for i in r["warnings"] if i.get("symptom") == "long-sentence"] == ["long-sentence"]


def test_banned_word_is_an_error_everywhere(tree):
    for doctype in ("pr", "defect", ""):
        r = ko_lint.lint("금번 릴리스에서 관측·평가 성능 제고를 도모함", tree, doctype)
        assert {i["word"] for i in r["errors"]} == {"금번", "가운뎃점"}  # the middle dot is always corrected
        # 제고 and 도모 were banned once; now they are symptoms the team votes on
        assert [i["rx"] for i in r["warnings"] if i.get("symptom") == "stiff-word"] == ["stiff-word", "stiff-word"]


def test_voted_symptom_can_be_kept_in_a_branch_but_a_banned_word_cannot(tree):
    tree["nodes"]["pr"]["rx"]["through"] = {"action": "그대로", "method": "둔다", "as_is": "", "to_be": "", "evidence": ""}
    r = ko_lint.lint("재시도 도입을 통해 관측·평가를 맡습니다.", tree, "pr")
    assert [i["rx"] for i in r["kept"]] == ["pr/through"] and [i["word"] for i in r["errors"]] == ["가운뎃점"]
    r = ko_lint.lint("재시도 도입을 통해 관측·평가를 맡습니다.", tree, "design")
    assert [i["rx"] for i in r["warnings"] if i.get("symptom") == "through"] == ["through"]


def test_code_blocks_are_not_checked(seed):
    r = ko_lint.lint("```\n금번 테스트를 진행했습니다\n```\n", seed, "pr")
    assert not r["errors"] and not r["warnings"]


def test_symptom_without_prescription_is_reported_as_such(seed):
    r = ko_lint.lint("실패하면 다시 시도하고, 그래도 실패하면 멈춥니다.", seed, "pr")
    comma = [i for i in r["warnings"] if i.get("symptom") == "comma"]
    assert comma and comma[0]["rx"] is None and "처방 없음" in comma[0]["message"]


def test_personal_rule_is_an_error(seed):
    import re
    learned = {"rules": [(re.compile("고도화"), "R-001 고도화는 쓰지 않는다")], "problems": []}
    r = ko_lint.lint("검색을 고도화했습니다.", seed, "pr", learned=learned)
    assert [i["kind"] for i in r["errors"]] == ["learned-rule"]


def test_heading_argument_places_a_fragment(tree):
    r = ko_lint.lint("이 변경은 재시도를 추가하기 위한 것입니다.", tree, "pr", heading="변경 사항")
    assert [i["rx"] for i in r["warnings"] if i.get("symptom") == "purpose-frame"] == ["pr/change/purpose-frame"]


# ----------------------------------------------------------------- pair gates

CASES = sorted(d for d in os.listdir(GOLDEN) if os.path.isdir(os.path.join(GOLDEN, d)))


@pytest.mark.parametrize("case", CASES)
def test_golden_bad_output_trips_its_gates(case, seed):
    spec = json.loads(read(case, "expected_failures.json"))
    r = ko_lint.lint(read(case, "bad_output.txt"), seed, spec["doctype"], before=read(case, "input.txt"))
    missing = set(spec["bad_must_fail"]) - kinds(r)
    assert not missing, "%s: expected %s, got %s" % (case, sorted(missing), sorted(kinds(r)))


@pytest.mark.parametrize("case", CASES)
def test_golden_good_output_passes_every_gate(case, seed):
    spec = json.loads(read(case, "expected_failures.json"))
    r = ko_lint.lint(read(case, "good_output.txt"), seed, spec["doctype"], before=read(case, "input.txt"))
    assert not (kinds(r) & GATES), "%s: %s" % (case, [i for i in r["errors"] + r["warnings"] if i["kind"] in GATES])


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("name", ["input.txt", "good_output.txt", "bad_output.txt"])
def test_a_text_compared_with_itself_is_clean(case, name, seed):
    text = read(case, name)
    found, _ = ko_lint.pair_checks(text, text, seed, "commit")
    assert found == []


def test_marker_loss_cannot_hide_behind_a_gain_on_another_line(seed):
    before = "A 모듈은 검증하지 않았습니다.\nB 모듈은 검증했습니다.\n"
    after = "A 모듈은 검증했습니다.\nB 모듈은 검증하지 않았습니다.\n"
    assert ko_lint.marker_diff(before, after) == ""  # the totals are the same
    r = ko_lint.lint(after, seed, "pr", before=before)
    assert [i["line"] for i in r["warnings"] if i["kind"] == "meaning-marker"] == [1, 2]


def test_possibility_reworded_is_not_a_marker_change(seed):
    r = ko_lint.lint("로그에서 확인할 수 있습니다.", seed, "pr", before="로그에서 확인이 가능합니다.")
    assert "meaning-marker" not in kinds(r)


def test_split_pair_input():
    before, after = ko_lint.split_pair("원문\n<<<AFTER>>>\n교정본\n")
    assert (before, after) == ("원문\n", "교정본\n")
    assert ko_lint.split_pair("표시 없음")[0] is None


def test_register_of():
    assert ko_lint.register_of("로그를 확인했습니다. 원인은 캐시입니다.") == "합니다"
    assert ko_lint.register_of("- 로그 확인함\n- 원인 분석 중임") == "개조"
    assert ko_lint.register_of("로그를 확인했다. 원인은 캐시다.") == "다"
    assert ko_lint.register_of("확인했어요. 캐시 문제죠.") == "해요"


# ----------------------------------------------------------------- --guide

INFO = {"source": "plugin", "version": "test", "dir": ""}


def guide(text, g, doctype, heading=""):
    r = ko_lint.lint(text, g, doctype, heading=heading)
    d = kdb.build_show(g, INFO, doctype, ko_lint.headings_in(text, heading), {})
    return ko_lint.branch_lines(d), "\n".join(ko_lint.guide_lines(r, d, g))


def section(out, title):
    """Lines of the '## title' section of the guide output."""
    body = out.split("## " + title, 1)[1]
    return body.split("\n## ", 1)[0]


def test_guide_gives_found_prescriptions_in_full_and_the_rest_in_one_line(seed):
    _, out = guide("해당 설정은 config/ci.yaml에서 바꿀 수 있습니다.\n", seed, "pr")
    found, rest = section(out, "걸린 증상의 처방"), section(out, "그 밖의 처방")
    assert "- filler-noun [고침]" in found and "AS-IS:" in found and "TO-BE:" in found
    assert "filler-noun" not in rest
    assert "- announce [고침]" in rest and "AS-IS" not in rest
    assert sum(1 for x in rest.splitlines() if x.startswith("- ")) == len(seed["nodes"][""]["rx"]) - 1


def test_guide_lists_every_guard_and_the_branch_of_each_heading(tree):
    branches, out = guide("## 변경 사항\n\n이 변경은 재시도를 추가하기 위한 것입니다.\n", tree, "pr")
    assert branches == ['[단락] 제목 "변경 사항" -> pr/change (PR 설명 > 변경 내용)']
    for gid in tree["nodes"][""]["guards"]:
        assert "- %s " % gid in section(out, "지킬 것")
    assert "- pr/change/purpose-frame [고침]" in section(out, "걸린 증상의 처방")


def test_guide_shows_a_keep_prescription_that_was_found(tree):
    _, out = guide("해당 LBA에서만 읽기 오류가 발생함.\n", tree, "defect")
    assert "- defect/filler-noun [그대로]" in section(out, "걸린 증상의 처방")


def test_heading_given_for_a_fragment_picks_the_branch(tree):
    branches, _ = guide("이 변경은 재시도를 추가하기 위한 것입니다.\n", tree, "pr", heading="변경 사항")
    assert branches == ['[단락] 제목 "변경 사항" -> pr/change (PR 설명 > 변경 내용)']


@pytest.mark.parametrize("lines, flags, shown", [
    (3, [], False),
    (3, ["--words"], True),
    (ko_lint.WORDS_MIN_LINES, [], True),
])
def test_word_list_only_for_long_texts(lines, flags, shown, home, tmp_path, capsys):
    f = tmp_path / "t.md"
    f.write_text("".join("%d번째 줄에서 설정을 확인합니다.\n" % i for i in range(lines)), encoding="utf-8")
    with pytest.raises(SystemExit):
        ko_lint.main([str(f), "--guide", "--doctype", "doc"] + flags)
    out = capsys.readouterr().out
    assert "## 지킬 것" in out
    assert ("words:" in out) == shown


def test_bundled_tree_keeps_haedang_in_defect_reports_only(seed):
    text = "해당 LBA에서만 읽기 오류가 발생함.\n"
    kept = ko_lint.lint(text, seed, "defect")["kept"]
    assert [i["rx"] for i in kept] == ["defect/filler-noun"]
    warned = ko_lint.lint(text, seed, "pr")["warnings"]
    assert [i["rx"] for i in warned if i.get("symptom") == "filler-noun"] == ["filler-noun"]
