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
    assert ko_lint.marker_diff(before, after) == ""  # the totals are the same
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


def test_marker_warning_shows_both_sentences_and_what_to_do(seed):
    r = ko_lint.lint("운영 환경에서는 검증했습니다.\n", seed, "pr", before="운영 환경에서는 검증하지 않았습니다.\n")
    [w] = [i for i in r["warnings"] if i["kind"] == "meaning-marker"]
    assert w["line"] == 1 and "Put the original sentence back" in w["message"]
    assert "original:  운영 환경에서는 검증하지 않았습니다." in w["message"]
    assert "corrected: 운영 환경에서는 검증했습니다." in w["message"]


def test_a_dropped_sentence_with_a_marker_is_reported(seed):
    before = "캐시를 고쳤습니다. 운영 환경에서는 아직 검증하지 않았습니다.\n"
    r = ko_lint.lint("캐시를 고쳤습니다.\n", seed, "pr", before=before)
    [w] = [i for i in r["warnings"] if i["kind"] == "meaning-marker"]
    assert "gone from the correction" in w["message"]


# ----------------------------------------------------------------- restore

def test_restore_puts_back_only_sentences_that_lost_a_marker():
    before = ("## 원인\n\n캐시 만료 시간이 짧은 것이 원인으로 추정됩니다. 운영 환경에서는 아직 검증하지 않았습니다.\n"
              "다음 주에 부하 시험을 진행할 예정입니다.\n")
    after = ("## 원인\n\n캐시 만료 시간이 짧은 것이 원인입니다. 운영 환경에서는 아직 검증하지 못했습니다.\n"
             "다음 주에 부하 시험을 할 예정입니다.\n")
    text, items = ko_lint.restore(before, after)
    assert text == before.replace("진행할", "할")  # the light-verb fix stays
    assert [(i["line"], i["original"]) for i in items] == [
        (3, "캐시 만료 시간이 짧은 것이 원인으로 추정됩니다."), (3, "운영 환경에서는 아직 검증하지 않았습니다.")]


def test_restore_leaves_what_it_cannot_be_sure_of():
    # one 확인 fewer is not a loss
    assert ko_lint.restore("로그를 확인하고 설정을 확인했습니다.\n", "로그와 설정을 확인했습니다.\n")[1] == []
    # merged sentences are only reported
    assert ko_lint.restore(read("07_merge_negation", "input.txt"), read("07_merge_negation", "bad_output.txt"))[1] == []


def test_short_negation_an_counts_but_not_inside_other_words():
    count = lambda s: ko_lint.meaning_markers(s)["부정(안, 않, 없, 아니)"]  # noqa: E731
    assert [count(s) for s in ("재현 안 됨.", "재현 안됨.", "안 했습니다.", "(안 됨)")] == [1, 1, 1, 1]
    assert [count(s) for s in ("값이 안 나옵니다.", "화면이 안 뜸.", "창이 안 열리는 문제", "파일 안 열림.")] == [1, 1, 1, 1]
    assert [count(s) for s in ("상자 안에서 찾았다.", "방안을 마련했다.", "안정적으로 동작한다.", "제안합니다.", "안내 문구")] == [0] * 5
    text, items = ko_lint.restore("재현 안 됨.\n", "재현됨.\n")
    assert text == "재현 안 됨.\n" and len(items) == 1
    # the other 안 (inside) before a noun, and 1안, A안 (a proposal), are not negations
    inside = ("상자 안 물건을 꺼냈다.", "괄호 안 내용을 지운다.", "루프 안 변수는 매번 초기화한다.", "서버 안 쪽에 둔다.",
              "1안 채택 시 일정", "A안 검토 결과")
    assert [count(s) for s in inside] == [0] * 6
    assert ko_lint.restore("상자 안 물건을 꺼냈습니다.\n", "상자 속 물건을 꺼냈습니다.\n")[1] == []


def test_glued_an_counts_before_every_form_of_doeda():
    # 됩, 된, 될 are syllables of their own, not 되 followed by something (#13)
    count = lambda s: ko_lint.meaning_markers(s)["부정(안, 않, 없, 아니)"]  # noqa: E731
    glued = ("재현이 안됩니다.", "안된 이유", "안될 때가 있다.", "안돼요.", "안되는 경우", "안됐습니다.", "안됨.")
    assert [count(s) for s in glued] == [1] * 7
    text, items = ko_lint.restore("재현이 안됩니다.\n", "재현됩니다.\n")
    assert text == "재현이 안됩니다.\n" and len(items) == 1


def test_eliminating_eopsaeda_is_not_a_negation():
    # 없애다 (remove) is a verb of its own, not 없다 (#17)
    count = lambda s: ko_lint.meaning_markers(s)["부정(안, 않, 없, 아니)"]  # noqa: E731
    removed = ("중복을 없애고", "없앤 코드", "없앨 예정", "호출을 없앴습니다.", "분기 없앰.", "검사를 없앱니다.")
    assert [count(s) for s in removed] == [0] * 6
    assert [count(s) for s in ("오류가 없습니다.", "파일이 없어졌다.")] == [1, 1]
    after = "불필요한 호출을 지웠습니다.\n"
    assert ko_lint.restore("불필요한 호출을 없앴습니다.\n", after) == (after, [])
    text, items = ko_lint.restore("오류가 없습니다.\n", "오류가 있습니다.\n")
    assert text == "오류가 없습니다.\n" and len(items) == 1


def test_rewording_an_everyday_marker_word_does_not_put_the_sentence_back(seed):
    # 확인 or 완료 alone, 가능성 -> 수 있다, a noun 계획, a simile 듯이: the other fixes in the sentence stay
    for before, after in [
        ("결과를 확인했고 표현이 어색합니다 하였다.\n", "결과를 점검했고 표현이 어색합니다 했다.\n"),
        ("어제 배포를 완료하였습니다.\n", "어제 배포를 마쳤습니다.\n"),
        ("오류가 발생할 가능성이 있습니다.\n", "오류가 발생할 수 있습니다.\n"),
        ("배포 계획을 팀에 공유했습니다.\n", "배포 일정을 팀에 공유했습니다.\n"),
        ("물 흐르듯이 읽히도록 문장을 다듬었습니다.\n", "자연스럽게 읽히도록 문장을 다듬었습니다.\n"),
    ]:
        assert ko_lint.restore(before, after) == (after, []), before
    r = ko_lint.lint("결과를 점검했고 표현이 어색합니다 했다.\n", seed, "pr", before="결과를 확인했고 표현이 어색합니다 하였다.\n")
    [w] = [i for i in r["warnings"] if i["kind"] == "meaning-marker"]  # still reported, for the agent to judge
    assert "확인 1->0" in w["message"] and "Make sure the meaning stayed the same" in w["message"]


def test_a_change_the_guards_forbid_puts_the_sentence_back():
    for before, after in [
        ("캐시 설정이 원인으로 추정됩니다.\n", "캐시 설정이 원인으로 확인됩니다.\n"),  # guard-certainty: 추정 -> 확인
        ("이 경우 요청이 실패할 수 있습니다.\n", "이 경우 요청이 실패합니다.\n"),  # guard-certainty: 가능 -> 단정
        ("다음 주에 설계를 검토할 예정입니다.\n", "다음 주에 설계를 검토했습니다.\n"),  # guard-status: 예정 -> done
        ("다음 주에 운영 환경에 배포할 계획입니다.\n", "다음 주에 운영 환경에 배포했습니다.\n"),
        ("로그에서 원인을 확인했습니다.\n", "로그에서 원인을 추정했습니다.\n"),  # the other way: 확인 -> 추정
        ("어제 배포를 완료했습니다.\n", "어제 배포를 할 예정입니다.\n"),  # 완료 -> 예정
    ]:
        assert ko_lint.restore(before, after)[0] == before, before


def test_hedges_and_obligations_count_in_their_common_forms():
    for before, after in [
        ("로그 유실이 줄어들 것으로 예상됩니다.\n", "로그 유실이 줄어듭니다.\n"),
        ("이 방식이 더 적합하다고 판단됩니다.\n", "이 방식이 더 적합합니다.\n"),
        ("캐시 설정이 원인으로 보입니다.\n", "캐시 설정이 원인입니다.\n"),
        ("배포 전에 추가 검증이 필요합니다.\n", "배포 전에 추가로 검증했습니다.\n"),
        ("재시도하면 요청이 실패할 수도 있습니다.\n", "재시도하면 요청이 실패합니다.\n"),
    ]:
        assert ko_lint.restore(before, after)[0] == before, before
    assert ko_lint.marker_diff("예상 시간과 판단 기준을 적었습니다.", "시간과 기준을 적었습니다.") == ""  # nouns
    assert ko_lint.marker_diff("필요한 경우에만 다시 시도합니다.", "그럴 때만 다시 시도합니다.") == ""  # a condition


def test_alignment_table_holds_only_the_band():
    n = 400
    b = [(i, 0, 0, "%d번 항목의 해당 값을 점검했습니다." % i) for i in range(n)]
    a = [(i, 0, 0, "%d번 항목의 이 값을 점검했습니다." % i) for i in range(n)]
    w = ko_lint.band(n, n)
    score, _ = ko_lint.align_table(b, a)
    assert w and sum(len(row) for row in score) <= (n + 1) * (2 * w + 1)  # not (n + 1) ** 2 cells
    assert [(len(x), len(y)) for x, y in ko_lint.align(b, a)] == [(1, 1)] * n


def test_restore_short_and_templated_sentences():
    # idf weighting would call these pairs unlike: the shared ending or template weighs almost nothing
    text, items = ko_lint.restore("캐시를 비웠습니다.\n재현하지 않았습니다.\n", "캐시를 비웠습니다.\n재현했습니다.\n")
    assert text == "캐시를 비웠습니다.\n재현하지 않았습니다.\n" and len(items) == 1
    before = ["%d번 모듈의 해당 설정 값을 점검했습니다." % i for i in range(60)]
    after = [s.replace("해당", "이") for s in before]
    before[10], after[10] = "10번 모듈의 해당 설정 값은 점검하지 않았습니다.", "10번 모듈의 이 설정 값을 점검했습니다."
    text, items = ko_lint.restore("\n".join(before) + "\n", "\n".join(after) + "\n")
    assert [i["original"] for i in items] == [before[10]]
    # a different number means a different sentence, or a changed fact: report, do not restore
    assert ko_lint.restore("10번 모듈은 점검하지 않았습니다.\n", "11번 모듈은 점검했습니다.\n")[1] == []


def test_a_long_run_of_changed_sentences_is_still_paired_one_by_one():
    before = ["%d번 모듈의 해당 설정 값을 점검했습니다." % i for i in range(120)]
    after = [s.replace("해당", "이") for s in before]
    before[10], after[10] = "10번 모듈의 해당 설정 값은 점검하지 않았습니다.", "10번 모듈의 이 설정 값을 점검했습니다."
    before[90], after[90] = "90번 모듈의 해당 설정 값을 점검했습니다.", "90번 모듈의 이 설정 값은 점검하지 않았습니다."
    groups = ko_lint.marker_groups("\n".join(before), "\n".join(after))
    assert [(g["line"], g["sure"]) for g in groups] == [(11, True), (91, False)]  # the loss is restored, the gain reported


def test_restore_keeps_the_layout_of_the_correction():
    before = "- 1차 시험은 통과하지 못했습니다.\n- 2차 시험은 다음 주에 진행할 예정입니다.\n"
    after = "- 1차 시험은 통과했습니다.\n- 2차 시험은 다음 주에 할 예정입니다.\n"
    text, items = ko_lint.restore(before, after)
    assert text == "- 1차 시험은 통과하지 못했습니다.\n- 2차 시험은 다음 주에 할 예정입니다.\n" and len(items) == 1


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
