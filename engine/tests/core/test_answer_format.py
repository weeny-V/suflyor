import pytest

from suflyor_engine.core.answer_format import AnswerParser, Piece

RU = (
    "- Опыт: **5 лет** в Python\n"
    "- Последний проект — **платёжный шлюз**\n"
    "- Команда из **6 человек**\n"
    "---\n"
    "Я пять лет пишу на Python. Последний проект — платёжный шлюз, мы делали его командой из шести человек.\n"
    "@@ 1,3\n"
)
UK = (
    "- **Досвід**: п'ять років\n"
    "- Працював із **Django** та **FastAPI**\n"
    "---\n"
    "Я працюю з Python п'ять років.\n\nОстанній проєкт — платіжний шлюз.\n"
    "@@ 2\n"
)
EN = (
    "- **Five years** with Python\n"
    "- Led a team of **six**\n"
    "- Shipped a **payments gateway**\n"
    "---\n"
    "I have five years of Python experience --- mostly backend. I led a team of six.\n"
    "@@ general"
)
INTRO = "Конечно, вот ответ:\n- Опыт: **5 лет**\n- Команда: **6 человек**\n---\nЯ пять лет в Python.\n@@ 1\n"
TITLE = "**Опыт** кратко\n- Пять лет\n---\nПять лет опыта.\n@@ general"
NO_DASHES = "Sure, here it is:\n---\nI have five years.\n---\n@@ 2\n"
NUMBERED = (
    "1. Один\n2) Два\n10. **Десять**\n---\nТекст.\n- не пункт\n---\nЕщё.\n@@ 1,2\n"
)
LATE_TEXT = "- a\nSpoken line\n- not a bullet\n---\nmore\n@@ template\n"
TRAILING_DASHES = "- a\n---\nBody\n---\n@@ 1\n"
ANSWERS = [RU, UK, EN, INTRO, TITLE, NO_DASHES, NUMBERED, LATE_TEXT, TRAILING_DASHES]


def parse(chunks: list[str]) -> tuple[dict[str, str], tuple]:
    pieces: list[Piece] = []
    p = AnswerParser()
    for c in chunks:
        pieces += p.feed(c)
    tail, sources = p.finish()
    pieces += tail
    out = {"bullets": "", "body": ""}
    for part, text in pieces:
        assert text != ""
        out[part] += text
    return out, sources


def test_bullets_then_body_then_file_source():
    out, sources = parse([RU])
    assert out["bullets"] == (
        "Опыт: **5 лет** в Python\nПоследний проект — **платёжный шлюз**\nКоманда из **6 человек**"
    )
    assert out["body"].startswith("Я пять лет пишу на Python.")
    assert out["body"].endswith("из шести человек.")
    assert sources == (("file", 1), ("file", 3))


def test_same_result_for_any_chunking():
    for text in ANSWERS:
        whole = parse([text])
        assert parse(list(text)) == whole
        for i in range(len(text) + 1):
            assert parse([text[:i], text[i:]]) == whole, (text[:i], text[i:])


def test_windows_line_breaks_give_the_same_result():
    for text in ANSWERS:
        crlf = text.replace("\n", "\r\n")
        assert parse([crlf]) == parse([text])
        assert parse(list(crlf)) == parse([text])
        for i in range(len(crlf) + 1):
            assert parse([crlf[:i], crlf[i:]]) == parse([text])


def test_markers_split_across_chunks_never_leak():
    p = AnswerParser()
    shown = ""
    for chunk in ["- a\n-", "-", "-\nspoken\n", "@", "@ 1\n"]:
        shown += "".join(t for _, t in p.feed(chunk))
    shown += "".join(t for _, t in p.finish()[0])
    assert "-" not in shown.replace("\n", "")
    assert "@" not in shown
    assert shown == "aspoken"  # the parts joined: bullet "a", body "spoken"


def test_text_without_markers_is_body():
    out, sources = parse(["Just a plain answer.", " Two sentences."])
    assert out == {"bullets": "", "body": "Just a plain answer. Two sentences."}
    assert sources == ()


def test_bullets_without_separator_then_text():
    out, _ = parse(["- one\n- two\nNow I speak.\n@@ general\n"])
    assert out == {"bullets": "one\ntwo", "body": "Now I speak."}


def test_unknown_source_is_dropped():
    assert parse(["x\n@@ 1,abc\n"])[1] == (("file", 1),)
    assert parse(["x\n@@ 0, 2, 2\n"])[1] == (("file", 2),)
    assert parse(["x\n@@ template\n"])[1] == (("template", None),)


def test_dashes_inside_body_are_kept():
    out, _ = parse(["- a\n---\nOne --- two\n---\n-- three\n@@ general\n"])
    assert out["body"] == "One --- two\n---\n-- three"


def test_text_after_source_line_is_dropped():
    out, sources = parse(["- a\n---\nBody\n@@ 1\nTrailing words\n- bullet\n"])
    assert out == {"bullets": "a", "body": "Body"}
    assert sources == (("file", 1),)


def test_source_line_without_final_newline_is_read_at_finish():
    assert parse(["- a\n---\nBody\n@@ 2"])[1] == (("file", 2),)


def test_stray_spaces_around_markers():
    out, sources = parse(["  - one  \n   -   two\n--- \n  Body  \n\n @@  1 \n"])
    assert out == {"bullets": "one\ntwo", "body": "Body"}
    assert sources == (("file", 1),)


def test_other_bullet_marks_count():
    out, _ = parse(["* one\n• two\n- three\n---\nBody\n"])
    assert out["bullets"] == "one\ntwo\nthree"


def test_bold_at_line_start_is_text_not_bullet():
    out, _ = parse(["**Bold** start\n"])
    assert out == {"bullets": "", "body": "**Bold** start"}


def test_empty_bullets_and_blank_lines_are_skipped():
    out, _ = parse(["- one\n\n- \n- two\n---\n\n\nBody\n\n\n@@ 1\n"])
    assert out == {"bullets": "one\ntwo", "body": "Body"}


@pytest.mark.parametrize("tail", ["@", "-", "--", "---"])
def test_unfinished_marker_at_the_end_is_dropped(tail):
    out, _ = parse(["- a\n---\nBody\n" + tail])
    assert out == {"bullets": "a", "body": "Body"}


def test_intro_is_body_then_bullets_then_spoken_text():
    out, sources = parse([INTRO])
    assert out["bullets"] == "Опыт: **5 лет**\nКоманда: **6 человек**"
    assert out["body"] == "Конечно, вот ответ:\nЯ пять лет в Python."
    assert sources == (("file", 1),)


def test_intro_is_shown_at_once():
    p = AnswerParser()
    assert p.feed("Sure") == [("body", "Sure")]
    assert p.feed(", here") == [("body", ", here")]


def test_bold_title_line_before_bullets():
    out, _ = parse([TITLE])
    assert out == {"bullets": "Пять лет", "body": "**Опыт** кратко\nПять лет опыта."}


def test_separator_is_never_shown_even_without_bullets():
    out, sources = parse([NO_DASHES])
    assert out == {"bullets": "", "body": "Sure, here it is:\nI have five years."}
    assert sources == (("file", 2),)


@pytest.mark.parametrize("line", ["- ---", "* ---", "-   --- "])
def test_separator_written_as_a_bullet(line):
    """Haiku does it now and then."""
    text = f"- a\n{line}\nSpoken\n@@ general\n"
    expected = ({"bullets": "a", "body": "Spoken"}, (("general", None),))
    assert parse([text]) == expected
    assert parse(list(text)) == expected


def test_bullet_that_begins_with_dashes_is_a_bullet():
    for bullet in ("-5 degrees", "--verbose prints more", "--- or so"):
        assert parse([f"- {bullet}\n---\nSpoken"])[0]["bullets"] == bullet
        assert parse(list(f"- {bullet}\n---\nSpoken"))[0]["bullets"] == bullet


def test_first_dashes_line_is_the_separator_after_late_text():
    out, _ = parse([LATE_TEXT])
    assert out == {"bullets": "a", "body": "Spoken line\n- not a bullet\nmore"}


def test_bullet_marks_after_the_separator_stay_text():
    out, _ = parse(["- a\n---\nSpoken\n- not a bullet\n1. nor this\n@@ 1\n"])
    assert out == {"bullets": "a", "body": "Spoken\n- not a bullet\n1. nor this"}


def test_numbered_bullets():
    out, sources = parse([NUMBERED])
    assert out["bullets"] == "Один\nДва\n**Десять**"
    assert out["body"] == "Текст.\n- не пункт\n---\nЕщё."
    assert sources == (("file", 1), ("file", 2))


def test_number_at_text_start_is_not_a_bullet():
    out, _ = parse(["2024 was good. 3) not a mark\n- a\n"])
    assert out == {"bullets": "a", "body": "2024 was good. 3) not a mark"}


def test_second_dashes_line_in_body_is_shown_only_if_text_follows():
    assert parse(["- a\n---\nBody\n---\nMore\n@@ 1\n"])[0]["body"] == "Body\n---\nMore"
    assert parse(["- a\n---\nBody\n---\n@@ 1\n"])[0]["body"] == "Body"
    assert parse(["- a\n---\nBody\n---\n"])[0]["body"] == "Body"
    assert parse(["- a\n---\nBody\n---\n\n---"])[0]["body"] == "Body"


def test_text_is_shown_as_early_as_possible():
    p = AnswerParser()
    assert p.feed("- Опыт") == [("bullets", "Опыт")]
    assert p.feed(" 5 лет\n") == [("bullets", " 5 лет")]
    assert p.feed("---\nЯ ") == [("body", "Я")]  # the space may be the end of the text
    assert p.feed("пять") == [("body", " пять")]


@pytest.mark.parametrize("text", ANSWERS)
def test_every_split_into_three_parts(text):
    whole = parse([text])
    n = len(text)
    for i in range(0, n, 3):
        for j in range(i, n, 4):
            assert parse([text[:i], text[i:j], text[j:]]) == whole
