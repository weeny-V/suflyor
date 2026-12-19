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
import warnings
import zipfile
import zlib
from collections.abc import Iterable
from contextlib import closing
from typing import TYPE_CHECKING, Literal, get_args
from xml.parsers import expat

import numpy as np

from suflyor_engine.adapters.files.docx import docx_text, main_part
from suflyor_engine.adapters.files.errors import MAX_CHARS, FileError
from suflyor_engine.core.answer_errors import log_crash
from suflyor_engine.core.llm_types import ContentPart, ImagePart, TextPart
from suflyor_engine.core.profile import (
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
_MAX_PAGE_DRAWS = 80  # full-size ones, with pages that turn out to be plain
_MIN_PAGE_CHARS = 20  # a page with less text than this is taken as a picture
_FULL_PAGE_CHARS = 200  # with less, a picture on the whole page is a stamped scan
_SCAN_SHARE = 0.7  # of the page under pictures
_GRID = 50  # cells along each side of a page, to measure that share
_MAX_OBJECTS = 2000  # looked through on a page to find its pictures
_PREVIEW_EDGE = 200  # enough to see whether a page is blank
_MAX_PIXELS = 80_000_000
# A baseline JPEG (what phones save) is decoded at a reduced size: 108 megapixels take
# 28 MB of memory. A progressive one is kept in memory whole: 650 MB.
_MAX_JPEG_PIXELS = 120_000_000
_MAX_PNG_BYTES = 7 * 1024 * 1024  # Claude takes up to 10 MB per image, in base64
_JPEG_QUALITY = 85
FileKind = Literal["pdf", "docx", "png", "jpg", "txt", "md"]
FILE_KINDS: tuple[FileKind, ...] = get_args(FileKind)

_ZIP = b"PK\x03\x04"
_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # old .doc, and DOCX with a password
_OLE_ENCRYPTED = "EncryptedPackage".encode("utf-16-le")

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


def file_kind(name: str, data: bytes) -> FileKind:
    """What the file really is: by its content, only plain text by its extension.
    Any Office file is "docx" here; what is not a Word document fails in parse_file."""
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
            if main_part(z):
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
    text = _clean(docx_text(data) if kind == "docx" else _decode(data))
    if len(text) > MAX_CHARS:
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
            # Letters of CP1251 almost never make valid UTF-8, so a file with many
            # valid ones is UTF-8 with a damaged place.
            text = data.decode("utf-8-sig", errors="replace")
            damaged = text.count("\ufffd")
            valid = sum(1 for c in text if c > "\x7f") - damaged
            if valid <= 4 * damaged and not data.startswith(codecs.BOM_UTF8):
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
    return _join_texts(pages)


def _read_pages(pdf: pdfium.PdfDocument) -> list[str | ImagePart]:
    """The text of every page, its picture, or both for a scan with a stamp."""
    import pypdfium2.raw as pdfium_c
    from pypdfium2 import PdfiumError

    if len(pdf) > _MAX_PDF_PAGES:
        raise FileError("PROFILE_TOO_BIG")
    pages: list[str | ImagePart] = []
    chars = pictures = draws = skipped = unread = 0
    for number in range(len(pdf)):
        try:
            with closing(pdf[number]) as page:
                text = _page_text(page)
                room = pictures < MAX_PAGE_IMAGES and draws < _MAX_PAGE_DRAWS
                if _has_text(text, _MIN_PAGE_CHARS):
                    pages.append(text)
                    chars += len(text)
                    if chars > MAX_CHARS:
                        raise FileError("PROFILE_TOO_BIG")
                    if _has_text(text, _FULL_PAGE_CHARS):
                        continue
                    if _picture_share(page) < _SCAN_SHARE:
                        continue
                elif not room:  # a page with anything on it counts, seen or not
                    skipped += pdfium_c.FPDFPage_CountObjects(page) > 0
                    continue
                elif not _picture_share(page) and _is_plain(_draw(page, _PREVIEW_EDGE)):
                    continue  # a blank page
                if not room:
                    skipped += 1
                    continue
                draws += 1
                picture = _draw(page, MAX_IMAGE_EDGE)
                if not _is_plain(picture):
                    pictures += 1
                    pages.append(_jpeg(picture))
        except PdfiumError as e:
            log.warning("page %d of a PDF is skipped: %s", number + 1, e.err_code)
            unread += 1
    if not pages:
        raise FileError("FILE_BROKEN" if unread else "FILE_EMPTY")
    if skipped:
        pages.append(f"[ещё {skipped} страниц без текста не вошли]")
    if unread:
        pages.append(f"[ещё {unread} страниц не удалось прочитать]")
    return pages


def _page_text(page: pdfium.PdfPage) -> str:
    with closing(page.get_textpage()) as textpage:
        return _clean(_PDF_HYPHEN.sub("-", textpage.get_text_bounded()))


def _picture_share(page: pdfium.PdfPage) -> float:
    """How much of the page is under pictures. Counted on a grid: a scan may be cut
    into strips, and pictures may lie on top of each other."""
    import pypdfium2.raw as pdfium_c

    left, bottom, right, top = page.get_bbox()
    covered = np.zeros((_GRID, _GRID), dtype=bool)
    for obj in itertools.islice(page.get_objects(), _MAX_OBJECTS):
        if pdfium_c.FPDFPageObj_GetType(obj) != pdfium_c.FPDF_PAGEOBJ_IMAGE:
            continue
        x0, y0, x1, y1 = obj.get_bounds()
        form = obj.container
        while form is not None:  # the bounds are in coordinates of the form
            x0, y0, x1, y1 = form.get_matrix().on_rect(x0, y0, x1, y1)
            form = form.container
        columns = slice(_grid_line(x0, left, right), _grid_line(x1, left, right))
        rows = slice(_grid_line(y0, bottom, top), _grid_line(y1, bottom, top))
        covered[rows, columns] = True
    return float(covered.mean())


def _grid_line(value: float, low: float, high: float) -> int:
    return round(min(max((value - low) / (high - low), 0), 1) * _GRID)


def _draw(page: pdfium.PdfPage, edge: int) -> Image.Image:
    # render() rounds up: without the margin the long side may get one pixel more
    scale = (edge - 0.001) / max(page.get_size())
    with closing(page.render(scale=scale, rev_byteorder=True)) as bitmap:
        return bitmap.to_pil().convert("RGB")


def _is_plain(image: Image.Image) -> bool:
    return image.getcolors(1) is not None  # None: more than one color


def _join_texts(pages: Iterable[str | ImagePart]) -> tuple[ContentPart, ...]:
    """Neighbouring text pages become one part."""
    parts: list[ContentPart] = []
    for is_text, group in itertools.groupby(pages, lambda x: isinstance(x, str)):
        if is_text:
            parts.append(TextPart("\n\n".join(x for x in group if isinstance(x, str))))
        else:
            parts.extend(x for x in group if isinstance(x, ImagePart))
    return tuple(parts)


# --- pictures --------------------------------------------------------------


def _parse_picture(data: bytes) -> ImagePart:
    from PIL import Image, ImageOps

    # Pillow would print it to stderr; the size is checked below
    warnings.simplefilter("ignore", Image.DecompressionBombWarning)
    with Image.open(io.BytesIO(data), formats=("PNG", "JPEG")) as source:
        whole = source.format == "PNG" or "progressive" in source.info
        limit = _MAX_PIXELS if whole else _MAX_JPEG_PIXELS
        if source.width * source.height > limit:
            log.warning("a picture has too many pixels: %dx%d", *source.size)
            raise FileError("FILE_BROKEN")
        image: Image.Image = source
        transparent = source.has_transparency_data
        if source.mode.startswith("I"):  # 16 bits: a plain conversion gives white
            image = source.point(lambda v: v / 256).convert("L")
        elif source.mode in ("1", "P", "PA"):  # these cannot be resized smoothly
            image = source.convert("RGBA" if transparent else "RGB")
        image.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE))  # decodes a JPEG reduced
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
