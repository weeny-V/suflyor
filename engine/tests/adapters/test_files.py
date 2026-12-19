"""The samples are built here: no documents of real people in git."""

from __future__ import annotations

import io
import logging
import os
import subprocess
import sys
import time
import zipfile
import zlib
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor

import pytest
from PIL import Image

from suflyor_engine.adapters.files.parse import (
    MAX_FILE_BYTES,
    MAX_IMAGE_EDGE,
    MAX_PAGE_IMAGES,
    FileError,
    document_tokens,
    file_kind,
    parse_file,
)
from suflyor_engine.core.llm_types import ImagePart, TextPart
from suflyor_engine.core.profile import Document, estimate_tokens, image_tokens

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
LONG = "Ten years of work with Python and Postgres."


# --- samples ---------------------------------------------------------------


def jpeg(size: tuple[int, int] = (300, 400), orientation: int | None = None) -> bytes:
    """Left half red, right half blue."""
    im = Image.new("RGB", size, (200, 0, 0))
    im.paste((0, 0, 200), (size[0] // 2, 0, size[0], size[1]))
    out = io.BytesIO()
    if orientation is None:
        im.save(out, "JPEG")
    else:
        exif = Image.Exif()
        exif[0x0112] = orientation
        exif[0x010F] = "SecretCamera"
        im.save(out, "JPEG", exif=exif)
    return out.getvalue()


def png(im: Image.Image) -> bytes:
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def _stream(head: bytes, body: bytes) -> bytes:
    return b"<<%s/Length %d>>stream\n%s\nendstream" % (head, len(body), body)


SCAN = b"q 595 0 0 842 0 0 cm /I Do Q"
STAMP = b" BT /F 8 Tf 400 10 Td (Scanned with CamScanner) Tj ET"
BROKEN = b"null"
PLAIN_SCAN = b"q 5950 0 0 842 0 0 cm /I Do Q"  # only a red part of it is on the page
WHITE = b"1 1 1 rg 0 0 595 842 re f"


def pdf(pages: Sequence[str | bytes | None], *, encrypted: bool = False) -> bytes:
    """One page per item: a line of text, "" - a blank page, None - a scan, bytes -
    any content, BROKEN - a page that does not load."""
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"",  # the page list, filled in below
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
        _stream(
            b"/Type/XObject/Subtype/Image/Width 300/Height 400/BitsPerComponent 8"
            b"/ColorSpace/DeviceRGB/Filter/DCTDecode",
            jpeg(),
        ),
        _stream(
            b"/Type/XObject/Subtype/Form/BBox[0 0 59.5 84.2]"
            b"/Resources<</XObject<</I 4 0 R>>>>",
            b"q 59.5 0 0 84.2 0 0 cm /I Do Q",
        ),
        _stream(  # a frame around the page and a small picture
            b"/Type/XObject/Subtype/Form/BBox[0 0 595 842]"
            b"/Resources<</XObject<</I 4 0 R>>>>",
            b"0 0 595 842 re S q 100 0 0 100 0 0 cm /I Do Q",
        ),
    ]
    kids = []
    for page in pages:
        if page is BROKEN:
            objects.append(BROKEN)
            kids.append(b"%d 0 R" % len(objects))
            continue
        if page is None:
            content = SCAN
        elif isinstance(page, bytes):
            content = page
        else:
            content = b"BT /F 12 Tf 50 700 Td (%s) Tj ET" % page.encode("ascii")
        objects.append(_stream(b"", content))
        objects.append(
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents %d 0 R"
            b"/Resources<</Font<</F 3 0 R>>/XObject<</I 4 0 R/X 5 0 R/Y 6 0 R>>>>>>"
            % len(objects)
        )
        kids.append(b"%d 0 R" % len(objects))
    objects[1] = b"<</Type/Pages/Count %d/Kids[%s]>>" % (len(kids), b" ".join(kids))
    trailer = b"/Root 1 0 R"
    if encrypted:  # no password, the empty one included, matches these hashes
        objects.append(
            b"<</Filter/Standard/V 1/R 2/P -4/O<%s>/U<%s>>>" % (b"11" * 32, b"22" * 32)
        )
        trailer += b"/Encrypt %d 0 R/ID[<33><33>]" % len(objects)
    out = bytearray(b"%PDF-1.7\n")
    xref = b"0000000000 65535 f \n"
    for number, body in enumerate(objects, start=1):
        xref += b"%010d 00000 n \n" % len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    size = len(objects) + 1
    end = b"xref\n0 %d\n%strailer<</Size %d%s>>\nstartxref\n%d\n%%%%EOF"
    return bytes(out) + end % (size, xref, size, trailer, len(out))


def archive(entries: dict[str, str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in entries.items():
            z.writestr(name, text)
    return out.getvalue()


def docx_xml(body: str, *, prolog: str = "", ns: str = W_NS) -> str:
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>{prolog}'
        f'<w:document xmlns:w="{ns}" xmlns:mc="{MC_NS}">'
        f"<w:body>{body}</w:body></w:document>"
    )


def docx(body: str, *, prolog: str = "", ns: str = W_NS) -> bytes:
    return archive({"word/document.xml": docx_xml(body, prolog=prolog, ns=ns)})


def rels(target: str, *, attrs: str = "", prolog: str = "") -> str:
    kind = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    ns = "http://schemas.openxmlformats.org/package/2006/relationships"
    return (
        f'{prolog}<Relationships xmlns="{ns}">'
        f'<Relationship Id="r1" Type="{kind}/extended-properties" Target="app.xml"/>'
        f'<Relationship Id="r2" Type="{kind}/officeDocument" Target="{target}" {attrs}/>'
        "</Relationships>"
    )


def p(text: str, props: str = "") -> str:
    return f"<w:p>{props}<w:r><w:t>{text}</w:t></w:r></w:p>"


# --- helpers ---------------------------------------------------------------


def text_of(doc: Document) -> str:
    (part,) = doc.parts
    assert isinstance(part, TextPart)
    return part.text


def image_of(part: object) -> Image.Image:
    assert isinstance(part, ImagePart)
    im = Image.open(io.BytesIO(part.data))
    im.load()
    assert im.get_format_mimetype() == part.media_type
    return im


def code_of(name: str, data: bytes) -> str:
    with pytest.raises(FileError) as e:
        parse_file(name, data)
    return e.value.code


def pixel(im: Image.Image, x: int, y: int) -> tuple[int, ...]:
    value = im.convert("RGB").getpixel((x, y))
    assert isinstance(value, tuple)
    return value


def is_red(rgb: tuple[int, ...]) -> bool:
    return rgb[0] > 150 and rgb[2] < 50


def is_blue(rgb: tuple[int, ...]) -> bool:
    return rgb[2] > 150 and rgb[0] < 50


# --- PDF -------------------------------------------------------------------


def test_pdf_text():
    doc = parse_file("cv.pdf", pdf([LONG, "Led a team of five engineers in Kyiv."]))
    assert doc.name == "cv.pdf"
    assert text_of(doc) == f"{LONG}\n\nLed a team of five engineers in Kyiv."


def test_pdf_keeps_a_hyphen_at_the_end_of_a_line():
    page = pdf(["LINES"]).replace(
        b"(LINES) Tj", b"(Five years of front-) Tj 0 -14 Td (end work.) Tj"
    )
    assert text_of(parse_file("a.pdf", page)) == "Five years of front-end work."


def test_pdf_scan_becomes_images():
    doc = parse_file("scan.pdf", pdf([None, None]))
    assert len(doc.parts) == 2
    for part in doc.parts:
        im = image_of(part)
        assert im.format == "JPEG"
        assert im.size == (1109, MAX_IMAGE_EDGE)
        assert is_red(pixel(im, 100, 700))
        assert is_blue(pixel(im, 1000, 700))


def test_mixed_pdf_keeps_page_order():
    second = "The second page that has enough text."
    doc = parse_file("mixed.pdf", pdf([LONG, None, second, second]))
    before, scan, after = doc.parts
    assert before == TextPart(LONG)
    assert isinstance(scan, ImagePart)
    assert after == TextPart(f"{second}\n\n{second}")


def test_pdf_page_with_little_text_is_an_image():
    doc = parse_file("a.pdf", pdf(["a b c d e " + "x" * 14, "a b c d e " + "x" * 15]))
    short, enough = doc.parts
    assert isinstance(short, ImagePart)  # 19 characters besides spaces
    assert enough == TextPart("a b c d e " + "x" * 15)


def test_pdf_with_many_scans_is_cut_with_a_note():
    doc = parse_file("book.pdf", pdf([None] * (MAX_PAGE_IMAGES + 2) + [LONG]))
    assert sum(isinstance(x, ImagePart) for x in doc.parts) == MAX_PAGE_IMAGES
    assert doc.parts[-1] == TextPart(f"{LONG}\n\n[ещё 2 страниц без текста не вошли]")


def test_pdf_scan_with_a_stamp_keeps_both():
    doc = parse_file("scan.pdf", pdf([SCAN + STAMP]))
    stamp, scan = doc.parts
    assert stamp == TextPart("Scanned with CamScanner")
    assert is_red(pixel(image_of(scan), 100, 700))


@pytest.mark.parametrize(
    "content",
    [
        b"q 595 0 0 421 0 0 cm /I Do Q q 595 0 0 421 0 421 cm /I Do Q",  # in strips
        b"q 10 0 0 10 0 0 cm /X Do Q",  # inside a form, ten times smaller
    ],
)
def test_pdf_scan_made_of_pieces_is_seen(content: bytes):
    doc = parse_file("scan.pdf", pdf([content + STAMP]))
    assert [type(x) for x in doc.parts] == [TextPart, ImagePart]


def test_pdf_pictures_next_to_text_are_not_scans():
    logo = b"q 200 0 0 200 0 0 cm /I Do Q" + STAMP
    lines = b" BT /F 8 Tf 12 TL 50 700 Td" + b" (%s) Tj T*" % LONG.encode() * 6 + b" ET"
    half = b"q 595 0 0 400 0 0 cm /I Do Q "
    for content in (logo, SCAN + lines, half * 2 + STAMP, b"/Y Do" + STAMP):
        text_of(parse_file("a.pdf", pdf([content])))


def test_pdf_stamped_scans_count_toward_the_limit():
    doc = parse_file("scan.pdf", pdf([SCAN + STAMP] * (MAX_PAGE_IMAGES + 1)))
    assert sum(isinstance(x, ImagePart) for x in doc.parts) == MAX_PAGE_IMAGES
    assert doc.parts[-1] == TextPart(
        "Scanned with CamScanner\n\n[ещё 1 страниц без текста не вошли]"
    )


def test_pdf_blank_pages_do_not_use_the_limit():
    pages = ["", WHITE, PLAIN_SCAN, *[None] * MAX_PAGE_IMAGES, ""]
    doc = parse_file("a.pdf", pdf(pages))
    assert len(doc.parts) == MAX_PAGE_IMAGES
    assert all(isinstance(x, ImagePart) for x in doc.parts)


@pytest.fixture
def drawn(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """One item per drawing of a page: whether it was full-size."""
    import pypdfium2

    sizes: list[bool] = []
    real = pypdfium2.PdfPage.render

    def render(page, **kwargs):
        bitmap = real(page, **kwargs)
        sizes.append(max(bitmap.width, bitmap.height) == MAX_IMAGE_EDGE)
        return bitmap

    monkeypatch.setattr(pypdfium2.PdfPage, "render", render)
    return sizes


def test_pdf_of_plain_pictures_is_not_drawn_for_long(drawn: list[bool]):
    doc = parse_file("a.pdf", pdf([None, *[PLAIN_SCAN] * 200]))
    assert drawn == [True] * 80
    picture, note = doc.parts
    assert isinstance(picture, ImagePart)
    assert note == TextPart("[ещё 121 страниц без текста не вошли]")


def test_pdf_is_not_drawn_after_the_last_picture(drawn: list[bool]):
    doc = parse_file("a.pdf", pdf([None] * MAX_PAGE_IMAGES + [WHITE] * 50))
    assert drawn == [True] * MAX_PAGE_IMAGES
    assert doc.parts[-1] == TextPart("[ещё 50 страниц без текста не вошли]")


def test_pdf_page_that_does_not_load_is_skipped():
    doc = parse_file("a.pdf", pdf([LONG, BROKEN]))
    assert text_of(doc) == f"{LONG}\n\n[ещё 1 страниц не удалось прочитать]"
    assert code_of("a.pdf", pdf([BROKEN, BROKEN])) == "FILE_BROKEN"


def test_pdf_blank_pages_are_dropped():
    assert text_of(parse_file("a.pdf", pdf([LONG, "", ""]))) == LONG
    assert code_of("a.pdf", pdf(["", ""])) == "FILE_EMPTY"


def test_password_pdf():
    assert code_of("cv.pdf", pdf([LONG], encrypted=True)) == "FILE_PASSWORD"


def test_broken_pdf():
    assert code_of("cv.pdf", b"%PDF-1.7\nnothing of use") == "FILE_BROKEN"
    assert code_of("cv.pdf", b"not even a header") == "FILE_BROKEN"


def test_pdf_header_after_junk():
    assert text_of(parse_file("cv.pdf", b"\r\n\r\n" + pdf([LONG]))) == LONG


def test_pdf_with_too_many_pages():
    assert code_of("book.pdf", pdf([""] * 2001)) == "PROFILE_TOO_BIG"


def test_pdf_objects_are_closed_at_once():
    from pypdfium2.internal.bases import ObjectTracker

    parse_file("a.pdf", pdf([LONG, None]))
    assert code_of("a.pdf", pdf([""])) == "FILE_EMPTY"
    assert not any(ObjectTracker.values())


def test_pdfs_from_several_threads():
    data = pdf([LONG, None] * 10)  # less work does not always show a race
    with ThreadPoolExecutor(4) as pool:
        docs = list(pool.map(lambda i: parse_file(f"{i}.pdf", data), range(16)))
    assert all(d.parts == docs[0].parts for d in docs)


# --- DOCX ------------------------------------------------------------------


def test_docx_paragraphs_and_tables():
    item = '<w:pPr><w:numPr><w:ilvl w:val="{}"/><w:numId w:val="1"/></w:numPr></w:pPr>'
    cell = "<w:tc>{}</w:tc>".format
    table = (
        "<w:tbl>"
        f"<w:tr>{cell(p('Год'))}{cell(p('Компания'))}</w:tr>"
        f"<w:tr>{cell(p('2024'))}{cell(p('Рога') + p('и копыта'))}</w:tr>"
        f"<w:tr>{cell('<w:p/>')}{cell('<w:p/>')}</w:tr>"
        "</w:tbl>"
    )
    body = (
        p("Обо мне")
        + "<w:p/>"
        + p("Python", item.format(0))
        + p("asyncio", item.format(1))
        + table
        + p("Конец &amp; всё")
    )
    assert text_of(parse_file("cv.docx", docx(body))).splitlines() == [
        "Обо мне",
        "",
        "- Python",
        "  - asyncio",
        "Год | Компания",
        "2024 | Рога и копыта",
        "Конец & всё",
    ]


def test_docx_tabs_and_breaks():
    body = (
        "<w:p><w:pPr><w:tabs><w:tab/><w:tab/></w:tabs></w:pPr>"
        "<w:r><w:t>a</w:t><w:tab/><w:t>b</w:t><w:br/><w:t>c</w:t>"
        "<w:noBreakHyphen/><w:t>d</w:t></w:r></w:p>"
    )
    assert text_of(parse_file("a.docx", docx(body))) == "a\tb\nc-d"


def test_docx_shows_the_final_text_once():
    body = (
        "<w:p><w:del><w:r><w:delText>old</w:delText></w:r></w:del>"
        "<w:moveFrom><w:r><w:t>moved</w:t></w:r></w:moveFrom>"
        "<w:ins><w:r><w:t>new</w:t></w:r></w:ins>"
        "<w:r><w:instrText>PAGE</w:instrText></w:r></w:p>"
        "<w:p><w:r><mc:AlternateContent>"
        f"<mc:Choice><w:txbxContent>{p('box')}</w:txbxContent></mc:Choice>"
        f"<mc:Fallback><w:txbxContent>{p('box')}</w:txbxContent></mc:Fallback>"
        "</mc:AlternateContent><w:t>after</w:t></w:r></w:p>"
    )
    assert text_of(parse_file("a.docx", docx(body))).split() == ["new", "box", "after"]


def test_docx_nested_table():
    def row(*cells: str) -> str:
        inside = "".join(f"<w:tc>{c}</w:tc>" for c in cells)
        return f"<w:tbl><w:tr>{inside}</w:tr></w:tbl>"

    body = row(p("a") + row(p("x"), p("y")), p("b"))
    assert text_of(parse_file("a.docx", docx(body))) == "a x | y | b"


def test_docx_formula_text_is_kept():
    ns = "http://schemas.openxmlformats.org/officeDocument/2006/math"
    math = f'<m:oMath xmlns:m="{ns}"><m:r><m:t>x=1</m:t></m:r></m:oMath>'
    body = f"<w:p><w:r><w:t>If </w:t></w:r>{math}</w:p>"
    assert text_of(parse_file("a.docx", docx(body))) == "If x=1"


@pytest.mark.parametrize(
    "shape", ["tbl tr tc", "p", "tr", "tc", "tr tc p", "other", "del"]
)
def test_docx_nesting_is_limited(shape: str):
    names = [f"w:{x}" for x in shape.split()]
    opening = "".join(f"<{x}>" for x in names)
    closing = "".join(f"</{x}>" for x in reversed(names))
    text = p("a " * 800_000)
    started = time.monotonic()
    data = docx(opening * 2000 + text + closing * 2000)
    assert code_of("a.docx", data) == "FILE_BROKEN"
    assert time.monotonic() - started < 10  # it took 28 s, now a few ms


@pytest.mark.parametrize("name", ["w:p", "w:tr", "w:tc"])
def test_docx_word_never_nests_so_deep(name: str):
    data = docx(f"<{name}>" * 60 + p("text") + f"</{name}>" * 60)
    assert code_of("a.docx", data) == "FILE_BROKEN"


def test_docx_usual_nesting_is_fine():
    opening, closing = "<w:tbl><w:tr><w:tc>", "</w:tc></w:tr></w:tbl>"
    data = docx(opening * 20 + p("deep") + closing * 20)
    assert text_of(parse_file("a.docx", data)) == "deep"


def test_docx_odd_pieces_do_not_fail_the_file():
    math = "http://schemas.openxmlformats.org/officeDocument/2006/math"
    props = '<w:numPr><w:ilvl w:val="x"/><w:numId w:val="3"/></w:numPr>'
    body = (
        f'<m:oMath xmlns:m="{math}"><m:r><m:t>x=1</m:t></m:r></m:oMath>'
        "<w:r><w:tab/><w:br/><w:t>loose</w:t></w:r>"
        + props
        + p("item", f"<w:pPr>{props}</w:pPr>")
        + "<w:p><w:r><w:t>Firm</w:t><w:ptab/><w:t>2024</w:t></w:r></w:p>"
    )
    assert text_of(parse_file("a.docx", docx(body))) == "- item\nFirm\t2024"


@pytest.mark.parametrize(
    "target", ["word/document2.xml", "/word/document2.xml", "./word/document2.xml"]
)
def test_docx_main_part_comes_from_the_package(target: str):
    files = {
        "_rels/.rels": rels(target),
        "word/document.xml": docx_xml(p("an old copy")),
        "word/document2.xml": docx_xml(p("text")),
    }
    data = archive(files)
    assert file_kind("a.docx", data) == "docx"
    assert text_of(parse_file("a.docx", data)) == "text"


@pytest.mark.parametrize(
    "package",
    [
        rels("../secret.xml"),
        rels("word/../../secret.xml"),
        rels("C:/Windows/win.ini"),
        rels("secret.xml", attrs='TargetMode="External"'),
        rels("http://example.com/secret.xml", attrs='TargetMode="External"'),
    ],
)
def test_docx_main_part_is_never_outside(package: str):
    files = {"_rels/.rels": package, "secret.xml": docx_xml(p("secret"))}
    assert code_of("a.docx", archive(files)) == "FILE_UNSUPPORTED"
    files["word/document.xml"] = docx_xml(p("text"))
    assert text_of(parse_file("a.docx", archive(files))) == "text"


def test_docx_bad_package_list():
    dtd = '<!DOCTYPE d [<!ENTITY t "word/document.xml">]>'
    for package in (rels("&t;", prolog=dtd), "<not closed", " " * (1024 * 1024 + 1)):
        files = {"_rels/.rels": package, "word/document.xml": docx_xml(p("text"))}
        assert code_of("a.docx", archive(files)) == "FILE_BROKEN"


def test_docx_strict_format():
    ns = "http://purl.oclc.org/ooxml/wordprocessingml/main"
    assert text_of(parse_file("a.docx", docx(p("text"), ns=ns))) == "text"


@pytest.mark.parametrize(
    "dtd",
    [
        '<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;">',
        '<!ENTITY b SYSTEM "file:///C:/Windows/win.ini">',
    ],
)
def test_docx_entities_are_rejected(dtd: str):
    data = docx(p("text &b;"), prolog=f"<!DOCTYPE d [{dtd}]>")
    assert code_of("a.docx", data) == "FILE_BROKEN"


def test_docx_bomb_is_rejected():
    data = docx(p("text") + " " * (50 * 1024 * 1024))
    assert len(data) < 1024 * 1024
    assert code_of("a.docx", data) == "FILE_BROKEN"


def test_broken_zip():
    data = docx(p("text"))
    assert code_of("a.docx", data[: len(data) // 2]) == "FILE_BROKEN"
    assert code_of("a.docx", docx("<w:p>")) == "FILE_BROKEN"
    assert code_of("a.docx", b"garbage") == "FILE_BROKEN"


def test_password_docx():
    # Word keeps an encrypted document in the container of the old .doc format
    ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(512)
    encrypted = ole + "EncryptedPackage".encode("utf-16-le") + bytes(64)
    assert code_of("a.docx", encrypted) == "FILE_PASSWORD"
    assert code_of("a.doc", ole) == "FILE_UNSUPPORTED"


# --- text ------------------------------------------------------------------

RUSSIAN = "Привет, я Вася.\nОпыт — 5 лет"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1251"])
@pytest.mark.parametrize("name", ["note.txt", "note.MD"])
def test_txt_encodings(name: str, encoding: str):
    data = RUSSIAN.replace("\n", "\r\n").encode(encoding)
    assert text_of(parse_file(name, data)) == RUSSIAN


def test_txt_big_endian():
    data = b"\xfe\xff" + RUSSIAN.encode("utf-16-be")
    assert text_of(parse_file("a.txt", data)) == RUSSIAN


def test_txt_with_a_damaged_byte_is_still_utf8():
    data = RUSSIAN.encode() + b"\xff" + RUSSIAN.encode()
    assert text_of(parse_file("a.txt", data)) == f"{RUSSIAN}\ufffd{RUSSIAN}"
    cut = RUSSIAN.encode()[:11]  # half of the sixth letter
    assert text_of(parse_file("a.txt", cut)) == "Приве\ufffd"


def test_valid_utf8_with_a_replacement_character():
    text = "It\u2019s \ufffd"
    assert text_of(parse_file("a.txt", text.encode())) == text


def test_english_txt_with_an_old_quote_is_cp1251():
    assert text_of(parse_file("a.txt", b"It\x92s fine")) == "It\u2019s fine"


def test_text_is_safe_to_store_and_send():
    data = b"\xff\xfe" + "a\x07b\ud800c\td".encode("utf-16-le", "surrogatepass")
    text = text_of(parse_file("a.txt", data))
    assert text.startswith("ab") and text.endswith("c\td")
    text.encode("utf-8")


def test_text_over_the_profile_limit():
    assert code_of("a.txt", b"word " * 400_000) == "PROFILE_TOO_BIG"


# --- pictures --------------------------------------------------------------


def test_photo_is_resized_and_rotated():
    (part,) = parse_file("me.jpg", jpeg((3000, 2000), orientation=6)).parts
    im = image_of(part)
    assert im.size == (1045, MAX_IMAGE_EDGE)
    assert is_red(pixel(im, 500, 100))  # the left side is on top now
    assert is_blue(pixel(im, 500, 1500))
    assert isinstance(part, ImagePart)
    assert b"SecretCamera" not in part.data


def test_small_picture_keeps_its_size():
    (part,) = parse_file("a.jpg", jpeg((300, 400))).parts
    assert image_of(part).size == (300, 400)


def test_transparent_picture_stays_png():
    im = Image.new("RGBA", (2000, 1000), (255, 0, 0, 0))
    (part,) = parse_file("a.png", png(im)).parts
    result = image_of(part)
    assert (result.format, result.mode) == ("PNG", "RGBA")
    assert result.size == (1568, 784)


@pytest.mark.parametrize("mode", ["RGB", "RGBA", "P", "1", "L", "LA"])
def test_opaque_png_becomes_jpeg(mode: str):
    im = Image.new("RGB", (40, 40), (255, 255, 255)).convert(mode)
    (part,) = parse_file("a.png", png(im)).parts
    result = image_of(part)
    assert result.format == "JPEG"
    assert min(pixel(result, 20, 20)) > 250


def test_16_bit_png_is_not_washed_out():
    (part,) = parse_file("a.png", png(Image.new("I;16", (40, 40), 30000))).parts
    assert pixel(image_of(part), 20, 20) == pytest.approx((117, 117, 117), abs=2)


def test_heavy_transparent_picture_fits_the_api():
    side = 1568
    noise = Image.frombytes("RGBA", (side, side), os.urandom(side * side * 4))
    (part,) = parse_file("a.png", png(noise)).parts
    assert isinstance(part, ImagePart)
    assert len(part.data) * 4 / 3 < 10_000_000  # sent as base64
    assert part.media_type == "image/jpeg"


def test_picture_bomb_is_rejected():
    def chunk(kind: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(kind + body)
        return len(body).to_bytes(4, "big") + kind + body + crc.to_bytes(4, "big")

    w, h = 10_000, 8_001  # a valid black and white picture, 1 bit per pixel
    head = w.to_bytes(4, "big") + h.to_bytes(4, "big") + bytes([1, 0, 0, 0, 0])
    rows = zlib.compress(bytes((w // 8 + 1) * h))
    data = b"\x89PNG\r\n\x1a\n" + b"".join(
        [chunk(b"IHDR", head), chunk(b"IDAT", rows), chunk(b"IEND", b"")]
    )
    assert len(data) < 100_000
    assert code_of("a.png", data) == "FILE_BROKEN"


@pytest.mark.filterwarnings("error::PIL.Image.DecompressionBombWarning")
def test_photo_of_108_megapixels():
    """Read at a reduced size, which costs little unless the file is progressive."""
    photo = Image.new("L", (12_000, 9_000), 100)
    for progressive in (False, True):
        out = io.BytesIO()
        photo.save(out, "JPEG", progressive=progressive)
        if progressive:
            assert code_of("a.jpg", out.getvalue()) == "FILE_BROKEN"
        else:
            (part,) = parse_file("a.jpg", out.getvalue()).parts
            assert image_of(part).size == (1568, 1176)


def test_broken_picture():
    data = jpeg((300, 400))
    assert code_of("a.jpg", data[: len(data) // 2]) == "FILE_BROKEN"
    assert code_of("a.png", b"\x89PNG\r\n\x1a\n") == "FILE_BROKEN"


# --- any file --------------------------------------------------------------


def test_wrong_extension_is_detected_by_content():
    assert text_of(parse_file("cv.txt", pdf([LONG]))) == LONG
    assert text_of(parse_file("cv.pdf", docx(p("text")))) == "text"
    (part,) = parse_file("photo.png", jpeg()).parts
    assert image_of(part).size == (300, 400)


def test_file_kind():
    assert file_kind("cv.txt", pdf([LONG])) == "pdf"
    assert file_kind("x", docx(p("text"))) == "docx"
    assert file_kind("x", jpeg()) == "jpg"
    assert file_kind("x.TXT", b"text") == "txt"


def test_exe_is_unsupported():
    exe = b"MZ\x90\x00\x03\x00\x00\x00" + bytes(range(256)) * 4
    assert code_of("setup.exe", exe) == "FILE_UNSUPPORTED"
    assert code_of("setup.txt", exe) == "FILE_UNSUPPORTED"
    assert code_of("setup", exe) == "FILE_UNSUPPORTED"


def test_other_office_files_are_unsupported():
    book = {"xl/workbook.xml": "<workbook/>"}
    assert code_of("a.xlsx", archive(book)) == "FILE_UNSUPPORTED"
    book["_rels/.rels"] = rels("xl/workbook.xml")
    assert code_of("a.xlsx", archive(book)) == "FILE_UNSUPPORTED"


def test_empty_file_and_empty_docx():
    assert code_of("a.txt", b"") == "FILE_EMPTY"
    assert code_of("a.pdf", b"") == "FILE_EMPTY"
    assert code_of("a.md", b"\xef\xbb\xbf \r\n\t") == "FILE_EMPTY"
    assert code_of("a.docx", docx("<w:p/><w:p/>")) == "FILE_EMPTY"


def test_too_big():
    assert code_of("a.txt", b" " * (MAX_FILE_BYTES + 1)) == "FILE_TOO_BIG"


def test_document_tokens():
    doc = parse_file("mixed.pdf", pdf([LONG, None]))
    assert document_tokens(doc) == estimate_tokens(LONG) + image_tokens(1109, 1568)


def test_errors_and_log_say_nothing_about_the_file(caplog):
    with caplog.at_level(logging.DEBUG):
        for data in (docx("SecretText<w:p>"), b"%PDF-SecretText", jpeg()[:300]):
            with pytest.raises(FileError) as e:
                parse_file("SecretName.docx", data)
            assert str(e.value) == "FILE_BROKEN"
    assert "Secret" not in caplog.text


def test_heavy_libraries_load_on_first_use():
    code = (
        "import sys, suflyor_engine.adapters.files.parse,"
        " suflyor_engine.adapters.storage.profiles;"
        "print([m for m in ('PIL', 'pypdfium2') if m in sys.modules])"
    )
    run = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60
    )
    assert run.stdout.strip() == "[]", run.stderr
