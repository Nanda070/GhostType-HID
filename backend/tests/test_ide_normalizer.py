"""Comprehensive unit and round-trip tests for ide_normalizer.py."""

from __future__ import annotations

import pytest

from app.ide_normalizer import detect_indent, normalize, sanitize_ascii
from app.protocol import MOD_SHIFT, count_units
from editor_model import EditorModel, canon_cols


def test_empty_string_ide():
    res = normalize("", mode="ide")
    assert res.ops == []
    assert res.total_units == 0
    assert res.indent_style == "none"
    assert res.normalized_text == ""
    assert res.dropped_chars == 0


def test_single_line_ide():
    res = normalize("print('hello')", mode="ide")
    assert res.ops == [{"c": "type_text", "v": "print('hello')"}]
    assert res.total_units == len("print('hello')")
    assert res.indent_style == "none"


def test_python_function_4_spaces():
    code = "def add(a, b):\n    return a + b\n"
    res = normalize(code, mode="ide")
    assert res.indent_style == "spaces"
    assert res.indent_unit == 4
    assert res.ops == [
        {"c": "type_text", "v": "def add(a, b):"},
        {"c": "key_press", "k": "ENTER", "m": 0, "n": 1},
        {"c": "type_text", "v": "    return a + b"},
    ]


def test_dedent_single_level_emits_shift_tab():
    code = "if x:\n    a()\nb()"
    res = normalize(code, mode="ide")
    assert {"c": "key_press", "k": "TAB", "m": MOD_SHIFT, "n": 1} in res.ops


def test_dedent_three_levels_merges_n_3():
    code = (
        "def f():\n"
        "    if a:\n"
        "        for i in r:\n"
        "            work(i)\n"
        "done()"
    )
    res = normalize(code, mode="ide")
    assert {"c": "key_press", "k": "TAB", "m": MOD_SHIFT, "n": 3} in res.ops


def test_detect_2_space_indent():
    code = "function f() {\n  if (ok) {\n    return 1;\n  }\n}"
    res = normalize(code, mode="ide")
    assert res.indent_style == "spaces"
    assert res.indent_unit == 2


def test_tabs_emit_tab_and_shift_tab():
    code = "func main() {\n\tif ok {\n\t\tfmt.Println(1)\n\t}\n}"
    res = normalize(code, mode="ide")
    assert res.indent_style == "tabs"
    assert res.indent_unit == 4
    assert {"c": "key_press", "k": "TAB", "m": 0, "n": 1} in res.ops
    assert {"c": "key_press", "k": "TAB", "m": MOD_SHIFT, "n": 1} in res.ops


def test_blank_line_inside_block_merges_enter_no_extra_indent():
    code = "def f():\n    x = 1\n\n    return x"
    res = normalize(code, mode="ide")
    assert res.ops == [
        {"c": "type_text", "v": "def f():"},
        {"c": "key_press", "k": "ENTER", "m": 0, "n": 1},
        {"c": "type_text", "v": "    x = 1"},
        {"c": "key_press", "k": "ENTER", "m": 0, "n": 2},
        {"c": "type_text", "v": "return x"},
    ]


def test_blank_line_before_dedent():
    code = "def f():\n    x = 1\n\ny = 2"
    res = normalize(code, mode="ide")
    model = EditorModel(auto_indent=True, use_tabs=False, tab_size=4)
    model.apply(res.ops)
    assert model.text == res.normalized_text


def test_crlf_line_endings():
    code = "a = 1\r\nb = 2\r\n"
    res = normalize(code, mode="ide")
    assert "\r" not in res.normalized_text
    assert res.normalized_text == "a = 1\nb = 2"


def test_trailing_whitespace_stripped_in_ide():
    code = "a = 1   \n    b = 2\t  \n"
    res = normalize(code, mode="ide")
    assert res.normalized_text == "a = 1\n    b = 2"


def test_leading_and_trailing_blank_lines_removed():
    code = "\n\n   \nx = 1\n\t\n\n"
    res = normalize(code, mode="ide")
    assert res.normalized_text == "x = 1"


def test_common_leading_indent_dedented():
    code = "        def f():\n            return 1\n"
    res = normalize(code, mode="ide")
    assert res.normalized_text == "def f():\n    return 1"


def test_odd_indent_3_spaces_fallback_to_4():
    code = "def f():\n   return 1\n"
    res = normalize(code, mode="ide")
    assert res.indent_style == "spaces"
    assert res.indent_unit == 4
    model = EditorModel(auto_indent=True, use_tabs=False, tab_size=4)
    model.apply(res.ops)
    assert model.text == res.normalized_text


def test_mixed_tabs_and_spaces():
    code = "def f():\n\tif a:\n    \treturn 1\nend()"
    res = normalize(code, mode="ide")
    model = EditorModel(
        auto_indent=True,
        use_tabs=res.indent_style == "tabs",
        tab_size=res.indent_unit,
    )
    model.apply(res.ops)
    assert canon_cols(model.text) == canon_cols(res.normalized_text)


def test_whitespace_only_lines():
    code = "   \n\t\t\n   "
    res = normalize(code, mode="ide")
    assert res.ops == []
    assert res.normalized_text == ""


def test_non_boundary_dedent_6_to_2_with_unit_4():
    code = "root()\n      deep6()\n  level2()"
    res = normalize(code, mode="ide")
    assert res.indent_unit == 2 or res.indent_unit == 4
    # Force unit=4 scenario by introducing a 3-space line so gcd=1 -> fallback 4.
    code_unit4 = "root()\n   odd3()\n      deep6()\n  level2()"
    res4 = normalize(code_unit4, mode="ide")
    assert res4.indent_unit == 4
    model = EditorModel(auto_indent=True, use_tabs=False, tab_size=4)
    model.apply(res4.ops)
    assert model.text == res4.normalized_text


def test_raw_preserves_indent_tabs_and_trailing_spaces():
    text = "  indented  \n\twith_tab \n"
    res = normalize(text, mode="raw")
    assert res.normalized_text == text
    model = EditorModel(auto_indent=False, use_tabs=True, tab_size=4)
    model.apply(res.ops)
    assert model.text == text


def test_unicode_sanitization_and_dropped_chars():
    src = "msg = \u201chello\u201d \u2014 \u2018world\u2019\u2026\u00a0🚀🔥"
    sanitized, dropped = sanitize_ascii(src)
    assert sanitized == 'msg = "hello" - \'world\'... '
    assert dropped == 2
    res = normalize(src, mode="raw")
    assert res.dropped_chars == 2
    assert res.normalized_text == sanitized


def test_long_line_split_into_max_text_len_chunks():
    long_line = "a" * 1200
    res = normalize(long_line, mode="ide", max_text_len=512)
    text_ops = [op for op in res.ops if op["c"] == "type_text"]
    assert len(text_ops) == 3
    assert [len(op["v"]) for op in text_ops] == [512, 512, 176]


def test_total_units_matches_count_units():
    code = "def f():\n    return 42\n\nprint(f())"
    res = normalize(code, mode="ide", line_delay_ms=20)
    assert res.total_units == count_units(res.ops)
    assert res.total_units > 0


def test_line_delay_ms_inserts_delay_after_each_enter():
    code = "a\n\nb"
    res = normalize(code, mode="ide", line_delay_ms=50)
    delays = [op for op in res.ops if op["c"] == "delay"]
    enters = [op for op in res.ops if op["c"] == "key_press" and op["k"] == "ENTER"]
    assert len(enters) == 2
    assert all(e["n"] == 1 for e in enters)
    assert delays == [{"c": "delay", "ms": 50}, {"c": "delay", "ms": 50}]


def test_invalid_mode_raises_value_error():
    with pytest.raises(ValueError):
        normalize("hello", mode="markdown")


def test_detect_indent_helpers():
    assert detect_indent(["a = 1", "b = 2"]) == ("none", 4)
    assert detect_indent(["a:", "  b", "    c"]) == ("spaces", 2)
    assert detect_indent(["a:", "    b", "        c"]) == ("spaces", 4)
    assert detect_indent(["a:", "\tb", "\t\tc"]) == ("tabs", 4)


ROUND_TRIP_SAMPLES = [
    pytest.param(
        (
            "def fib(n):\n"
            "    if n <= 1:\n"
            "        return n\n"
            "    a, b = 0, 1\n"
            "    for _ in range(2, n + 1):\n"
            "        a, b = b, a + b\n"
            "\n"
            "    return b\n"
            "\n"
            "print(fib(10))\n"
        ),
        id="python-4spaces",
    ),
    pytest.param(
        (
            "#include <iostream>\n"
            "\n"
            "int main() {\n"
            "    for (int i = 0; i < 3; ++i) {\n"
            "        if (i % 2 == 0) {\n"
            "            std::cout << i << std::endl;\n"
            "        }\n"
            "    }\n"
            "    return 0;\n"
            "}\n"
        ),
        id="cpp-nested",
    ),
    pytest.param(
        (
            "export function greet(names) {\n"
            "  return names\n"
            "    .filter((n) => n.length > 0)\n"
            "    .map((n) => {\n"
            "      return 'Hi ' + n;\n"
            "    });\n"
            "}\n"
        ),
        id="js-2spaces",
    ),
    pytest.param(
        (
            "package main\n"
            "\n"
            "func run(items []int) int {\n"
            "\tsum := 0\n"
            "\tfor _, v := range items {\n"
            "\t\tif v > 0 {\n"
            "\t\t\tsum += v\n"
            "\t\t}\n"
            "\t}\n"
            "\treturn sum\n"
            "}\n"
        ),
        id="go-tabs",
    ),
    pytest.param(
        (
            "top()\n"
            "   indent3()\n"
            "      indent6()\n"
            "  indent2()\n"
            "     indent5()\n"
            "back0()\n"
        ),
        id="odd-indents",
    ),
    pytest.param(
        (
            "class Demo:\n"
            "    def first(self):\n"
            "        pass\n"
            "\n"
            "\n"
            "    def second(self):\n"
            "        if True:\n"
            "            return 1\n"
            "\n"
            "        return 0\n"
        ),
        id="multiple-blank-lines",
    ),
]


@pytest.mark.parametrize("sample", ROUND_TRIP_SAMPLES)
def test_round_trip_ide_and_raw(sample: str):
    ide_res = normalize(sample, mode="ide")
    ide_editor = EditorModel(
        auto_indent=True,
        use_tabs=ide_res.indent_style == "tabs",
        tab_size=ide_res.indent_unit,
    )
    ide_editor.apply(ide_res.ops)
    if ide_res.indent_style == "spaces":
        assert ide_editor.text == ide_res.normalized_text
    else:
        assert canon_cols(ide_editor.text, ide_res.indent_unit) == canon_cols(
            ide_res.normalized_text, ide_res.indent_unit
        )

    raw_res = normalize(sample, mode="raw")
    raw_editor = EditorModel(auto_indent=False, use_tabs=True, tab_size=4)
    raw_editor.apply(raw_res.ops)
    assert raw_editor.text == raw_res.normalized_text
