import pytest

from suflyor_engine.core.screen_format import ResultFirst, ScreenParser, ScreenPiece

CODE = (
    "def two_sum(nums, target):\n"
    "    seen = {}\n"
    "\n"
    "    for i, n in enumerate(nums):\n"
    "        if target - n in seen:\n"
    "            return [seen[target - n], i]\n"
    "        seen[n] = i"
)
FULL = (
    "= Словарь за один проход, O(n)\n"
    "- Идём по списку **один раз**\n"
    "- Запоминаем, где видели число\n"
    f"```python\n{CODE}\n```\n"
    "---\n"
    "Хотя нет, тут проще так. Идём один раз и помним, что видели.\n\nПолучается O(n).\n"
    "@@ 1,3\n"
)
TRICKY_CODE = "---\n- x\n* y\n1. z\n@@ 1\n= 1\n@@ -1,3 +1,4 @@\n`a`\n``\n```js\n    ```"
TRICKY = f"= ok\n- step\n```diff\n{TRICKY_CODE}\n```\n---\nSpoken\n@@ general"
PHYSICS = (
    "= v ≈ 9,9 м/с\n- v² = 2gh\n- v = √(2 · 9,8 · 5)\n---\nСкорость около десяти.\n"
    "@@ general\n"
)
PREFACE = "\nSure, here it is:\n\n= B) 42\n- a\n---\nIt is B.\n@@ 2"
CODE_FIRST = "```\nx = 1\n```\n= done\n- one\n- two\n---\nSpoken\n@@ 1\n"
TWO_BLOCKS = (
    "= r\n- a\n```sql\nselect 1;\n\n```\nAnd the test:\n~\n```python\n\n  x = 1\n```\n"
    "---\nSpoken\n```\ny\n```\nmore\n"
)
DASHES_AROUND_CODE = "= r\n- a\n---\n```\nx\n```\n---\nSpoken\n---\nmore\n@@ 1"
AFTER_SOURCES = "= r\n---\nSpoken\n@@ 1\nOne more thing.\n```\nx\n```\n@@ 2, 1\n"
INDENTED = "= r\n- a\n  ```python\n  if x:\n      y()\n z\n  ```\n---\nSpoken"
LONG_FENCE = "= r\n````md\n```\ninside\n```\n````\n---\nSpoken"
UNCLOSED = "= r\n- a\n```python\nx = 1\n---\n- y\n  "
INLINE = "= r\n---\n`x` and ``y``\n```z``` is text\n` \n= 5 too\n@x\n"
FORMULA_LINE = (
    "= v ≈ 9,9 м/с\n- v² = 2gh = 98\n- v = √(2gh)\n= √98\n- v ≈ 9,9\n---\nСкорость.\n"
)
INDENTED_FORMULA_LINE = "= 42\n- S = a·b\n  = 6 · 7\n- done"
STEPS_FIRST = (
    "- Энергия: v² = 2gh\n= 2·10·5\n  = 100\n- Берём корень\n= 10 м/с\n---\nДесять.\n"
    "@@ general"
)
CHAIN_LAST = "- v² = 2gh\n= 2·10·5\n\n=> 100\n= 10 м/с\n```\nx = 1\n```\n---\nТак."
EACH_WITH_STEPS = "- 1: every day\n= 1 — B. goes\n- 2: when\n- while\n= 2 — C. were playing\n---\nТак."
SEVERAL = "- первый\n- второй\n= 1 — B. is\n= 2 — A\n@@ 1"
ANSWERS = [
    STEPS_FIRST,
    CHAIN_LAST,
    SEVERAL,
    EACH_WITH_STEPS,
    FULL,
    TRICKY,
    PHYSICS,
    PREFACE,
    CODE_FIRST,
    TWO_BLOCKS,
    DASHES_AROUND_CODE,
    AFTER_SOURCES,
    INDENTED,
    LONG_FENCE,
    UNCLOSED,
    INLINE,
    FORMULA_LINE,
    INDENTED_FORMULA_LINE,
]


def parse(chunks: list[str], whole: bool = True) -> tuple[dict[str, str], tuple]:
    """The parts that have text, and the sources."""
    p = ScreenParser()
    pieces: list[ScreenPiece] = []
    for c in chunks:
        pieces += p.feed(c)
    tail, sources = p.finish(whole)
    out: dict[str, str] = {}
    for part, text in pieces + tail:
        assert text != ""
        out[part] = out.get(part, "") + text
    return out, sources


def test_full_answer_with_code():
    out, sources = parse([FULL])
    assert out == {
        "result": "Словарь за один проход, O(n)",
        "bullets": "Идём по списку **один раз**\nЗапоминаем, где видели число",
        "code": CODE,
        "body": "Хотя нет, тут проще так. Идём один раз и помним, что видели.\n\n"
        "Получается O(n).",
    }
    assert sources == (("file", 1), ("file", 3))


def test_no_code():
    assert parse([PHYSICS]) == (
        {
            "result": "v ≈ 9,9 м/с",
            "bullets": "v² = 2gh\nv = √(2 · 9,8 · 5)",
            "body": "Скорость около десяти.",
        },
        (("general", None),),
    )


def test_markers_inside_code_are_code():
    out, sources = parse([TRICKY])
    assert out == {
        "result": "ok",
        "bullets": "step",
        "code": TRICKY_CODE,
        "body": "Spoken",
    }
    assert sources == (("general", None),)


@pytest.mark.parametrize("text", ANSWERS)
def test_any_chunking_gives_the_same(text):
    whole = parse([text])
    assert parse(list(text)) == whole
    for i in range(len(text) + 1):
        assert parse([text[:i], text[i:]]) == whole, (text[:i], text[i:])


@pytest.mark.parametrize("text", ANSWERS)
def test_windows_line_breaks_give_the_same(text):
    crlf = text.replace("\n", "\r\n")
    assert parse([crlf]) == parse([text])
    assert parse(list(crlf)) == parse([text])


@pytest.mark.parametrize("text", ANSWERS)
def test_shown_text_only_grows(text):
    """Cut anywhere, the answer is the beginning of the whole one: nothing shown has
    to be taken back."""
    whole, _ = parse([text])
    for i in range(len(text)):
        for part, shown in parse([text[:i]], whole=False)[0].items():
            assert whole.get(part, "").startswith(shown), text[:i]


def test_fence_split_across_chunks_never_leaks():
    p = ScreenParser()
    assert p.feed("= r\n`") == [("result", "r")]
    assert p.feed("`") == []
    assert p.feed("`") == []
    assert p.feed("pyth") == []
    assert p.feed("on\n") == []
    assert p.feed("x = 1\n") == [("code", "x = 1")]
    assert p.feed("``") == []
    assert p.feed("`") == []
    assert p.feed("\n--") == []
    assert p.feed("-\nSpoken") == [("body", "Spoken")]


def test_result_and_source_marks_split_across_chunks_never_leak():
    p = ScreenParser()
    assert p.feed("=") == []
    assert p.feed(" ") == []
    assert p.feed("42\n-") == [("result", "42")]
    assert p.feed(" a\n---\nSpoken\n@") == [("bullets", "a"), ("body", "Spoken")]
    assert p.feed("@") == []
    assert p.feed(" 1") == []
    assert p.finish() == ([], (("file", 1),))


def test_text_is_shown_as_early_as_possible():
    p = ScreenParser()
    assert p.feed("= v") == [("result", "v")]
    assert p.feed(" ≈ 9") == [("result", " ≈ 9")]
    assert p.feed("\n- fi") == [("bullets", "fi")]
    assert p.feed("rst\n```\n    re") == [("bullets", "rst"), ("code", "    re")]
    assert p.feed("turn\n`a") == [("code", "turn\n`a")]
    assert p.feed("\n```\n---\n`b") == [("body", "`b")]
    assert p.feed("\n```c```") == [("body", "\n```c```")]


@pytest.mark.parametrize("tail", ["", "\n", "\n`", "\n``", "\n  "])
def test_unclosed_code_is_kept(tail):
    out, sources = parse(["= r\n```python\nx = 1\n---\n- y" + tail])
    assert out == {"result": "r", "code": "x = 1\n---\n- y"}
    assert sources == ()


def test_closing_fence_without_a_line_break_at_the_end():
    assert parse(["```\nx\n```"])[0] == {"code": "x"}


@pytest.mark.parametrize("tail", ["=", "`", "``", "```", "```pyth", "@", "-", "--"])
def test_unfinished_marker_at_the_end_is_dropped(tail):
    assert parse(["= r\n- a\n" + tail])[0] == {"result": "r", "bullets": "a"}


@pytest.mark.parametrize("name", ["", "python", " c++", "C#", "objective-c ", "a/b.py"])
def test_language_name_after_the_fence_is_dropped(name):
    assert parse([f"```{name}\nx\n```\n"])[0] == {"code": "x"}


@pytest.mark.parametrize(
    "line",
    [
        'python title="a.py"',
        "python title='my file.py' linenos=true",
        "python 3",
        "Python 3.12",
        "C++ 17",
        "js v22",
    ],
)
def test_attributes_after_the_language_are_dropped_too(line):
    assert parse([f"```{line}\nx\n```\n"])[0] == {"code": "x"}


@pytest.mark.parametrize(
    "line", ["print(1)", "int x=5", "let x=5", "x = 5", "python print(1)"]
)
def test_code_on_the_line_of_the_fence_is_kept(line):
    assert parse([f"```{line}\ny\n```\n"])[0] == {"code": f"{line}\ny"}


def test_text_without_markers_is_body():
    out, sources = parse(["Just a plain answer.", " Two sentences."])
    assert out == {"body": "Just a plain answer. Two sentences."}
    assert sources == ()


def test_preface_and_blank_lines_before_the_result():
    assert parse([PREFACE]) == (
        {"body": "Sure, here it is:\nIt is B.", "result": "B) 42", "bullets": "a"},
        (("file", 2),),
    )


def test_fence_before_the_steps():
    assert parse([CODE_FIRST])[0] == {
        "code": "x = 1",
        "result": "done",
        "bullets": "one\ntwo",
        "body": "Spoken",
    }


def test_two_code_blocks_are_kept_apart():
    assert parse([TWO_BLOCKS])[0] == {
        "result": "r",
        "bullets": "a",
        "code": "select 1;\n\n  x = 1\n\ny",
        "body": "And the test:\n~\nSpoken\nmore",
    }


def test_separators_around_the_code_are_not_shown():
    assert parse([DASHES_AROUND_CODE])[0] == {
        "result": "r",
        "bullets": "a",
        "code": "x",
        "body": "Spoken\n---\nmore",
    }


def test_text_after_the_source_line_is_kept():
    assert parse([AFTER_SOURCES]) == (
        {"result": "r", "body": "Spoken\nOne more thing.", "code": "x"},
        (("file", 1), ("file", 2)),
    )


def test_indented_block_loses_only_the_indent_of_its_fence():
    assert parse([INDENTED])[0]["code"] == "if x:\n    y()\nz"


def test_longer_fence_holds_shorter_ones():
    assert parse([LONG_FENCE])[0]["code"] == "```\ninside\n```"


def test_backticks_and_equals_in_the_spoken_text_are_text():
    assert parse([INLINE])[0] == {
        "result": "r",
        "body": "`x` and ``y``\n```z``` is text\n` \n= 5 too\n@x",
    }


def test_result_lines():
    assert parse(["=42\n"])[0] == {"result": "42"}
    assert parse(["  =   a  b  \n= c\n- d\n"])[0] == {
        "result": "a  b\nc",
        "bullets": "d",
    }
    assert parse(["=\n- a\n"])[0] == {"bullets": "a"}
    assert parse(["== x\n=> y\n"])[0] == {"body": "== x\n=> y"}
    # the separator is missing: a formula in the spoken text is not a second result
    assert parse(["= a\n- b\nSo v is\n= 5\n"])[0]["body"] == "So v is\n= 5"
    # the result came late
    assert parse(["So\n- b\nthen\n= 5\n"])[0]["result"] == "5"


def test_formula_on_a_new_line_continues_the_step():
    """It must not get into the final answer: it is an intermediate value."""
    assert parse([FORMULA_LINE])[0] == {
        "result": "v ≈ 9,9 м/с",
        "bullets": "v² = 2gh = 98\nv = √(2gh) = √98\nv ≈ 9,9",
        "body": "Скорость.",
    }
    assert parse([INDENTED_FORMULA_LINE])[0] == {
        "result": "42",
        "bullets": "S = a·b = 6 · 7\ndone",
    }


@pytest.mark.parametrize(
    ("text", "steps"),
    [
        ("= r\n- a\n= b\n= c\n- d", "a = b = c\nd"),
        ("= r\n- a\n\n=> b\n- c", "a => b\nc"),
        ("= r\n- a\n-  \n= b\n- c", "a = b\nc"),
    ],
)
def test_step_goes_on_after_lines_with_equals(text, steps):
    assert parse([text])[0] == {"result": "r", "bullets": steps}
    assert parse(list(text))[0] == {"result": "r", "bullets": steps}


def test_formula_after_a_step_is_not_the_result_if_another_step_follows():
    assert parse([STEPS_FIRST])[0] == {
        "bullets": "Энергия: v² = 2gh = 2·10·5 = 100\nБерём корень",
        "result": "10 м/с",
        "body": "Десять.",
    }
    assert parse(["- a\n= r\n- b\n== c"])[0] == {"bullets": "a = r\nb == c"}


@pytest.mark.parametrize(
    "after", ["", "\n", "\n---\n", "\n\n---", "\n@@ 1", "\n```\nx\n```", "\nText."]
)
def test_formula_after_the_last_step_is_the_result(after):
    out, _ = parse([f"- a\n- b\n= 2·5\n= 10 м/с{after}"])
    assert (out["bullets"], out["result"]) == ("a\nb = 2·5", "10 м/с")


@pytest.mark.parametrize(
    "lines",
    ["1 — B. is\n2 — A", "1) 5 м\n2) 7 м", "Q1: да\nQ2: нет", "B. TCP\nD. UDP"],
)
def test_answers_to_several_questions_after_the_steps(lines):
    marked = "\n".join(f"= {line}" for line in lines.split("\n"))
    assert parse([f"- a\n{marked}\n---\nТак."])[0] == {
        "bullets": "a",
        "result": lines,
        "body": "Так.",
    }


def test_answers_between_the_steps_stay_in_the_result():
    assert parse([EACH_WITH_STEPS])[0] == {
        "bullets": "1: every day\n2: when\nwhile",
        "result": "1 — B. goes\n2 — C. were playing",
        "body": "Так.",
    }
    # also with a formula among them, and with a step after the last answer
    out, _ = parse(["- a\n= 2 · 3\n- b\n= 1 — 6 м\n- c\n= 2 — 7 м\n- d\n---"])
    assert out == {"bullets": "a = 2 · 3\nb\nc\nd", "result": "1 — 6 м\n2 — 7 м"}


def test_formula_with_a_comment_is_not_an_answer_to_a_question():
    """What the steps come to tells what the lines before it were."""
    out, _ = parse(["- v²\n= 10 — это квадрат\n- корень\n= 3,2 м/с\n---"])
    assert out == {"bullets": "v² = 10 — это квадрат\nкорень", "result": "3,2 м/с"}


def test_values_with_units_are_not_answers_to_several_questions():
    out, _ = parse(["- a\n= 5 м\n= 10 Н\n---"])
    assert out == {"bullets": "a = 5 м", "result": "10 Н"}


def test_last_formula_of_a_chain_is_the_result():
    out, _ = parse([CHAIN_LAST])
    assert out["bullets"] == "v² = 2gh = 2·10·5 => 100"
    assert out["result"] == "10 м/с"


def test_formula_of_a_cut_answer_is_not_the_result():
    assert parse(["- a\n= 2·5\n= 10"], whole=False)[0] == {"bullets": "a"}
    assert parse(["- a\n= 10 м/с\n---"], whole=False)[0]["result"] == "10 м/с"


def shown(chunks: list[str]) -> list[str]:
    """What appears on the card, in this order, with the steps turned round."""
    parser, order = ScreenParser(), ResultFirst()
    out: list[ScreenPiece] = []
    for chunk in chunks:
        out += order.take(parser.feed(chunk), parser.settled)
    out += order.take(parser.finish()[0], parser.settled)
    return [part for part, _ in out + order.finish(True)]


@pytest.mark.parametrize("split", [list, lambda text: [text]])
@pytest.mark.parametrize("text", ANSWERS + ["- a\nthen\n= 5\n- b", CODE_FIRST])
def test_steps_are_never_shown_before_the_result_is_whole(text, split):
    parts = shown(split(text))
    if "result" in parts and "bullets" in parts:
        last = len(parts) - 1 - parts[::-1].index("result")
        assert parts.index("bullets") > last


def test_steps_wait_for_a_result_that_comes_after_code_or_text():
    parts = shown(["- a\n```\nx\n```\n", "= 5\n", "---\nSo."])
    assert parts == ["code", "result", "bullets", "body"]
    parts = shown(["- a\nSo ", "it is\n", "= ", "5", " m\n", "---\n", "Yes."])
    assert parts == ["body", "body", "result", "result", "bullets", "body"]
    # no result at all
    assert shown(["- a\n```\nx\n```\n", "---\n", "So."]) == ["code", "bullets", "body"]


def test_steps_come_as_soon_as_the_result_is_whole():
    parser, order = ScreenParser(), ResultFirst()
    assert order.take(parser.feed("- a\n= 5 м"), parser.settled) == []
    assert order.take(parser.feed("\n---\n"), parser.settled) == [
        ("result", "5 м"),
        ("bullets", "a"),
    ]
    parser, order = ScreenParser(), ResultFirst()
    assert order.take(parser.feed("= 5"), parser.settled) == [("result", "5")]
    assert order.take(parser.feed("\n- a"), parser.settled) == [("bullets", "a")]


def test_nothing_at_all():
    assert parse([]) == ({}, ())
    assert parse(["\n \n"]) == ({}, ())
