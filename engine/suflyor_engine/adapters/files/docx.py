"""Text of a DOCX: a ZIP archive with the document as XML inside.

Nothing is unpacked to the disk, and both the size and the nesting of the XML are
limited. Damage shows as an exception of `zipfile` or `expat`."""

from __future__ import annotations

import io
import zipfile
from xml.parsers import expat

from suflyor_engine.adapters.files.errors import MAX_CHARS, FileError

_PACKAGE = "_rels/.rels"
_USUAL_PART = "word/document.xml"
_MAX_PACKAGE_BYTES = 1024 * 1024
_MAX_XML_BYTES = 50 * 1024 * 1024
# Open paragraphs, rows or cells. Word itself nests tables less deep than this, and
# the text of a cell is copied once per level.
_MAX_NESTING = 50
_MAX_DEPTH = 1000  # of any elements: the parser keeps every open one in memory

_W = (
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "http://purl.oclc.org/ooxml/wordprocessingml/main",  # "Strict Open XML"
)
_MATH_TEXT = "http://schemas.openxmlformats.org/officeDocument/2006/math t"
_FALLBACK = "http://schemas.openxmlformats.org/markup-compatibility/2006 Fallback"
# Old versions of the text, and positions of tab stops (named like a tab itself).
_SKIPPED = {"del", "moveFrom", "pPrChange", "tabs"}
_CHARACTERS = {"tab": "\t", "ptab": "\t", "br": "\n", "cr": "\n", "noBreakHyphen": "-"}


def main_part(archive: zipfile.ZipFile) -> str | None:
    """The name of the document inside an Office file. It is usually the same, but
    Word Online saves `word/document2.xml`. None: not an Office file."""
    names = set(archive.namelist())
    if _PACKAGE in names:
        target = _package_target(_read_entry(archive, _PACKAGE, _MAX_PACKAGE_BYTES))
        if target in names:  # so it can only be inside the archive
            return target
    return _USUAL_PART if _USUAL_PART in names else None


def docx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        part = main_part(archive)
        if part is None:
            raise FileError("FILE_UNSUPPORTED")
        xml = _read_entry(archive, part, _MAX_XML_BYTES)
    return _DocumentReader().read(xml)


def _read_entry(archive: zipfile.ZipFile, name: str, limit: int) -> bytes:
    info = archive.getinfo(name)
    if info.flag_bits & 1:
        raise FileError("FILE_PASSWORD")
    with archive.open(info) as f:
        content = f.read(limit + 1)  # the size in the header may be a lie
    if len(content) > limit:
        raise FileError("FILE_BROKEN")
    return content


def _parser() -> expat.XMLParserType:
    def refuse(*_: object) -> None:
        raise FileError("FILE_BROKEN")

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.buffer_text = True
    # Office files have no DTD; without one there are no entities to expand or load.
    parser.StartDoctypeDeclHandler = refuse
    return parser


def _package_target(xml: bytes) -> str | None:
    """Where the package says its main part is."""
    targets: list[str] = []

    def start(tag: str, attrs: dict[str, str]) -> None:
        if (
            tag.endswith(" Relationship")
            and attrs.get("Type", "").endswith("/officeDocument")
            and attrs.get("TargetMode") != "External"
        ):
            targets.append(attrs.get("Target", ""))

    parser = _parser()
    parser.StartElementHandler = start
    parser.Parse(xml, True)
    return targets[0].removeprefix(".").removeprefix("/") if targets else None


class _DocumentReader:
    """Reads the XML as a stream: a tree of it would take many times its size.
    Pieces in places where Word does not put them are ignored."""

    def __init__(self) -> None:
        self._blocks: list[list[str]] = [[]]  # the body, then every open table cell
        self._rows: list[list[str]] = []  # cells of every open table row
        self._paragraphs: list[list[str]] = []  # pieces; a text box nests them
        self._list_level = 0
        self._list_id = "0"
        self._in_text = False
        self._depth = 0
        self._skip_depth = 0
        self._chars = 0

    def read(self, xml: bytes) -> str:
        parser = _parser()
        parser.StartElementHandler = self._start
        parser.EndElementHandler = self._end
        parser.CharacterDataHandler = self._text
        parser.Parse(xml, True)
        return "\n".join(self._blocks[0])

    def _start(self, tag: str, attrs: dict[str, str]) -> None:
        namespace, _, name = tag.rpartition(" ")
        word = namespace in _W
        self._depth += 1
        if self._depth == 1 and not (word and name == "document"):
            raise FileError("FILE_UNSUPPORTED")  # a spreadsheet or a presentation
        if self._depth > _MAX_DEPTH:
            raise FileError("FILE_BROKEN")
        if self._skip_depth or tag == _FALLBACK or (word and name in _SKIPPED):
            self._skip_depth += 1
            return
        if tag == _MATH_TEXT:
            self._in_text = True
        if not word:
            return
        if name == "p":
            self._open(self._paragraphs)
        elif name == "tr":
            self._open(self._rows)
        elif name == "tc":
            self._open(self._blocks)
        elif name == "t":
            self._in_text = True
        elif name in _CHARACTERS:
            self._add(_CHARACTERS[name])
        elif name == "numPr":
            self._list_level, self._list_id = 0, "0"
        elif name == "ilvl":
            level = attrs.get(f"{namespace} val", "")
            self._list_level = int(level) if level in tuple("012345678") else 0
        elif name == "numId":
            self._list_id = attrs.get(f"{namespace} val", "0")

    def _end(self, tag: str) -> None:
        self._depth -= 1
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
            self._add("  " * self._list_level + "- ")
        elif name == "tc":
            cell = " ".join(" ".join(self._blocks.pop()).split())
            if self._rows:
                self._rows[-1].append(cell)
        elif name == "tr":
            cells = self._rows.pop()
            if any(cells):
                self._blocks[-1].append(" | ".join(cells))

    def _text(self, text: str) -> None:
        if not self._in_text or self._skip_depth:
            return
        self._chars += len(text)
        if self._chars > MAX_CHARS:
            raise FileError("PROFILE_TOO_BIG")
        self._add(text)

    def _open(self, stack: list[list[str]]) -> None:
        if len(stack) >= _MAX_NESTING:
            raise FileError("FILE_BROKEN")
        stack.append([])

    def _add(self, piece: str) -> None:
        if self._paragraphs:
            self._paragraphs[-1].append(piece)
