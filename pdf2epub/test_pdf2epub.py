from pdf2epub import (
    ARTIFACT_LINKS,
    SEARCH_WINDOW,
    drop_trailing_sections,
    extract_code_runs,
    fix_headings,
    indent_runs,
    replace_code,
)


def span(text, x, font="CourierNewPSMT", idx=0):
    return {"text": text, "bbox": [x, 0, x + 7.5, 10], "font": {"name": font}, "char_start_idx": idx}


def mono_line(text, x):
    return {"spans": [span(c, x + 7.5 * i, idx=i) for i, c in enumerate(text)], "bbox": [x, 0, 0, 0]}


def prose_line(text):
    return {"spans": [span(text, 78, font="ArialMT")], "bbox": [78, 0, 0, 0]}


def test_code_runs_keep_indentation_and_split_on_prose():
    page = {"blocks": [{"lines": [
        mono_line("if a < b:", 77), mono_line("print(a)", 107),
        prose_line("Some prose between examples."),
        mono_line("x = 1", 77),
    ]}]}
    runs, pitches = extract_code_runs([page])
    assert indent_runs(runs, sorted(pitches)[0]) == ["if a < b:\n    print(a)", "x = 1"]


def test_code_run_continues_across_pages():
    pages = [{"blocks": [{"lines": [mono_line("while x:", 77)]}]},
             {"blocks": [{"lines": [mono_line("x -= 1", 107)]}]}]
    runs, _ = extract_code_runs(pages)
    assert len(runs) == 1


def test_flattened_code_becomes_fenced_block():
    md = "Here:\n\n**if** a < b: print('yes')\n\nAfter."
    out, missed = replace_code(md, ["if a < b:\n    print('yes')"], "python")
    assert "```python\nif a < b:\n    print('yes')\n```" in out
    assert "After." in out and not missed


def test_page_anchor_inside_code_is_kept_before_block():
    md = 'x = 1 y = 2\n\n<span id="page-5-0"></span>z = 3\n\nText.'
    out, missed = replace_code(md, ["x = 1\ny = 2\nz = 3"])
    assert not missed
    assert out.index('<span id="page-5-0"></span>') < out.index("```")


def test_escaped_dollar_and_fake_heading_match():
    md = "m = re.match('(.*)\\$', s) **if** m:\n\n#### **pass**\n\nEnd."
    out, missed = replace_code(md, ["m = re.match('(.*)$', s)\nif m:\n    pass"])
    assert not missed and "####" not in out


def test_match_too_far_ahead_is_not_used():
    code = "unique_call(1, 2, 3)"
    md = "filler " * (SEARCH_WINDOW // 3) + code
    _, missed = replace_code(md, [code])
    assert missed == [code]


def test_short_snippet_inside_prose_is_not_replaced():
    md = "Set x = 42 in the loop.\n\nx = 42\n"
    out, missed = replace_code(md, ["x = 42"])
    assert out.startswith("Set x = 42 in the loop.") and "```\nx = 42\n```" in out and not missed


def test_headings_follow_bookmarks_and_others_become_text():
    md = "# **1. Basics**\n\n1.1 Running\n\n### Operation Description\n\n```\n# comment\n```"
    out, matched = fix_headings(md, [(0, "1. Basics"), (1, "1.1 Running")])
    assert out.split("\n") == ["# 1. Basics", "", "## 1.1 Running", "", "Operation Description", "",
                               "```", "# comment", "```"]
    assert matched == 2


def test_escaped_heading_matches_bookmark_and_stays_escaped():
    out, matched = fix_headings("## **3.6 Assertions and \\_\\_debug\\_\\_**", [(1, "3.6 Assertions and __debug__")])
    assert out == "## 3.6 Assertions and \\_\\_debug\\_\\_" and matched == 1


def test_headings_without_bookmarks_use_section_numbers():
    md = "# **2. Data**\n\n# 2.1 Types\n\n## 2.1.3 Ints\n\n#### Table header\n\n# Index"
    out, _ = fix_headings(md, [])
    assert out.split("\n")[::2] == ["# 2. Data", "## 2.1 Types", "### 2.1.3 Ints", "Table header", "# Index"]


def test_ebook_artifacts_are_removed():
    md = "## [Click here to view code image](file:///x.xhtml#a)\n\ncode\n\n# **Code Snippets**\n\njunk"
    md = drop_trailing_sections(ARTIFACT_LINKS.sub("", md))
    assert "Click here" not in md and "junk" not in md and "code" in md
