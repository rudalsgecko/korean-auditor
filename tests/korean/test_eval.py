"""tests/eval: the cases are well formed and the grader scores corrections the way the cases say.
These run without the API; tests/eval/run.py is what calls the agent."""
import os
import sys

import pytest

import kdb

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "eval"))
import grade  # noqa: E402

CASES = grade.load_cases()


@pytest.fixture(scope="module")
def g():
    return grade.guidelines()


def by_name(part):
    return next(c for c in CASES if part in c["name"])


def test_there_are_cases_of_both_kinds():
    assert len(CASES) >= 10
    assert any(c["fix"] for c in CASES) and any(not c["fix"] for c in CASES)


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_case_is_well_formed(case, g):
    assert kdb.resolve_doctype(g, case["doctype"]), case["doctype"]
    assert case["stage"] in grade.STAGES
    assert case["note"]
    for frag in case["fix"] + case["keep"]:
        assert frag in case["input"], frag
    quote_marks = {m for pair in grade.ko_lint.QUOTE_PAIRS for m in pair}
    for keep in case["keep"]:
        assert not any(fix in keep for fix in case["fix"]), keep
        # quote-span lets a correction change the quote marks, so keep only the text inside them (#20)
        assert keep[0] not in quote_marks and keep[-1] not in quote_marks, keep


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_unchanged_text_keeps_everything_and_fixes_nothing(case, g):
    r = grade.grade(case, case["input"], g)
    assert all(c["ok"] for c in r["checks"] if c["check"] in ("pair", "keep"))
    assert r["pass"] == (not case["fix"])


def test_a_good_correction_passes(g):
    case = by_name("02_")
    corrected = case["input"].replace("해당 설정은", "이 값은").replace("변경이 가능합니다", "바꿀 수 있습니다")
    r = grade.grade(case, corrected, g)
    assert r["pass"], grade.failed(r)


def test_a_changed_token_fails_the_pair_check(g):
    case = by_name("02_")
    corrected = case["input"].replace("해당 설정은", "이 값은").replace("변경이 가능합니다", "바꿀 수 있습니다")
    r = grade.grade(case, corrected.replace("config/ci.yaml", "config/ci.yml"), g)
    assert not r["pass"]
    assert "pair: fact-mismatch" in grade.failed(r)


def test_a_dropped_keep_fragment_fails(g):
    case = by_name("08_")
    r = grade.grade(case, "이 LBA에서만 읽기 오류가 발생함.", g)
    assert grade.failed(r) == "keep: 해당 LBA에서만 읽기 오류가 발생함."


def test_changing_only_the_quote_marks_keeps_the_quoted_text(g):
    case = by_name("11_")
    corrected = (case["input"].replace('"해당 파일에 접근할 수 없습니다"', "“해당 파일에 접근할 수 없습니다”")
                 .replace("재부팅을 진행해도", "재부팅해도"))
    r = grade.grade(case, corrected, g)
    assert r["pass"], grade.failed(r)


def test_no_corrected_text_fails(g):
    r = grade.grade(by_name("07_"), "  \n", g)
    assert not r["pass"] and r["checks"][0]["check"] == "extract"


@pytest.mark.parametrize("output, expected", [
    ("점검 결과 (지침: 플러그인 abc, 문서 유형: pr)\n1. 2행 through: \"도입을 통해\" -> \"도입해\"\n\n교정본\n재시도를 도입해 줄였습니다.\n",
     "재시도를 도입해 줄였습니다."),
    ("점검 결과: 고칠 곳 없음\n\n캐시는 10초마다 갱신된다.\n", "캐시는 10초마다 갱신된다."),
    ("캐시는 10초마다 갱신된다.", "캐시는 10초마다 갱신된다."),
    ("점검 결과 ...\n\n교정본:\n```\n첫 줄\n둘째 줄\n```\n\n제보 후보: 1행 ... /korean-auditor:report 를 입력하세요.\n",
     "첫 줄\n둘째 줄"),
])
def test_extract_corrected(output, expected):
    assert grade.extract_corrected(output) == expected
