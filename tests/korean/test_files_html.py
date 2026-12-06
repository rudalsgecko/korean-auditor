"""Long texts: the pair check on two files, and turning an HTML page into checkable lines."""
import pytest

import html_text
import ko_lint

PAGE = """<!doctype html><html><head><title>제목은 가져오지 않음</title><style>p { color: red; } /* 스타일 속 한글 */</style></head>
<body>
<section><h2>도입 방향</h2>
<p class="intro">기존 호출 경로에 관측과 평가 계층을 <strong>추가</strong>합니다.<sup>1</sup></p>
<div class="box"><h3>비용의 원인</h3><p>모델 호출과 재시도를<br>작업별로 연결합니다. 설정은 <code>config/otel.yaml</code>에 둡니다.</p></div>
<ul><li>첫째 항목을 확인함</li><li>OK</li></ul>
<table><tr><th>구분</th><td>캐시 적중률을 주 단위로 봅니다</td><td>42%</td></tr></table>
<script>const label = "스크립트 속 한글 문장입니다";</script>
<svg><text>그림 속 글자입니다</text></svg>
<div>블록 태그 밖에 놓인 설명 문장입니다.</div>
</section></body></html>"""


def test_html_blocks_keep_line_and_heading():
    blocks = html_text.extract(PAGE)
    texts = [b["text"] for b in blocks]
    assert texts == ["도입 방향", "기존 호출 경로에 관측과 평가 계층을 추가합니다.", "비용의 원인",
                     "모델 호출과 재시도를 작업별로 연결합니다. 설정은 `config/otel.yaml`에 둡니다.", "첫째 항목을 확인함",
                     "캐시 적중률을 주 단위로 봅니다", "블록 태그 밖에 놓인 설명 문장입니다."]
    assert [b["id"] for b in blocks] == ["B%03d" % i for i in range(1, 8)]
    assert blocks[1]["line"] == 4 and blocks[3]["heading"] == "도입 방향 > 비용의 원인"
    assert blocks[0]["heading"] == "" and blocks[2]["heading"] == "도입 방향"  # a heading is not its own context


def test_html_text_is_one_marked_line_per_block():
    text = html_text.as_text(html_text.extract(PAGE))
    lines = [line for line in text.splitlines() if line.strip()]
    assert lines[0] == "## [B001] 도입 방향" and lines[2] == "### [B003] 비용의 원인"
    assert lines[4] == "- [B005] 첫째 항목을 확인함" and lines[6] == "[B007] 블록 태그 밖에 놓인 설명 문장입니다."
    assert len(lines) == 7 and "스크립트" not in text and "스타일" not in text and "그림 속" not in text


def test_comparison_report_sorts_lines_into_fixed_repeated_and_left(home):
    import audit_report
    before = ("## [B001] 도입 방향\n\n[B002] 관측·평가 계층을 추가하는 작업을 진행했습니다.\n\n- [B003] 비용·품질을 함께 봅니다\n"
              "- [B004] 실패하면 다시 시도하고, 그래도 실패하면 멈춥니다\n- [B005] 캐시는 10초마다 갱신된다\n")
    after = before.replace("관측·평가 계층을 추가하는 작업을 진행했습니다", "관측과 평가 계층을 추가했습니다").replace("비용·품질", "비용과 품질")
    audit_report.BULK_MIN = 2
    page, stats = audit_report.build(before, after, title="시험")
    assert (stats["lines"], stats["changed"], stats["bulk"], stats["untouched"]) == (5, 1, 1, 1)
    assert dict(stats["by_symptom"]) == {"가운뎃점": 2, "light-verb": 1}
    assert stats["missing"] == [] and stats["pair"] == [] and stats["after_errors"] == 0
    assert "<del>" in page and "<ins>" in page and "<mark>하고</mark>" in page  # the comma candidate is left and shown
    page2, stats2 = audit_report.build(before, before)
    assert (stats2["changed"], stats2["bulk"]) == (0, 0) and stats2["untouched"] == 3


def corrected(changes):
    """The page's text with some lines replaced: {id: new text}."""
    blocks = html_text.extract(PAGE)
    return "\n".join("[%s] %s" % (b["id"], changes.get(b["id"], b["text"])) for b in blocks) + "\n"


def test_corrections_go_back_into_the_page_without_touching_markup():
    import re
    import html_apply
    after = corrected({"B002": "기존 호출 경로에 관측, 평가 계층을 도입합니다.",
                       "B004": "모델 호출과 재시도를 작업별로 잇습니다. 설정은 `config/otel.yaml`에 둡니다.",
                       "B006": "캐시 적중률은 주 단위로 봅니다"})
    out, report = html_apply.apply(PAGE, after)
    assert (report["changed"], report["failed"], report["mismatch"]) == (3, [], [])
    assert "관측, 평가 계층을 <strong>도입</strong>합니다.<sup>1</sup>" in out  # the change stays inside <strong>
    assert "재시도를<br>작업별로 잇습니다. 설정은 <code>config/otel.yaml</code>에" in out
    assert re.findall(r"<[^>]+>", out) == re.findall(r"<[^>]+>", PAGE)  # every tag as it was
    assert "스크립트 속 한글 문장입니다" in out and "그림 속 글자입니다" in out
    assert [b["text"] for b in html_text.extract(out)][1] == "기존 호출 경로에 관측, 평가 계층을 도입합니다."


def test_a_change_to_text_the_extractor_made_up_is_refused():
    import html_apply
    out, report = html_apply.apply(PAGE, corrected({"B004": "모델 호출과 재시도를작업별로 연결합니다. 설정은 `config/otel.yaml`에 둡니다."}))
    assert [f["id"] for f in report["failed"]] == ["B004"] and "<br>" in report["failed"][0]["why"]
    assert out == PAGE  # nothing applied for that block


def test_entities_and_escaping_survive():
    import html_apply
    page = "<body><p>비용 &amp; 품질을 함께&nbsp;봅니다 &lt;초안&gt;</p></body>"
    block = html_text.extract(page)[0]
    assert block["text"] == "비용 & 품질을 함께 봅니다 <초안>"
    out, report = html_apply.apply(page, "[B001] 비용과 품질을 함께 봅니다 <초안 2>\n")
    assert not report["failed"] and not report["mismatch"]
    assert out == "<body><p>비용과 품질을 함께&nbsp;봅니다 &lt;초안 2&gt;</p></body>"


def test_corrections_are_carried_over_to_a_text_that_changed_meanwhile(tmp_path):
    import rebase_lines
    before = [("B001", "6주 실행 계획", "## "), ("B002", "관측·평가 계층을 6주 동안 구축합니다.", ""),
              ("B003", "첫 2주를 검증에 사용합니다.", ""), ("B004", "비용·품질을 봅니다", "- "), ("B005", "끝 문장입니다.", "")]
    after = [("B001", "6주 실행 계획", "## "), ("B002", "관측과 평가 계층을 6주 동안 구축합니다.", ""),
             ("B003", "첫 2주는 검증에 씁니다.", ""), ("B004", "비용과 품질을 봅니다", "- "), ("B005", "끝 문장입니다.", "")]
    now = [("B001", "3주 실행 계획", "## "), ("B002", "관측·평가 계층을 3주 동안 구축합니다.", ""),
           ("B003", "첫 주는 계측만 봅니다.", ""), ("B004", "새로 넣은 문장·항목입니다.", ""), ("B005", "비용·품질을 봅니다", "- "),
           ("B006", "끝 문장입니다.", "")]
    lines, stats, todo = rebase_lines.rebase(before, after, now)
    text = {i: t for i, t, _ in lines}
    assert text["B001"] == "3주 실행 계획"                               # the newer wording stays
    assert text["B002"] == "관측과 평가 계층을 3주 동안 구축합니다."      # correction replayed next to the new number
    assert text["B005"] == "비용과 품질을 봅니다" and text["B006"] == "끝 문장입니다."  # carried, identifiers shifted
    assert set(todo) == {"B003", "B004"} and text["B004"] == "새로 넣은 문장·항목입니다."  # rewritten or new: audit again
    assert (stats["todo"], stats["replayed"], stats["carried"], stats["same"], stats["already"]) == (2, 1, 1, 2, 0)
    assert rebase_lines.transplant("첫 2주를 씁니다", "첫 3주를 씁니다", "첫 2주는 씁니다") == "첫 3주는 씁니다"
    assert rebase_lines.transplant("첫 2주를 씁니다", "첫 주만 봅니다", "첫 2주는 씁니다") is None


def test_a_correction_already_in_the_line_is_not_applied_twice():
    import rebase_lines
    # 2026-12-05: '이는' -> '이 수치는' was already in the page; replaying it gave '이 수치 수치는'
    base, fixed = "이는 공개 벤치마크 결과입니다.", "이 수치는 공개 벤치마크 결과입니다."
    assert rebase_lines.transplant(base, fixed, fixed) == fixed
    # the same insertion on both sides, and an unrelated edit on the page side
    assert rebase_lines.transplant("이는 공개 결과이며 2025년 기준입니다.", "이 수치는 공개 결과이며 2026년 기준입니다.",
                                   "이 수치는 공개 결과이며 2025년 기준입니다.") == "이 수치는 공개 결과이며 2026년 기준입니다."
    # different insertions at the same place: the order is unknown, so the line is audited again
    assert rebase_lines.transplant("캐시를 늘렸습니다", "캐시를 크게 늘렸습니다", "캐시를 두 배로 늘렸습니다") is None
    # a deletion next to an insertion on the other side
    assert rebase_lines.transplant("관측·평가 계층", "관측·평가 계층을", "관측과 평가 계층") == "관측과 평가 계층을"


def test_lines_that_already_read_as_corrected_are_left_alone():
    import rebase_lines
    before = [("B001", "관측·평가를 봅니다", ""), ("B002", "이는 공개 결과입니다.", ""), ("B003", "그대로인 문장입니다.", "")]
    after = [("B001", "관측과 평가를 봅니다", ""), ("B002", "이 수치는 공개 결과입니다.", ""), ("B003", "그대로인 문장입니다.", "")]
    lines, stats, todo = rebase_lines.rebase(before, after, after)  # the corrections were applied already
    assert [t for _, t, _ in lines] == [t for _, t, _ in after]
    assert (stats["already"], stats["same"], stats["replayed"], stats["todo"]) == (2, 1, 0, 0) and todo == []


def run_lint(args, capsys):
    with pytest.raises(SystemExit) as e:
        ko_lint.main(args)
    return e.value.code, capsys.readouterr().out


def test_pair_check_on_two_files(home, tmp_path, capsys):
    before = tmp_path / "before.md"
    after = tmp_path / "after.md"
    before.write_text("[B001] `retry_count`가 3을 넘으면 검증을 진행하지 않습니다.\n", encoding="utf-8")
    after.write_text("[B001] `retry_count`가 3을 넘으면 검증하지 않습니다.\n", encoding="utf-8")
    code, out = run_lint([str(after), "--before", str(before), "--doctype", "doc"], capsys)
    assert code == 0 and "fact-mismatch" not in out and "meaning-marker" not in out
    after.write_text("[B002] `retryCount`가 5를 넘으면 검증합니다.\n", encoding="utf-8")
    code, out = run_lint([str(after), "--before", str(before), "--doctype", "doc"], capsys)
    assert code == 1 and "fact-mismatch" in out and "code-span" in out and "meaning-marker" in out


ORIGINAL = "[B001] 캐시 만료 시간이 짧은 것이 원인으로 추정됩니다.\n[B002] 다음 주에 부하 시험을 진행할 예정입니다.\n"
CORRECTED = "[B001] 캐시 만료 시간이 짧은 것이 원인입니다.\n[B002] 다음 주에 부하 시험을 할 예정입니다.\n"
RESTORED = "[B001] 캐시 만료 시간이 짧은 것이 원인으로 추정됩니다.\n[B002] 다음 주에 부하 시험을 할 예정입니다.\n"


def test_restore_rewrites_the_corrected_file_and_checks_the_result(home, tmp_path, capsys):
    before, after = tmp_path / "before.md", tmp_path / "after.md"
    before.write_text(ORIGINAL, encoding="utf-8")
    after.write_text(CORRECTED, encoding="utf-8")
    code, out = run_lint([str(after), "--before", str(before), "--doctype", "doc", "--restore-to", str(after)], capsys)
    assert code == 0 and "[restored] meaning-marker (line 1): 추정 1->0" in out and "[warn] meaning-marker" not in out
    assert after.read_text(encoding="utf-8") == RESTORED
    code, out = run_lint([str(after), "--before", str(before), "--doctype", "doc", "--restore-to", str(after)], capsys)
    assert "restore: no sentence to put back" in out and after.read_text(encoding="utf-8") == RESTORED


def test_restore_keeps_the_line_endings_and_bom_of_the_file(home, tmp_path, capsys):
    before, after = tmp_path / "before.md", tmp_path / "after.md"
    bom = b"\xef\xbb\xbf"
    before.write_bytes(bom + ORIGINAL.replace("\n", "\r\n").encode("utf-8"))
    after.write_bytes(bom + CORRECTED.replace("\n", "\r\n").encode("utf-8"))
    run_lint([str(after), "--before", str(before), "--doctype", "doc", "--restore-to", str(after)], capsys)
    assert after.read_bytes() == bom + RESTORED.replace("\n", "\r\n").encode("utf-8")


def test_restore_keeps_mixed_line_endings_line_by_line(home, tmp_path, capsys):
    before, after = tmp_path / "before.md", tmp_path / "after.md"

    def mixed(text):  # CRLF after the first line, LF after the second
        first, second = text.splitlines()
        return (first + "\r\n" + second + "\n").encode("utf-8")
    before.write_bytes(mixed(ORIGINAL))
    after.write_bytes(mixed(CORRECTED))
    run_lint([str(after), "--before", str(before), "--doctype", "doc", "--restore-to", str(after)], capsys)
    assert after.read_bytes() == mixed(RESTORED)


def test_restore_to_another_path_always_writes_the_text(home, tmp_path, capsys):
    before, after, other = tmp_path / "before.md", tmp_path / "after.md", tmp_path / "out.md"
    before.write_text(ORIGINAL, encoding="utf-8")
    after.write_bytes(b"\xef\xbb\xbf" + RESTORED.replace("\n", "\r\n").encode("utf-8"))  # nothing to put back
    code, out = run_lint([str(after), "--before", str(before), "--doctype", "doc", "--restore-to", str(other)], capsys)
    assert code == 0 and "no sentence to put back; the corrected text was written to" in out
    assert other.read_bytes() == after.read_bytes()


def test_restore_from_crlf_input_prints_no_carriage_return(home, monkeypatch, capsys):
    import io
    import sys
    data = (ORIGINAL + ko_lint.PAIR_MARK + "\n" + CORRECTED).replace("\n", "\r\n")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data.encode("utf-8")), encoding="utf-8"))
    code, out = run_lint(["-", "--pair", "--restore", "--doctype", "doc"], capsys)
    assert "\r" not in out and out.split(ko_lint.RESTORE_MARK + "\n", 1)[1] == RESTORED


def test_restore_prints_the_restored_text_after_a_marker(home, tmp_path, monkeypatch, capsys):
    import io
    import sys
    data = ORIGINAL + ko_lint.PAIR_MARK + "\n" + CORRECTED
    for args in (["-", "--pair", "--restore", "--doctype", "doc"], ["--pair", "--restore", "-", "--doctype", "doc"]):
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data.encode("utf-8")), encoding="utf-8"))
        code, out = run_lint(args, capsys)  # --restore takes no value, so '-' after it is still the input
        assert code == 0 and out.split(ko_lint.RESTORE_MARK + "\n", 1)[1] == RESTORED
    alone = tmp_path / "alone.md"
    alone.write_text(CORRECTED, encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        ko_lint.main([str(alone), "--restore"])
    assert "--restore needs --pair or --before" in str(e.value.code)
