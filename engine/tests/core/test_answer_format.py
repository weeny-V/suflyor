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
ANSWERS = [RU, UK, EN]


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


def test_held_lone_dash_is_flushed_by_finish():
    out, _ = parse(["- a\n---\nBody\n-"])
    assert out["body"] == "Body\n-"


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
