"""ko_lint.py: findings carry the governing prescription, and the pair gates catch a correction
that changed meaning, tokens, register or layout.

The golden folders follow the layout of epoko77-ai/im-not-ai: input.txt, good_output.txt (must
pass), bad_output.txt (must fail) and expected_failures.json (which gates the bad one trips)."""
import difflib
import json
import os
import re
import time

import pytest

import kdb
import ko_lint

GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden")
GATES = {"fact-mismatch", "code-span", "quote-span", "code-block", "commit-prefix", "commit-trailer",
         "meaning-marker", "injected", "over-edit", "layout", "register-changed"}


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
    assert ko_lint.marker_change(before, after) == ""  # the totals are the same
    r = ko_lint.lint(after, seed, "pr", before=before)
    assert [i["line"] for i in r["warnings"] if i["kind"] == "meaning-marker"] == [1, 2]


def test_possibility_reworded_is_not_a_marker_change(seed):
    r = ko_lint.lint("로그에서 확인할 수 있습니다.", seed, "pr", before="로그에서 확인이 가능합니다.")
    assert "meaning-marker" not in kinds(r)


# ----------------------------------------------------------------- locked text

def test_quotes_need_hangul_and_ignore_apostrophes():
    assert ko_lint.quoted("don't touch the user's file, it's \"done\"") == {}
    assert ko_lint.quoted("'해당'이 맞고 “저장 실패”와 「설정」, 『매뉴얼』을 본다") == {"해당": 1, "저장 실패": 1, "설정": 1, "매뉴얼": 1}
    assert ko_lint.quoted("그는 \"'안 된다'고 했다\"고 적었다") == {"'안 된다'고 했다": 1}  # the outer quote holds the inner one
    assert ko_lint.quoted("`\"저장\"` 문자열") == {}  # backticks are code-span's
    assert ko_lint.quoted("```\n\"저장 실패\"\n```\n") == {}


def test_an_abbreviated_year_does_not_open_a_quote(seed):
    # '24년 is a year, not the start of a quote that the next ' would close (#19)
    assert ko_lint.quoted("'24년 하반기 결산에서 '저장' 버튼 오류를 고쳤습니다.") == {"저장": 1}
    assert ko_lint.quoted("'24년과 '25년 실적을 비교했습니다.") == {}
    assert ko_lint.quoted("'10분 후 다시 시도' 문구가 뜹니다.") == {"10분 후 다시 시도": 1}  # other digits still quote
    r = ko_lint.lint("'24년 하반기 결산에서 금번 '저장' 버튼 오류를 고쳤습니다.\n", seed, "pr")
    assert [i["word"] for i in r["errors"]] == ["금번"]
    before = "'24년 하반기 결산에서 '저장' 버튼 오류를 고쳤습니다.\n"
    r = ko_lint.lint("'24년 하반기 결산 때 '저장' 버튼 오류를 고쳤습니다.\n", seed, "pr", before=before)
    assert "quote-span" not in kinds(r)
    r = ko_lint.lint("'24년 하반기 결산에서 '저장하기' 버튼 오류를 고쳤습니다.\n", seed, "pr", before=before)
    assert [i["kind"] for i in r["errors"]] == ["quote-span"]


def test_quote_marks_may_change_but_not_the_text_inside(seed):
    before = "화면에 \"저장하지 못했습니다\"가 뜹니다.\n"
    r = ko_lint.lint("화면에 “저장하지 못했습니다”가 뜹니다.\n", seed, "pr", before=before)
    assert "quote-span" not in kinds(r)
    r = ko_lint.lint("화면에 저장하지 못했다는 문구가 뜹니다.\n", seed, "pr", before=before)
    assert [i["kind"] for i in r["errors"]] == ["quote-span"]


def test_words_and_symptoms_are_not_reported_in_locked_text(seed):
    r = ko_lint.lint("오류 `금번 요청 실패`와 \"금번 해당 작업을 진행할 수 없음\" 문구가 뜹니다.\n", seed, "defect")
    assert not r["errors"] and not [i for i in r["warnings"] if i["kind"] == "symptom"]
    r = ko_lint.lint("금번 배포에서 해당 오류를 고쳤습니다.\n", seed, "pr")
    assert [i["word"] for i in r["errors"]] == ["금번"]


def test_a_finding_across_locked_text_shows_the_text_as_written(seed):
    # the regexes run on the masked line, but the finding cuts its match out of the line itself (#24)
    import audit_report
    for line, sym, match in (('이는 "저장 실패" 상태를 의미합니다.', "empty-frame", '이는 "저장 실패" 상태를 의미합니다'),
                             ("이는 `foo bar` 상태를 의미합니다.", "empty-frame", "이는 `foo bar` 상태를 의미합니다"),
                             ("단순히 “설정” 화면이 아니라 흐름을 바꿉니다.", "contrast-frame", "단순히 “설정” 화면이 아니라"),
                             ('**"설정" 화면:** 바꿨습니다.', "punctuation", '**"설정" 화면:**')):
        found = [i for i in ko_lint.lint(line + "\n", seed, "pr")["warnings"] if i.get("symptom") == sym]
        assert [i["match"] for i in found] == [match] and ko_lint.MASK not in found[0]["message"], found
        assert "<mark>" in audit_report.highlight(line, [match])  # so the report can mark it
    rule = (re.compile(r"화면[^.\n]{0,10}바꿨"), "규칙")  # a personal rule may cross locked text too
    r = ko_lint.lint("화면 “설정”을 바꿨습니다.\n", seed, "pr", learned={"rules": [rule]})
    assert [i["match"] for i in r["errors"]] == ["화면 “설정”을 바꿨"]


def test_quote_lines_are_locked_but_alerts_are_the_authors(seed):
    quote = "고객 메일 원문:\n\n> 금번 배포 이후 해당 화면이 열리지 않습니다.\n"
    r = ko_lint.lint(quote, seed, "mail")
    assert not r["errors"] and not [i for i in r["warnings"] if i["kind"] == "symptom"]
    r = ko_lint.lint(quote.replace("금번", "이번"), seed, "mail", before=quote)
    assert [i["kind"] for i in r["errors"]] == ["quote-span"]
    alert = "> [!NOTE]\n> 금번 배포부터 적용합니다.\n"
    assert [i["word"] for i in ko_lint.lint(alert, seed, "pr")["errors"]] == ["금번"]


# ----------------------------------------------------------------- sentence pairs

def test_sentences_are_not_cut_inside_quotes_or_backticks():
    units = ko_lint.sentence_units("- 화면에 \"저장 실패. 다시 시도\" 문구와 `a. b`가 뜹니다. 다음 문장입니다.\n")
    assert [u[3] for u in units] == ["화면에 \"저장 실패. 다시 시도\" 문구와 `a. b`가 뜹니다.", "다음 문장입니다."]


def test_merged_sentences_are_paired_as_a_group():
    b = ko_lint.sentence_units("재시도 간격을 1초에서 5초로 늘렸습니다.\n최대 재시도 횟수는 3회로 줄였습니다.\n"
                               "부하 시험은 하지 않았습니다.\n운영 환경에는 다음 주에 적용합니다.\n")
    a = ko_lint.sentence_units("재시도 간격을 1초에서 5초로 늘리고 최대 재시도 횟수는 3회로 줄였으며 부하 시험은 하지 않았습니다.\n"
                               "운영 환경에는 다음 주에 적용합니다.\n")
    assert [(len(x), len(y)) for x, y in ko_lint.align(b, a)] == [(3, 1), (1, 1)]


def test_marker_warning_shows_both_sentences_and_the_two_choices(seed):
    r = ko_lint.lint("운영 환경에서는 검증했습니다.\n", seed, "pr", before="운영 환경에서는 검증하지 않았습니다.\n")
    [w] = [i for i in r["warnings"] if i["kind"] == "meaning-marker"]
    assert w["line"] == 1 and w["message"].startswith("#1 부정 1->0. Decide: 되돌림 if the meaning changed (take the original sentence and")
    assert "그대로 if not (say why in one line)." in w["message"]
    assert "original:  운영 환경에서는 검증하지 않았습니다." in w["message"]
    assert "corrected: 운영 환경에서는 검증했습니다." in w["message"]
    assert (w["candidate"], w["change"], w["why"], w["original_line"]) == (1, "부정 1->0", "", 1)
    assert (w["original"], w["corrected"]) == ("운영 환경에서는 검증하지 않았습니다.", "운영 환경에서는 검증했습니다.")


def test_a_dropped_sentence_with_a_marker_is_reported(seed):
    before = "캐시를 고쳤습니다. 운영 환경에서는 아직 검증하지 않았습니다.\n"
    r = ko_lint.lint("캐시를 고쳤습니다.\n", seed, "pr", before=before)
    [w] = [i for i in r["warnings"] if i["kind"] == "meaning-marker"]
    assert "gone from the correction. Decide: 되돌림 (put the sentence back)" in w["message"] and "(original line 1)" in w["message"]


# ----------------------------------------------------------------- meaning-marker candidates

def candidates(before, after):
    """(line in the correction, change) of each candidate the agent has to decide."""
    return [(g["line"], g["change"]) for g in ko_lint.marker_groups(before, after)]


def negations(s):
    return ko_lint.marker_classes(s)["부정"]


def test_the_checker_nominates_and_never_rewrites(seed):
    # #26: a regex cannot tell 잘못's 못 or 함수가 있다's 수가 있 from a marker, so it only nominates the pair
    # and the agent decides. Before, these two pairs were put back and took the light-verb fix with them.
    for before, after, change in [
        ("잘못된 설정값을 수정하였습니다.\n", "틀린 설정값을 고쳤습니다.\n", "못 1->0"),
        ("함수가 있는지 확인하였습니다.\n", "함수가 정의됐는지 확인했습니다.\n", "가능 1->0"),
        ("배포를 하지 않았습니다.\n", "배포를 하지 못했습니다.\n", "부정 1->0, 못 0->1"),  # a real change of meaning
    ]:
        assert candidates(before, after) == [(1, change)], before
        r = ko_lint.lint(after, seed, "pr", before=before)
        assert [i["candidate"] for i in r["warnings"] if i["kind"] == "meaning-marker"] == [1]
    assert not hasattr(ko_lint, "restore")


def test_candidates_are_the_pairs_whose_markers_changed():
    before = ("## 원인\n\n캐시 만료 시간이 짧은 것이 원인으로 추정됩니다. 운영 환경에서는 아직 검증하지 않았습니다.\n"
              "다음 주에 부하 시험을 진행할 예정입니다.\n")
    after = ("## 원인\n\n캐시 만료 시간이 짧은 것이 원인입니다. 운영 환경에서는 아직 검증하지 못했습니다.\n"
             "다음 주에 부하 시험을 할 예정입니다.\n")
    assert candidates(before, after) == [(3, "추정 1->0"), (3, "부정 1->0, 못 0->1")]  # not the light-verb fix


def test_rewrapped_lines_are_candidates_and_nothing_is_doubled(seed):
    # #12: re-wrapping moved 아직 to the next line. The pair is a candidate to judge, not a sentence to put back.
    before = "운영 환경에서는 아직\n검증하지 않았고 다음 주에 배포합니다.\n"
    after = "운영 환경에서는\n아직 검증하지 않았고 다음 주에 배포합니다.\n"
    assert candidates(before, after) == [(1, "아직 1->0"), (2, "아직 0->1")]
    r = ko_lint.lint(after, seed, "commit", before=before)
    assert sum(1 for i in r["warnings"] if i["kind"] == "meaning-marker") == 2


def test_unsure_pairs_are_candidates_too(seed):
    # merged sentences, a changed number: still a candidate, with what makes the pair less than one sentence
    groups = ko_lint.marker_groups(read("07_merge_negation", "input.txt"), read("07_merge_negation", "bad_output.txt"))
    assert [(g["why"], g["change"]) for g in groups] == [("merged", "부정 1->0"), ("", "부정 0->1")]
    [g] = ko_lint.marker_groups("10번 모듈은 점검하지 않았습니다.\n", "11번 모듈은 점검했습니다.\n")
    assert (g["why"], g["change"]) == ("unlike", "부정 1->0")
    r = ko_lint.lint("11번 모듈은 점검했습니다.\n", seed, "pr", before="10번 모듈은 점검하지 않았습니다.\n")
    [w] = [i for i in r["warnings"] if i["kind"] == "meaning-marker"]
    assert "too different to be sure it is the same sentence. Decide:" in w["message"]


def test_short_negation_an_counts_but_not_inside_other_words():
    assert [negations(s) for s in ("재현 안 됨.", "재현 안됨.", "안 했습니다.", "(안 됨)")] == [1, 1, 1, 1]
    assert [negations(s) for s in ("값이 안 나옵니다.", "화면이 안 뜸.", "창이 안 열리는 문제", "파일 안 열림.")] == [1, 1, 1, 1]
    assert [negations(s) for s in ("상자 안에서 찾았다.", "방안을 마련했다.", "안정적으로 동작한다.", "제안합니다.", "안내 문구")] == [0] * 5
    assert candidates("재현 안 됨.\n", "재현됨.\n") == [(1, "부정 1->0")]
    # the other 안 (inside) before a noun, and 1안, A안 (a proposal), are not negations
    inside = ("상자 안 물건을 꺼냈다.", "괄호 안 내용을 지운다.", "루프 안 변수는 매번 초기화한다.", "서버 안 쪽에 둔다.",
              "1안 채택 시 일정", "A안 검토 결과")
    assert [negations(s) for s in inside] == [0] * 6
    assert candidates("상자 안 물건을 꺼냈습니다.\n", "상자 속 물건을 꺼냈습니다.\n") == []


def test_glued_an_counts_before_every_form_of_doeda():
    # 됩, 된, 될 are syllables of their own, not 되 followed by something (#13)
    glued = ("재현이 안됩니다.", "안된 이유", "안될 때가 있다.", "안돼요.", "안되는 경우", "안됐습니다.", "안됨.")
    assert [negations(s) for s in glued] == [1] * 7
    assert candidates("재현이 안됩니다.\n", "재현됩니다.\n") == [(1, "부정 1->0")]


def test_eliminating_eopsaeda_is_not_a_negation():
    # 없애다 (remove) is a verb of its own, not 없다 (#17)
    removed = ("중복을 없애고", "없앤 코드", "없앨 예정", "호출을 없앴습니다.", "분기 없앰.", "검사를 없앱니다.")
    assert [negations(s) for s in removed] == [0] * 6
    assert [negations(s) for s in ("오류가 없습니다.", "파일이 없어졌다.")] == [1, 1]
    assert candidates("불필요한 호출을 없앴습니다.\n", "불필요한 호출을 지웠습니다.\n") == []
    assert candidates("오류가 없습니다.\n", "오류가 있습니다.\n") == [(1, "부정 1->0")]


def test_bulganeung_is_a_negation_of_ganeung():
    assert candidates("이 설정에서는 재시도가 가능합니다.\n", "이 설정에서는 재시도가 불가능합니다.\n") == [(1, "부정 0->1")]
    assert candidates("이 설정에서는 재시도가 불가능합니다.\n", "이 설정에서는 재시도할 수 없습니다.\n") == []


def test_rewording_inside_a_class_is_no_candidate():
    # 가능성 -> 수 있다, a noun 계획, a simile 듯이, one repeated 확인 fewer
    for before, after in [
        ("오류가 발생할 가능성이 있습니다.\n", "오류가 발생할 수 있습니다.\n"),
        ("배포 계획을 팀에 공유했습니다.\n", "배포 일정을 팀에 공유했습니다.\n"),
        ("물 흐르듯이 읽히도록 문장을 다듬었습니다.\n", "자연스럽게 읽히도록 문장을 다듬었습니다.\n"),
        ("로그를 확인하고 설정을 확인했습니다.\n", "로그와 설정을 확인했습니다.\n"),
        ("다음 주에 배포할 계획입니다.\n", "다음 주에 배포할 예정입니다.\n"),
    ]:
        assert candidates(before, after) == [], before


def test_everyday_words_are_candidates_when_they_disappear():
    # 확인 or 완료 said in another word is often fine, but the agent says so: it is still a candidate
    assert candidates("결과를 확인했습니다.\n", "결과를 점검했습니다.\n") == [(1, "확인 1->0")]
    assert candidates("어제 배포를 완료하였습니다.\n", "어제 배포를 마쳤습니다.\n") == [(1, "완료 1->0")]


def test_a_change_the_guards_forbid_is_a_candidate():
    for before, after, change in [
        ("캐시 설정이 원인으로 추정됩니다.\n", "캐시 설정이 원인으로 확인됩니다.\n", "추정 1->0, 확인 0->1"),  # guard-certainty
        ("이 경우 요청이 실패할 수 있습니다.\n", "이 경우 요청이 실패합니다.\n", "가능 1->0"),  # 가능 -> 단정
        ("다음 주에 설계를 검토할 예정입니다.\n", "다음 주에 설계를 검토했습니다.\n", "예정 1->0"),  # guard-status
        ("다음 주에 운영 환경에 배포할 계획입니다.\n", "다음 주에 운영 환경에 배포했습니다.\n", "예정 1->0"),
        ("로그에서 원인을 확인했습니다.\n", "로그에서 원인을 추정했습니다.\n", "추정 0->1, 확인 1->0"),
        ("어제 배포를 완료했습니다.\n", "어제 배포를 할 예정입니다.\n", "예정 0->1, 완료 1->0"),
    ]:
        assert candidates(before, after) == [(1, change)], before


def test_hedges_and_obligations_count_in_their_common_forms():
    for before, after, change in [
        ("로그 유실이 줄어들 것으로 예상됩니다.\n", "로그 유실이 줄어듭니다.\n", "추정 1->0"),
        ("이 방식이 더 적합하다고 판단됩니다.\n", "이 방식이 더 적합합니다.\n", "추정 1->0"),
        ("캐시 설정이 원인으로 보입니다.\n", "캐시 설정이 원인입니다.\n", "추정 1->0"),
        ("배포 전에 추가 검증이 필요합니다.\n", "배포 전에 추가로 검증했습니다.\n", "당위 1->0"),
        ("재시도하면 요청이 실패할 수도 있습니다.\n", "재시도하면 요청이 실패합니다.\n", "가능 1->0"),
    ]:
        assert candidates(before, after) == [(1, change)], before
    assert ko_lint.marker_change("예상 시간과 판단 기준을 적었습니다.", "시간과 기준을 적었습니다.") == ""  # nouns
    assert ko_lint.marker_change("필요한 경우에만 다시 시도합니다.", "그럴 때만 다시 시도합니다.") == ""  # a condition


def test_alignment_table_holds_only_the_band():
    n = 400
    b = [(i, 0, 0, "%d번 항목의 해당 값을 점검했습니다." % i) for i in range(n)]
    a = [(i, 0, 0, "%d번 항목의 이 값을 점검했습니다." % i) for i in range(n)]
    w = ko_lint.band(n, n)
    score, _ = ko_lint.align_table(b, a)
    assert w and sum(len(row) for row in score) <= (n + 1) * (2 * w + 1)  # not (n + 1) ** 2 cells
    assert [(len(x), len(y)) for x, y in ko_lint.align(b, a)] == [(1, 1)] * n


def test_short_and_templated_sentences_pair_one_to_one():
    # idf weighting would call these pairs unlike: the shared ending or template weighs almost nothing
    [g] = ko_lint.marker_groups("캐시를 비웠습니다.\n재현하지 않았습니다.\n", "캐시를 비웠습니다.\n재현했습니다.\n")
    assert (g["line"], g["why"]) == (2, "")
    before = ["%d번 모듈의 해당 설정 값을 점검했습니다." % i for i in range(60)]
    after = [s.replace("해당", "이") for s in before]
    before[10], after[10] = "10번 모듈의 해당 설정 값은 점검하지 않았습니다.", "10번 모듈의 이 설정 값을 점검했습니다."
    [g] = ko_lint.marker_groups("\n".join(before) + "\n", "\n".join(after) + "\n")
    assert (g["line"], g["why"], ko_lint._joined(g["b"])) == (11, "", before[10])


def test_a_long_run_of_changed_sentences_is_still_paired_one_by_one():
    before = ["%d번 모듈의 해당 설정 값을 점검했습니다." % i for i in range(120)]
    after = [s.replace("해당", "이") for s in before]
    before[10], after[10] = "10번 모듈의 해당 설정 값은 점검하지 않았습니다.", "10번 모듈의 이 설정 값을 점검했습니다."
    before[90], after[90] = "90번 모듈의 해당 설정 값을 점검했습니다.", "90번 모듈의 이 설정 값은 점검하지 않았습니다."
    groups = ko_lint.marker_groups("\n".join(before), "\n".join(after))
    assert [(g["line"], g["change"], g["why"]) for g in groups] == [(11, "부정 1->0", ""), (91, "부정 0->1", "")]


def repeated_list(n):
    """The list from #21: n lines alternating an item and a result line that repeats, and the correction
    that turns every 해당 into 그."""
    lines = []
    for i in range(1, n // 2 + 1):
        lines += ["- %d번 항목의 해당 설정을 점검함" % i, "  - 결과: 이상 없음"]
    before = "\n".join(lines) + "\n"
    return before, before.replace("해당", "그")


@pytest.mark.parametrize("n", [800, 3000])
def test_a_long_list_that_repeats_one_line_is_checked_in_seconds(seed, n):
    # #21: difflib took 105 s on 800 lines (the character comparison, under its 20000-character limit)
    # and 79 s on 3000 (the sentence alignment). Both are about a second now; the limit leaves room
    # for a slow machine and still catches a return to minutes.
    before, after = repeated_list(n)
    start = time.perf_counter()
    issues, stats = ko_lint.pair_checks(before, after, seed, "pr")
    assert time.perf_counter() - start < 10
    assert issues == []
    assert stats.get("change_rate") == (0.043 if n == 800 else None)  # over 20000 characters: not measured


def test_a_changed_copy_of_a_repeated_line_is_paired_in_place():
    # difflib matched the copies of '결과: 이상 없음' in order, so past the changed copy each original
    # paired with the next copy, and the lost negation came out as a dropped sentence with no line (#21)
    before, after = repeated_list(20)
    lines = after.splitlines()
    lines[11] = "  - 결과: 이상 있음"
    assert candidates(before, "\n".join(lines) + "\n") == [(12, "부정 1->0")]


def test_anchors_are_the_items_found_once_on_each_side():
    xs = ["머리", "반복", "가", "반복", "나", "반복", "꼬리"]
    ys = ["머리", "반복", "가'", "반복", "나", "반복", "반복", "꼬리"]
    found, changed = ko_lint.stretches(xs, ys)
    # the head (머리 반복) and tail (반복 꼬리), then 나 (once on each side), then the tail of the stretch
    # before 나; the extra 반복 is a stretch of its own, which align() pairs
    assert found == [(0, 0), (1, 1), (3, 3), (4, 4), (5, 6), (6, 7)]
    assert changed == [(2, 3, 2, 3), (5, 5, 5, 6)]


def test_of_two_swapped_items_the_lighter_one_moves():
    xs, ys = ["짧은 줄\n", "이 줄은 훨씬 더 긴 줄입니다\n"], ["이 줄은 훨씬 더 긴 줄입니다\n", "짧은 줄\n"]
    assert ko_lint.stretches(xs, ys)[0] == [(1, 0)]  # by characters the long line stays
    xs, ys = ["가", "나", "아주 긴 문장 하나"], ["아주 긴 문장 하나", "가", "나"]
    assert ko_lint.stretches(xs, ys, lambda s: 1)[0] == [(0, 1), (1, 2)]  # by count the two stay
    assert ko_lint.heaviest([(0, 2), (1, 0), (2, 1)], [5, 1, 1]) == [(0, 2)]
    assert ko_lint.heaviest([(0, 2), (1, 0), (2, 1)], [1, 1, 1]) == [(1, 0), (2, 1)]


def test_change_rate_of_a_short_text_is_the_character_ratio():
    before, after = read("07_merge_negation", "input.txt"), read("07_merge_negation", "bad_output.txt")
    old = 1 - difflib.SequenceMatcher(None, before, after, autojunk=False).ratio()
    assert ko_lint.change_rate(before, after) == pytest.approx(old)


def test_change_rate_of_a_long_text_compares_the_stretches_between_unchanged_lines():
    # over CHAR_MAX the text is compared stretch by stretch; on prose that comes out at the ratio of
    # the whole text, also where a stretch merges lines
    before = "\n".join(read(c, f) for c in sorted(os.listdir(GOLDEN))
                       for f in ("input.txt", "good_output.txt", "bad_output.txt") if os.path.exists(os.path.join(GOLDEN, c, f)))
    after = before.replace(read("07_merge_negation", "input.txt"), read("07_merge_negation", "bad_output.txt"), 1)
    after = after.replace("해당", "이").replace("하였습니다", "했습니다")
    assert len(before) * len(after) > ko_lint.CHAR_MAX
    old = 1 - difflib.SequenceMatcher(None, before, after, autojunk=False).ratio()
    assert ko_lint.change_rate(before, after) == pytest.approx(old, abs=0.005)


def test_split_pair_input():
    before, after = ko_lint.split_pair("원문\n<<<AFTER>>>\n교정본\n")
    assert (before, after) == ("원문\n", "교정본\n")
    assert ko_lint.split_pair("표시 없음")[0] is None


def test_register_of():
    assert ko_lint.register_of("로그를 확인했습니다. 원인은 캐시입니다.") == "합니다"
    assert ko_lint.register_of("- 로그 확인함\n- 원인 분석 중임") == "개조"
    assert ko_lint.register_of("로그를 확인했다. 원인은 캐시다.") == "다"
    assert ko_lint.register_of("확인했어요. 캐시 문제죠.") == "해요"
    assert ko_lint.sentence_register("추가 검토 필요") == ""  # a noun in 요 is not ~해요
    assert ko_lint.sentence_register("**확인했다**.") == "다"
    assert ko_lint.register_of("```\n주석이다.\n```\n- 로그 확인함\n> 고객 원문이다.\n") == "개조"  # code and quotes are not the author's


PLAIN_PR = ("## 변경 내용\n\nmerge 뒤 첫 실행에서 드러난 문제를 고친다. 지금 자동화는 멈춰 있고, 이 PR을 merge한 뒤 다시 켠다.\n\n"
            "- 재시도 간격을 1초에서 5초로 늘림\n- 추가 검토 필요\n- 실패 로그에 요청 ID를 남겼어요.\n\n> 고객 원문: 자동화가 멈췄다.\n")


def test_a_pr_moves_plain_sentences_to_hamnida_and_keeps_gaejosik(seed):
    r = ko_lint.lint(PLAIN_PR, seed, "pr")
    found = [(i["line"], i["register"], i["match"]) for i in r["warnings"] if i["kind"] == "register-target"]
    assert found == [(3, "다", "고친다"), (3, "다", "켠다"), (7, "해요", "남겼어요")]
    assert "register-mixed" not in kinds(r)
    assert "register-target" not in kinds(ko_lint.lint(PLAIN_PR, seed, "doc"))  # elsewhere the author's register stays
    d = kdb.build_show(seed, {}, "pr", [], {})
    assert kdb.register_line("합니다") in ko_lint.guide_lines(r, d, seed)


def test_the_pair_check_allows_only_the_document_types_register(seed):
    hamnida = PLAIN_PR.replace("고친다.", "고칩니다.").replace("켠다.", "켭니다.").replace("남겼어요.", "남겼습니다.")
    r = ko_lint.lint(hamnida, seed, "pr", before=PLAIN_PR)
    assert not kinds(r) & {"register-changed", "register-target"}, r["warnings"]
    r = ko_lint.lint(hamnida.replace("늘림", "늘렸습니다"), seed, "pr", before=PLAIN_PR)
    assert [i["message"][:20] for i in r["warnings"] if i["kind"] == "register-changed"] == ["개조식 (~함, ~음) sentences"[:20]]
    r = ko_lint.lint(hamnida, seed, "doc", before=PLAIN_PR)
    assert "register-changed" in kinds(r)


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
