"""The user's files (PDF, DOCX, text, pictures) turned into text and images for the prompt.

The files are untrusted input: everything read from them is bounded, and any
failure inside a decoder becomes a FileError."""

from __future__ import annotations

import codecs
import io
import itertools
import logging
import os
import re
import threading
import unicodedata
import zipfile
import zlib
from collections.abc import Iterable
from contextlib import closing
from typing import TYPE_CHECKING, Literal, get_args
from xml.parsers import expat

from suflyor_engine.core.answer_errors import log_crash
from suflyor_engine.core.llm_types import ContentPart, ImagePart, TextPart
from suflyor_engine.core.profile import (
    MAX_TOKENS,
    Document,
    estimate_tokens,
    image_tokens,
)

if TYPE_CHECKING:  # both are loaded on first use: the engine must start fast
    import pypdfium2 as pdfium
    from PIL import Image

log = logging.getLogger(__name__)

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_PAGE_IMAGES = 40
MAX_IMAGE_EDGE = 1568

_MAX_PDF_PAGES = 2000
_MIN_PAGE_CHARS = 20  # a page with less text than this is taken as a scan
_MAX_XML_BYTES = 50 * 1024 * 1024
_MAX_PIXELS = 80_000_000
_MAX_PNG_BYTES = 7 * 1024 * 1024  # Claude takes up to 10 MB per image, in base64
_JPEG_QUALITY = 85
# More characters than this are over MAX_TOKENS in any language.
_MAX_CHARS = MAX_TOKENS * 7 // 2

FileKind = Literal["pdf", "docx", "png", "jpg", "txt", "md"]
FILE_KINDS: tuple[FileKind, ...] = get_args(FileKind)

_ZIP = b"PK\x03\x04"
_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # old .doc, and DOCX with a password
_OLE_ENCRYPTED = "EncryptedPackage".encode("utf-16-le")
_DOCX_XML = "word/document.xml"

# What the standard decoders and Pillow raise on a damaged file.
_DAMAGED = (
    OSError,
    EOFError,
    ValueError,
    SyntaxError,
    NotImplementedError,
    zlib.error,
    zipfile.BadZipFile,
    expat.ExpatError,
)

# Control characters, halves of surrogate pairs and non-characters: useless to the
# model, and some of them cannot be stored or sent as JSON.
_JUNK = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]")

# pdfium puts these in place of a hyphen at the end of a line (and of the line break).
_PDF_HYPHEN = re.compile("[\x02\ufffe]")

_pdfium_lock = threading.Lock()  # pdfium must not be called from two threads at once


class FileError(Exception):
    """The file cannot be used. `code` is the error code of the protocol; nothing
    from the file, its name included, is in the message."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def file_kind(name: str, data: bytes) -> FileKind:
    """What the file really is: by its content, only plain text by its extension."""
    ext = os.path.splitext(name)[1].lower()
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    # readers accept a PDF header that is not at the very beginning
    if data.startswith(b"%PDF-") or (ext == ".pdf" and b"%PDF-" in data[:1024]):
        return "pdf"
    if data.startswith(_ZIP):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if _DOCX_XML in z.namelist():
                return "docx"
        raise FileError("FILE_UNSUPPORTED")
    if data.startswith(_OLE):
        locked = _OLE_ENCRYPTED in data
        raise FileError("FILE_PASSWORD" if locked else "FILE_UNSUPPORTED")
    if ext == ".txt":
        return "txt"
    if ext == ".md":
        return "md"
    if ext in (".pdf", ".docx", ".png", ".jpg", ".jpeg"):
        raise FileError("FILE_BROKEN")
    raise FileError("FILE_UNSUPPORTED")


def parse_file(name: str, data: bytes) -> Document:
    if len(data) > MAX_FILE_BYTES:
        raise FileError("FILE_TOO_BIG")
    if not data:
        raise FileError("FILE_EMPTY")
    try:
        return Document(name, _parse(file_kind(name, data), data))
    except FileError:
        raise
    except _DAMAGED as e:
        log.warning("cannot read a file: %s", type(e).__name__)
        raise FileError("FILE_BROKEN") from None
    except Exception as e:  # a decoder may raise anything on a damaged file
        log_crash("cannot read a file", e)
        raise FileError("FILE_BROKEN") from None


def document_tokens(document: Document) -> int:
    """Tokens the document adds to a prompt."""
    total = 0
    for part in document.parts:
        if isinstance(part, TextPart):
            total += estimate_tokens(part.text)
        else:
            from PIL import Image

            with Image.open(io.BytesIO(part.data)) as image:
                total += image_tokens(*image.size)
    return total


def _parse(kind: FileKind, data: bytes) -> tuple[ContentPart, ...]:
    if kind == "pdf":
        return _parse_pdf(data)
    if kind in ("png", "jpg"):
        return (_parse_picture(data),)
    text = _clean(_docx_text(data) if kind == "docx" else _decode(data))
    if len(text) > _MAX_CHARS:
        raise FileError("PROFILE_TOO_BIG")
    if not _has_text(text):
        raise FileError("FILE_EMPTY")
    return (TextPart(text),)


# --- text ------------------------------------------------------------------


def _decode(data: bytes) -> str:
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        text = data.decode("utf-16", errors="replace")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1251", errors="replace")
    if "\0" in text:  # a program or another binary file named .txt
        raise FileError("FILE_UNSUPPORTED")
    return text


def _clean(text: str) -> str:
    return _JUNK.sub("", text.replace("\r\n", "\n").replace("\r", "\n")).strip()


def _has_text(text: str, at_least: int = 1) -> bool:
    """Enough characters that mean something: not spaces, not the private codes a
    PDF without a character map gives."""
    meaningful = (
        c for c in text if c != "\ufffd" and unicodedata.category(c)[0] not in "CZ"
    )
    return sum(1 for _ in itertools.islice(meaningful, at_least)) == at_least


# --- PDF -------------------------------------------------------------------


def _parse_pdf(data: bytes) -> tuple[ContentPart, ...]:
    with _pdfium_lock:
        import pypdfium2 as pdfium
        import pypdfium2.raw as pdfium_c

        try:
            pdf = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as e:
            locked = e.err_code in (
                pdfium_c.FPDF_ERR_PASSWORD,
                pdfium_c.FPDF_ERR_SECURITY,
            )
            log.warning("cannot open a PDF: pdfium error %s", e.err_code)
            raise FileError("FILE_PASSWORD" if locked else "FILE_BROKEN") from None
        with pdf:
            pages = _read_pages(pdf)
    parts = _join_texts(pages)
    if not parts:
        raise FileError("FILE_EMPTY")
    return parts


def _read_pages(pdf: pdfium.PdfDocument) -> list[str | ImagePart]:
    """The text of every page, or its picture if it has no text."""
    if len(pdf) > _MAX_PDF_PAGES:
        raise FileError("PROFILE_TOO_BIG")
    pages: list[str | ImagePart] = []
    chars = rendered = skipped = 0
    for number in range(len(pdf)):
        with closing(pdf[number]) as page:
            with closing(page.get_textpage()) as textpage:
                text = _clean(_PDF_HYPHEN.sub("-", textpage.get_text_bounded()))
            if _has_text(text, _MIN_PAGE_CHARS):
                pages.append(text)
                chars += len(text)
                if chars > _MAX_CHARS:
                    raise FileError("PROFILE_TOO_BIG")
            elif rendered < MAX_PAGE_IMAGES:
                rendered += 1
                picture = _render(page)
                if picture is not None:
                    pages.append(picture)
            else:
                skipped += 1
    if skipped:
        pages.append(f"[ещё {skipped} страниц без текста не вошли]")
    return pages


def _render(page: pdfium.PdfPage) -> ImagePart | None:
    """None for a blank page."""
    # render() rounds up: without the margin the long side may get one pixel more
    scale = (MAX_IMAGE_EDGE - 0.001) / max(page.get_size())
    with closing(page.render(scale=scale, rev_byteorder=True)) as bitmap:
        image = bitmap.to_pil().convert("RGB")
    if image.getcolors(1):  # None if there is more than one color
        return None
    return _jpeg(image)


def _join_texts(pages: Iterable[str | ImagePart]) -> tuple[ContentPart, ...]:
    """Neighbouring text pages become one part."""
    parts: list[ContentPart] = []
    for is_text, group in itertools.groupby(pages, lambda x: isinstance(x, str)):
        if is_text:
            parts.append(TextPart("\n\n".join(x for x in group if isinstance(x, str))))
        else:
            parts.extend(x for x in group if isinstance(x, ImagePart))
    return tuple(parts)


# --- DOCX ------------------------------------------------------------------

_W = (
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "http://purl.oclc.org/ooxml/wordprocessingml/main",  # "Strict Open XML"
)
_MATH_TEXT = "http://schemas.openxmlformats.org/officeDocument/2006/math t"
_FALLBACK = "http://schemas.openxmlformats.org/markup-compatibility/2006 Fallback"
# Old versions of the text, and positions of tab stops (named like a tab itself).
_SKIPPED = {"del", "moveFrom", "pPrChange", "tabs"}


def _docx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        info = z.getinfo(_DOCX_XML)
        if info.flag_bits & 1:
            raise FileError("FILE_PASSWORD")
        with z.open(info) as f:
            xml = f.read(_MAX_XML_BYTES + 1)  # the size in the header may be a lie
    if len(xml) > _MAX_XML_BYTES:
        raise FileError("FILE_BROKEN")
    return _DocxReader().read(xml)


class _DocxReader:
    """Reads the XML as a stream: a tree of it would take many times its size."""

    def __init__(self) -> None:
        self._blocks: list[list[str]] = [[]]  # the body, then every open table cell
        self._rows: list[list[str]] = []  # cells of every open table row
        self._paragraphs: list[list[str]] = []  # pieces; a text box nests them
        self._list_level = 0
        self._list_id = "0"
        self._in_text = False
        self._skip_depth = 0
        self._chars = 0

    def read(self, xml: bytes) -> str:
        parser = expat.ParserCreate(namespace_separator=" ")
        parser.buffer_text = True
        parser.StartDoctypeDeclHandler = self._doctype
        parser.StartElementHandler = self._start
        parser.EndElementHandler = self._end
        parser.CharacterDataHandler = self._text
        parser.Parse(xml, True)
        return "\n".join(self._blocks[0])

    def _doctype(self, *_: object) -> None:
        """DOCX has no DTD; without one there are no entities to expand or load."""
        raise FileError("FILE_BROKEN")

    def _start(self, tag: str, attrs: dict[str, str]) -> None:
        namespace, _, name = tag.rpartition(" ")
        word = namespace in _W
        if self._skip_depth or tag == _FALLBACK or (word and name in _SKIPPED):
            self._skip_depth += 1
            return
        if tag == _MATH_TEXT:
            self._in_text = True
        if not word:
            return
        if name == "p":
            self._paragraphs.append([])
        elif name == "t":
            self._in_text = True
        elif name == "tab":
            self._paragraphs[-1].append("\t")
        elif name in ("br", "cr"):
            self._paragraphs[-1].append("\n")
        elif name == "noBreakHyphen":
            self._paragraphs[-1].append("-")
        elif name == "tr":
            self._rows.append([])
        elif name == "tc":
            self._blocks.append([])
        elif name == "numPr":
            self._list_level, self._list_id = 0, "0"
        elif name == "ilvl":
            self._list_level = min(int(attrs.get(f"{namespace} val", "0")), 8)
        elif name == "numId":
            self._list_id = attrs.get(f"{namespace} val", "0")

    def _end(self, tag: str) -> None:
        if self._skip_depth:
            self._skip_depth -= 1
            return
        if tag == _MATH_TEXT:
            self._in_text = False
        namespace, _, name = tag.rpartition(" ")
        if namespace not in _W:
            return
        if name == "p":
            self._blocks[-1].append("".join(self._paragraphs.pop()))
        elif name == "t":
            self._in_text = False
        elif name == "numPr" and self._list_id != "0":  # 0 takes the list mark away
            self._paragraphs[-1].append("  " * self._list_level + "- ")
        elif name == "tc":
            cell = " ".join(" ".join(self._blocks.pop()).split())
            self._rows[-1].append(cell)
        elif name == "tr":
            cells = self._rows.pop()
            if any(cells):
                self._blocks[-1].append(" | ".join(cells))

    def _text(self, text: str) -> None:
        if not self._in_text or self._skip_depth:
            return
        self._chars += len(text)
        if self._chars > _MAX_CHARS:
            raise FileError("PROFILE_TOO_BIG")
        self._paragraphs[-1].append(text)


# --- pictures --------------------------------------------------------------


def _parse_picture(data: bytes) -> ImagePart:
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(data), formats=("PNG", "JPEG")) as source:
        if source.width * source.height > _MAX_PIXELS:
            log.warning("a picture has too many pixels: %dx%d", *source.size)
            raise FileError("FILE_BROKEN")
        image: Image.Image = source
        transparent = source.has_transparency_data
        if source.mode.startswith("I"):  # 16 bits: a plain conversion gives white
            image = source.point(lambda v: v / 256).convert("L")
        elif source.mode in ("1", "P", "PA"):  # these cannot be resized smoothly
            image = source.convert("RGBA" if transparent else "RGB")
        image.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE))
        ImageOps.exif_transpose(image, in_place=True)
        if transparent:
            return _transparent(image.convert("RGBA"))
        return _jpeg(image.convert("RGB"))


def _transparent(image: Image.Image) -> ImagePart:
    """PNG, unless nothing in the picture is really transparent or it is too heavy."""
    from PIL import Image

    if image.getchannel("A").getextrema() != (255, 255):
        image.info.clear()  # save() would copy metadata of the original
        out = io.BytesIO()
        image.save(out, "PNG")
        if out.tell() <= _MAX_PNG_BYTES:
            return ImagePart("image/png", out.getvalue())
    white = Image.new("RGBA", image.size, "white")
    return _jpeg(Image.alpha_composite(white, image).convert("RGB"))


def _jpeg(image: Image.Image) -> ImagePart:
    out = io.BytesIO()
    image.save(out, "JPEG", quality=_JPEG_QUALITY)
    return ImagePart("image/jpeg", out.getvalue())
