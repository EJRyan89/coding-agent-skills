"""The text of a Word document or PDF a pull request changes, so its reviewers read the change as they read Markdown.

A `.docx` is a zip package of XML parts, which the standard library reads. Its bytes are the pull request author's,
so the package and its XML are refused before parsing whenever they could make the reader leave the package, fetch
anything, expand without bound, or read a part twice, and an XML namespace longer than `xml_reader` takes is refused
as the parser reaches it; see `ExtractionRefused`.

Each extracted line starts with its place in the document, `[P<n>]` for the body's n-th block (a paragraph or a
whole table, every paragraph counted, empty ones included) and `[P<n> R<r>]` for a table's r-th row, so a finding on
a line points back into the document. Tracked changes stay in the line of the paragraph or row that holds them, as
`{+inserted+}` and `[-deleted-]`, one to the mark that ends a paragraph as `¶`, and one to a whole table cell or row as
`[cell]` or `[row]`. A symbol is shown as its character code and font, an equation as its text and its
structure, and a field that draws either as its code, each in the line that holds it; any of them, or text that is not
blank, outside every paragraph and table cell refuses the document.

The standard library cannot read a PDF's text, so a `.pdf` is read by `pdftotext`, an optional tool: absent, the
document is refused with a reason that names it, so the review is incomplete rather than silently partial. It is given
the bytes as a throwaway file under the system temporary directory, no stdin, and a time limit, and its output is
read no further than the extraction limit, and asked to keep the text in the order the PDF draws it, so the two
families that ship it, Xpdf and Poppler, each read one line per line of text. Their lines can still differ where one
line's pieces are drawn apart, such as a raised suffix, which Poppler may put on a line of its own. Before writing
document bytes, the shared provider policy probes, with no input, each `pdftotext` ejryan89-skill-core's locator finds,
in its search order, and takes the first it accepts, the one `deploy.py check` reports, then extraction uses that
checked path; when it accepts none, the refusal names each one it passed over and leaves a gap. This is not sandboxing.
Each line starts with `[p<page> l<line>]`, the line counted among the page's lines that hold text.
"""

from __future__ import annotations

import difflib
import io
import lzma
import re
import subprocess
import sys
import tempfile
import zipfile
import zlib
from array import array
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path, PurePosixPath
from typing import override
from xml.parsers import expat

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import private_folder
import whole_number
from bounded_process import streaming
from executable_locator import find_executables
from flat_text import flat_text
from pdf_tool import PdfToolRefused, install_text, probe_pdftotext, select_pdftotext
from process_exit import stated_exit
from text_lines import text_lines
from xml_reader import LONG_NAMESPACE, XmlRefused, declares_long_namespace

DOCUMENT_FORMATS = {".docx": "docx", ".pdf": "pdf"}
# The other documents the design-review specialist reviews: Markdown and plain-text markup, matched by suffix, ignoring
# case.
DESIGN_SUFFIXES = frozenset({".md", ".markdown", ".txt", ".rst", ".adoc"})
# The suffixes of a file read as prose and not as code, ignoring case.
PROSE_SUFFIXES = DESIGN_SUFFIXES | {".mdx"}
# A PDF is extracted whether or not the snapshot's NUL test finds it binary: one written without compressed streams
# holds no NUL byte, and its bytes are page-description operators, not the text a reader sees.
EXTRACTED_WHEN_TEXT = frozenset({"pdf"})
PDFTOTEXT = "pdftotext"
# From starting pdftotext to its last byte of output, for one document.
PDF_EXTRACTION_SECONDS = 60.0
# How long a pdftotext stopped at the extraction limit gets to exit by itself before it is killed.
PDF_EXIT_SECONDS = 5.0
# A Word document holds tens of parts; a package with thousands is not one.
MAX_DOCUMENT_MEMBERS = 2_000
# The most any one part is decompressed to, counted as it is read, never from the size the package declares.
MAX_DOCUMENT_PART_BYTES = 16 * 1024 * 1024
# The extracted text, as the snapshot's per-file limit for an unchanged file.
MAX_EXTRACTED_BYTES = 1024 * 1024
MAX_HEADING_CHARACTERS = 80
DIFF_CONTEXT = 3
# The most steps the shortest edit search takes between a diff's anchored ends before difflib matches those lines
# instead. It takes about three million a second, so this bounds it near two-thirds of a second, twice what a
# 2,000-row table of identical rows with every third row changed needs.
MATCH_STEPS = 2_000_000
MAIN_PART = "word/document.xml"
STYLES_PART = "word/styles.xml"
NUMBERING_PART = "word/numbering.xml"
WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main "
MATH = "http://schemas.openxmlformats.org/officeDocument/2006/math "
# The namespaces Strict Open XML, one of the formats Word saves, gives the same names, each read as its usual one.
STRICT_NAMESPACES = {
    "http://purl.oclc.org/ooxml/wordprocessingml/main ": WORD,
    "http://purl.oclc.org/ooxml/officeDocument/math ": MATH,
}
# The root element of each part the reader takes.
ROOTS = {MAIN_PART: WORD + "document", STYLES_PART: WORD + "styles", NUMBERING_PART: WORD + "numbering"}
# The levels a list has; a numbering part's level past them is no level of a list.
LIST_LEVELS = 9
# Each element that tracks a change, and the markers its text stands between.
CHANGES = {
    WORD + "ins": ("{+", "+}"),
    WORD + "moveTo": ("{+", "+}"),
    WORD + "cellIns": ("{+", "+}"),
    WORD + "del": ("[-", "-]"),
    WORD + "moveFrom": ("[-", "-]"),
    WORD + "cellDel": ("[-", "-]"),
}
# What a tracked change to each of these as a whole shows, which its properties hold and no run does: the mark that ends
# a paragraph, whose deletion joins it to the next one, and a table's cell or row, whatever its text is marked as.
WHOLES = {"p": "¶", "tc": "[cell]", "tr": "[row]"}
RUNS = frozenset({WORD + "r", MATH + "r"})
TEXTS = frozenset({WORD + "t", WORD + "delText", MATH + "t"})
INSTRUCTIONS = frozenset({WORD + "instrText", WORD + "delInstrText"})
SYMBOL_EXTENDED = "http://schemas.microsoft.com/office/word/2015/wordml/symex "
# Each element that shows a character of a named font, and the namespace of its attributes: the later one is for a
# character code past four digits, such as an emoji's.
SYMBOLS = {WORD + "sym": WORD, SYMBOL_EXTENDED + "symEx": SYMBOL_EXTENDED}
EQUATION = MATH + "oMath"
# The kinds of field that draw what their code says, which their stored result may not hold.
DRAWN_FIELDS = frozenset({"SYMBOL", "EQ"})
# What a field's code starts with: the word that names its kind, or the one character of a code that starts with none,
# such as a formula's `=`.
FIELD_NAME = re.compile(r"\s*([A-Za-z]+|\S)")
SYMBOL_FIELD = re.compile(r"\s*SYMBOL\s+(?:0x([0-9a-f]{1,6})|([0-9]{1,7}))(?!\S)", re.IGNORECASE)
FIELD_FONT = re.compile(r'\\f\s*(?:"([^"]*)"|([^\s"\\]+))', re.IGNORECASE)
# Where a symbol font keeps the characters a code of one byte names.
SYMBOL_FONT_CHARACTERS = 0xF000
# The elements a tracked formatting change keeps the former properties in, which are not the document's now.
FORMER_PROPERTIES = frozenset(
    WORD + name
    for name in (
        "numberingChange",
        "pPrChange",
        "rPrChange",
        "sectPrChange",
        "tblGridChange",
        "tblPrChange",
        "tblPrExChange",
        "tcPrChange",
        "trPrChange",
    )
)
# Markup compatibility: a fallback repeats its choice's content for older readers, so its text would be read twice.
FALLBACK = "http://schemas.openxmlformats.org/markup-compatibility/2006 Fallback"
LABEL = re.compile(r"\[(?:P(\d+)(?: R(\d+))?|p(\d+) l(\d+))\] ")
HEADING_STYLE = re.compile(r"heading ([1-9])")
# HEADING_MARKER reads back only the headings `_Body` itself writes, in the one shape it writes them, so it reads no
# author's Markdown, which markdown_sections owns.
LANGUAGE_READER_ALLOWED = {
    "HEADING_MARKER": "reads only a heading `_Body` itself wrote, `#`s and one space, never an author's Markdown",
}
# A heading's line as `_Body` writes it: a `#` for each level, then one space. Body text that would start with `#` is
# escaped with a backslash, as Markdown escapes it, so this shape is a heading's alone.
HEADING_MARKER = re.compile(r"#{1,6} ")
HASH_FIRST = re.compile(r"\\*#")
# A tracked change that adds or removes nothing but a space, as `_Body` writes one, and what is left of it.
EMPTY_CHANGES = {"{++}": "", "[--]": "", "{+ +}": " ", "[- -]": " "}
XML_ENCODING = re.compile(r"""<\?xml[^>]*?\bencoding\s*=\s*["']([^"']*)["']""")
DECLARATION = re.compile(rb"<!(?:doctype|entity)", re.IGNORECASE)
EXTRACTED_NOTES = {
    "docx": (
        "extracted: the text of this Word document, one line per paragraph or table row, each starting with its "
        "place in the document: [P<paragraph>] or [P<paragraph> R<table row>]; tracked changes show as "
        "{{+inserted+}} and [-deleted-], one to the mark that ends a paragraph as ¶, one to a whole table cell or "
        "row as [cell] or [row], and one to a part of an equation as its name and (), a symbol as [symbol <code> of"
        " font <name>], its character code in that font, an equation as [equation ...], its text and its structure "
        "by Office Math's element names, and a field that draws either as [field <code>], its code; not extracted: "
        "headers, footers, footnotes, endnotes, comments, link targets, images, charts, diagrams, drawn text "
        "outside a text box, the code of any other field, what a field shows but stores no result for, such as a "
        "button's text or a form field's choice, and embedded objects and files"
    ),
    "pdf": (
        "extracted: the text of this PDF as pdftotext reads it, one line per line of text in the order the PDF draws "
        "it, each starting with its place in the document: [p<page> l<line>], counting the page's lines that hold "
        "text; the snapshot holds it at {held}, since a file named .pdf is read as a PDF"
    ),
}
UNCHANGED_NOTE = "; no line of its text differs, so the change is to formatting, images, or parts not extracted"
REPLACED_NOTE = "; the new version is not a Word document, so its lines are the file's own and start with no place"
# The same of a document a file that is none replaced, whose own text is the document's, or is none as it is.
SAME_TEXT_NOTE = "; no line of the document's text differs from the new file's"
NO_TEXT_NOTE = "; the document held no text, and a file with no text took its place"
NO_BASE_NOTE = "; the base version could not be extracted ({reason}), so every line shows as added"
# What reading a hostile package can raise: a damaged archive, an unsupported or corrupt compression, a cut stream.
PACKAGE_ERRORS = (
    zipfile.BadZipFile,
    zipfile.LargeZipFile,
    NotImplementedError,
    EOFError,
    OSError,
    zlib.error,
    lzma.LZMAError,
)


_Start = Callable[[str, dict[str, str]], None]
_End = Callable[[str], None]
_Text = Callable[[str], None]


# The presence reads and removals here that read a path they cannot stat, list, or remove as nothing there,
# each with why that is the answer it should give.
PRESENCE_ALLOWED = {
    "_pdftotext": "a throwaway folder under the temporary directory holding a copy of the PDF; nothing reads it after "
    "the extraction",
}


class ExtractionRefused(ValueError):
    """A document whose text is not extracted, with the reason, which names no part of its content."""


def document_format(path: str) -> str | None:
    """The format whose text the snapshot extracts from a changed file at `path`, by its suffix ignoring case."""
    dot = path.rfind(".")
    return None if dot == -1 or "/" in path[dot:] else DOCUMENT_FORMATS.get(path[dot:].casefold())


def reviewed_by_design(relative: str) -> bool:
    """Whether the design-review specialist reviews a document at `relative`, by its suffix ignoring case."""
    return document_format(relative) is not None or PurePosixPath(relative).suffix.lower() in DESIGN_SUFFIXES


def is_prose(path: str) -> bool:
    """Whether the file at a repository path is read as prose and not as code, by its suffix."""
    return PurePosixPath(path).suffix.lower() in PROSE_SUFFIXES


def extract(form: str, content: bytes) -> bytes:
    """The extracted text of a document in format `form`, as UTF-8 lines each ending in LF.

    Every failure to extract it is an `ExtractionRefused`, so each caller refuses that one document and goes on. A
    failure the readers below do not name is refused by its type alone, since its message may quote the document.
    """
    try:
        lines = _extracted_lines(form, content)
    except ExtractionRefused:
        raise
    except Exception as exc:
        raise ExtractionRefused(f"its text could not be read ({type(exc).__name__})") from exc
    text = "".join(f"[{label}] {line}\n" for label, line in lines).encode("utf-8")
    if len(text) > MAX_EXTRACTED_BYTES:
        raise _too_long()
    return text


def _too_long() -> ExtractionRefused:
    return ExtractionRefused(f"its text is over {_size(MAX_EXTRACTED_BYTES)}")


def _extracted_lines(form: str, content: bytes) -> list[tuple[str, str]]:
    if form == "docx":
        return extract_docx(content)
    if form == "pdf":
        return extract_pdf(content)
    raise ExtractionRefused(f"no extraction for {form}")


def extract_docx(content: bytes) -> list[tuple[str, str]]:
    """Each block or table row of a `.docx` that holds text, as (label, text), in document order."""
    package = _open_package(content)
    with package:
        document = _read_part(package, MAIN_PART)
        if document is None:
            raise ExtractionRefused(f"the package has no {MAIN_PART}")
        # Each part is checked before it is parsed, and the document before any other part is.
        document = _checked(document, MAIN_PART)
        styles = _read_part(package, STYLES_PART)
        numbering = partial(_read_part, package, NUMBERING_PART)
        body = _Body(_Styles() if styles is None else _paragraph_styles(_checked(styles, STYLES_PART), numbering))
    _parse(document, MAIN_PART, body.start, body.end, body.text)
    return body.lines


def extract_pdf(content: bytes) -> list[tuple[str, str]]:
    """Each line of a PDF's text that holds any, as (label, text), page by page, as `pdftotext` reads it."""
    try:
        text = _pdftotext(content).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ExtractionRefused(f"{PDFTOTEXT} wrote text that is not UTF-8") from exc
    lines: list[tuple[str, str]] = []
    # pdftotext ends every page with a form feed, so the piece after the last one holds no text.
    for page, body in enumerate(text.split("\f"), 1):
        number = 0
        for raw in body.split("\n"):
            line = flat_text(raw)
            if line:
                number += 1
                lines.append((f"p{page} l{number}", line))
    return lines


# The functions that start a command whose program tests/run_validation.py cannot read here, with the reason.
COMMANDS_ALLOWED = {
    "_pdftotext": "runs the pdftotext ejryan89-skill-core's pdf_tool chose among the programs "
    "find_executables(PDFTOTEXT) "
    "found, and the policy reads the program at that lookup",
}


def _pdftotext(content: bytes) -> bytes:
    """What `pdftotext` writes for a PDF's bytes, read no further than the extraction limit.

    The bytes go to a throwaway file in a folder of their own under the system temporary directory, which is removed
    afterwards. Its messages are off, and `-raw` keeps the text in the order the PDF draws it, which both families
    accept: without it, Xpdf joins a paragraph's evenly set lines into one where Poppler keeps one line per line of
    text, so a finding's line would depend on which of them is first on PATH.
    """
    found = find_executables(PDFTOTEXT)
    if not found:
        raise ExtractionRefused(f"{PDFTOTEXT}, which extracts a PDF's text, is not installed; {install_text()}")
    try:
        executable = select_pdftotext(found, probe_pdftotext).path
    except PdfToolRefused as exc:
        raise ExtractionRefused(str(exc)) from exc
    with tempfile.TemporaryDirectory(
        prefix="code-review-pdf-", dir=private_folder.temporary_directory(), ignore_cleanup_errors=True
    ) as folder:
        document = Path(folder) / "document.pdf"
        document.write_bytes(content)
        command = [executable, "-q", "-enc", "UTF-8", "-eol", "unix", "-raw", str(document), "-"]
        try:
            with streaming(
                command, idle_timeout=PDF_EXTRACTION_SECONDS, timeout=PDF_EXTRACTION_SECONDS, exit_wait=PDF_EXIT_SECONDS
            ) as running:
                running.stdin.close()
                output = running.read(MAX_EXTRACTED_BYTES + 1)
                if len(output) > MAX_EXTRACTED_BYTES:
                    raise _too_long()
                status = running.wait()
        except subprocess.TimeoutExpired as exc:
            raise ExtractionRefused(f"{PDFTOTEXT} did not finish within {PDF_EXTRACTION_SECONDS:g} seconds") from exc
        except OSError as exc:
            raise ExtractionRefused(f"{PDFTOTEXT} could not be started: {flat_text(str(exc))}") from exc
    if status != 0:
        raise ExtractionRefused(f"{PDFTOTEXT} could not read it (exit status {stated_exit(status)})")
    return output


def _open_package(content: bytes) -> zipfile.ZipFile:
    """The package, once it is a readable zip whose members are few, uniquely named, unencrypted, and inside it."""
    try:
        package = zipfile.ZipFile(io.BytesIO(content))
        members = package.infolist()
    except PACKAGE_ERRORS as exc:
        raise ExtractionRefused(f"it is not a readable zip package ({_package_reason(exc)})") from exc
    if len(members) > MAX_DOCUMENT_MEMBERS:
        raise ExtractionRefused(f"the package has more than {MAX_DOCUMENT_MEMBERS} members")
    names: set[str] = set()
    for member in members:
        if _escapes(member.orig_filename):
            raise ExtractionRefused("a member's path leaves the package")
        key = member.filename.casefold()
        if key in names:
            raise ExtractionRefused("two members share a name")
        names.add(key)
        if member.flag_bits & 0x1:
            raise ExtractionRefused("a member is encrypted")
    return package


def _package_reason(error: BaseException) -> str:
    """Why a package or a part could not be read: the error's type alone, since a zip or LZMA error's message may quote
    the document's own bytes, such as a local header's name, which no refusal carries."""
    return type(error).__name__


def _escapes(name: str) -> bool:
    """Whether a member's raw name could name anything outside the package: absolute, with a drive, a backslash, a
    NUL, or an empty, `.`, or `..` segment (a folder's one trailing slash aside)."""
    if not name or name.startswith("/") or "\\" in name or "\0" in name or ":" in name:
        return True
    return any(segment in {"", ".", ".."} for segment in name.removesuffix("/").split("/"))


def _read_part(package: zipfile.ZipFile, name: str) -> bytes | None:
    """A part's bytes, read up to the limit and no further, or None when the package has no such part."""
    try:
        member = package.getinfo(name)
    except KeyError:
        return None
    try:
        with package.open(member) as stream:
            data = stream.read(MAX_DOCUMENT_PART_BYTES + 1)
    except PACKAGE_ERRORS as exc:
        raise ExtractionRefused(f"{name} cannot be read ({_package_reason(exc)})") from exc
    if len(data) > MAX_DOCUMENT_PART_BYTES:
        raise ExtractionRefused(f"{name} is over {_size(MAX_DOCUMENT_PART_BYTES)}")
    return data


def _checked(data: bytes, part: str) -> bytes:
    """A part's bytes without a byte-order mark, once they are UTF-8, declare no other encoding, and declare no
    document type and no entity, so nothing the parser could expand or fetch reaches it."""
    data = data.removeprefix(b"\xef\xbb\xbf")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ExtractionRefused(f"{part} is not UTF-8") from exc
    declared = XML_ENCODING.match(data[:200].decode("utf-8", "ignore"))
    if declared and declared.group(1).casefold() not in {"utf-8", "utf8"}:
        raise ExtractionRefused(f"{part} declares an encoding other than UTF-8")
    if DECLARATION.search(data):
        raise ExtractionRefused(f"{part} declares a document type or an entity")
    return data


def _usual(name: str) -> str:
    """An element's or attribute's name, a Strict Open XML one as the usual name for the same thing."""
    namespace, space, local = name.rpartition(" ")
    return STRICT_NAMESPACES.get(namespace + space, namespace + space) + local


def _parse(data: bytes, part: str, start: _Start, end: _End, text: _Text) -> None:
    """Parse a part `_checked` passed with expat, whose own handlers refuse a document type and an entity too, and
    which never parses a parameter entity. A namespace longer than `read_xml` takes is refused first, and a root that
    is not the part's own before any handler is called. The handlers are given Strict names as the usual ones."""
    opened = False

    def refuse(*_: object) -> int:
        raise ExtractionRefused(f"{part} declares a document type or an entity")

    def started(name: str, attributes: dict[str, str]) -> None:
        nonlocal opened
        name = _usual(name)
        if not opened and name != ROOTS[part]:
            raise ExtractionRefused(f"{part} has a root element this reader does not know")
        opened = True
        start(name, {_usual(attribute): value for attribute, value in attributes.items()})

    try:
        long_namespace = declares_long_namespace(data)
    except XmlRefused as exc:
        raise ExtractionRefused(f"{part} declares a document type or an entity") from exc
    except expat.ExpatError as exc:
        raise ExtractionRefused(f"{part} is not well-formed XML") from exc
    if long_namespace:
        raise ExtractionRefused(f"{part} {LONG_NAMESPACE}")
    parser = expat.ParserCreate("utf-8", " ")
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    parser.StartDoctypeDeclHandler = refuse
    parser.EntityDeclHandler = refuse
    parser.ExternalEntityRefHandler = refuse
    parser.StartElementHandler = started
    parser.EndElementHandler = lambda name: end(_usual(name))
    parser.CharacterDataHandler = text
    parser.buffer_text = True
    try:
        parser.Parse(data, True)
    except expat.ExpatError as exc:
        raise ExtractionRefused(f"{part} is not well-formed XML") from exc


@dataclass
class _Styles:
    """What a paragraph takes from its style, by the style's id, each through the styles it is based on: its heading
    level, and the numbering and list level it names. `default` is the style of a paragraph that names none."""

    headings: dict[str, int] = field(default_factory=dict)
    numbers: dict[str, int] = field(default_factory=dict)
    list_levels: dict[str, int] = field(default_factory=dict)
    default: str | None = None


def _paragraph_styles(data: bytes, numbering: Callable[[], bytes | None]) -> _Styles:
    """The paragraph styles of `word/styles.xml`. A heading level is 1 for a title, n for `heading n`, or one more than
    the style's outline level. A list level is the one the style's numbering links to the style, else the one the style
    states. `numbering` reads `word/numbering.xml`, and is called only when a style names a numbering."""
    named: dict[str, str] = {}
    outline: dict[str, int] = {}
    based: dict[str, str] = {}
    styles = _Styles()
    numbers = {"outlineLvl": outline, "numId": styles.numbers, "ilvl": styles.list_levels}
    current: list[str | None] = [None]
    former = 0  # former properties open around the current element

    def start(name: str, attributes: dict[str, str]) -> None:
        nonlocal former
        former += name in FORMER_PROPERTIES
        if former:
            return
        if name == WORD + "style":
            current[0] = attributes.get(WORD + "styleId") if attributes.get(WORD + "type") == "paragraph" else None
            if current[0] is not None and attributes.get(WORD + "default") in {"1", "true", "on"}:
                styles.default = current[0]
            return
        style = current[0]
        value = attributes.get(WORD + "val", "")
        if style is None:
            return
        local = name.removeprefix(WORD)
        if local == "name":
            named[style] = value.casefold()
        elif local == "basedOn":
            based[style] = value
        elif local in numbers and (number := _number(value)) is not None:
            numbers[local][style] = number

    def end(name: str) -> None:
        nonlocal former
        former -= name in FORMER_PROPERTIES
        if name == WORD + "style":
            current[0] = None

    _parse(data, STYLES_PART, start, end, lambda _: None)
    styles.headings = _style_levels(named, outline, based)
    styles.numbers = _inherited(styles.numbers, based)
    if any(styles.numbers.values()) and (part := numbering()) is not None:
        read = _numbering_levels(_checked(part, NUMBERING_PART))
        linked = ((style, read.level(number, style)) for style, number in styles.numbers.items())
        styles.list_levels |= {style: level for style, level in linked if level is not None}
    styles.list_levels = _inherited(styles.list_levels, based)
    return styles


@dataclass
class _Numbering:
    """The style each list level names, by the level, as a numbering part holds it."""

    levels: dict[str, dict[int, str]]  # a definition's levels, by its id
    definitions: dict[int | None, str]  # the definition each numbering takes
    overrides: dict[int | None, dict[int, str]]  # the levels a numbering replaces

    def level(self, number: int, style: str) -> int | None:
        """The first level of a numbering that names `style`, or None."""
        levels = self.levels.get(self.definitions.get(number, ""), {}) | self.overrides.get(number, {})
        return min((level for level, named in levels.items() if named == style), default=None)


def _numbering_levels(data: bytes) -> _Numbering:
    """The list levels of `word/numbering.xml` that name a style. A definition that holds no level takes those of the
    one that defines the numbering style it points to."""
    read = _Numbering({}, {}, {})
    links: dict[str, str] = {}  # the numbering style a definition points to
    bases: dict[str, str] = {}  # the definition of each numbering style
    path: list[str] = [""]
    definition, number, level = "", None, None
    held: dict[int, str] = {}  # the levels of the definition or numbering being read

    def start(name: str, attributes: dict[str, str]) -> None:
        nonlocal definition, number, level, held
        parent = path[-1]
        local = name.removeprefix(WORD)
        path.append(local)
        value = attributes.get(WORD + "val", "")
        match parent, local:
            case "numbering", "abstractNum":
                definition = attributes.get(WORD + "abstractNumId", "")
                held = read.levels.setdefault(definition, {})
            case "numbering", "num":
                number = _number(attributes.get(WORD + "numId", ""))
                held = read.overrides.setdefault(number, {})
            case "abstractNum", "numStyleLink":
                links[definition] = value
            case "abstractNum", "styleLink":
                bases[value] = definition
            case "num", "abstractNumId":
                read.definitions[number] = value
            case ("abstractNum", "lvl") | ("num", "lvlOverride"):
                level = _number(attributes.get(WORD + "ilvl", ""))
                if local == "lvl":
                    hold("")
            case "lvlOverride", "lvl":
                hold("")
            case "lvl", "pStyle":
                hold(value)
            case _:
                pass

    def end(_: str) -> None:
        path.pop()

    def hold(style: str) -> None:
        if level is not None and level < LIST_LEVELS:
            held[level] = style

    _parse(data, NUMBERING_PART, start, end, lambda _: None)
    pointed = {name: bases[style] for name, style in links.items() if style in bases}
    read.levels = _inherited({name: own for name, own in read.levels.items() if own}, pointed)
    return read


def _inherited[T](own: dict[str, T], based: dict[str, str]) -> dict[str, T]:
    """The value of each style that reaches one, its own or that of the nearest style it is based on."""
    reached = dict(own)
    seen = set(own)
    for style in based:
        # Each style is looked at once, so that styles based on one another in a long chain cost no more.
        chain: list[str] = []
        current: str | None = style
        while current is not None and current not in seen:
            seen.add(current)
            chain.append(current)
            current = based.get(current)
        if current in reached:
            reached.update(dict.fromkeys(chain, reached[current]))
    return reached


INT_PARSE_ALLOWED = {
    "_style_levels": "the pattern takes one digit from 1 to 9",
}


def _style_levels(named: dict[str, str], outline: dict[str, int], based: dict[str, str]) -> dict[str, int]:
    """The heading level of each style that has a name or an outline level and reaches one, its own or that of the
    nearest style it is based on."""
    own: dict[str, int | None] = {style: _outline_level(level) for style, level in outline.items()}
    for style, name in named.items():
        match = HEADING_STYLE.fullmatch(name)
        if match or name == "title":
            own[style] = int(match.group(1)) if match else 1
    found = _inherited(own, based)
    return {style: level for style in {*named, *outline} if (level := found.get(style)) is not None}


def _number(value: str) -> int | None:
    """An attribute's whole number in ASCII digits, as Word writes it, or None: `str.isdigit` also passes a
    superscript digit, which `int` refuses, and `int` refuses digits past the interpreter's limit."""
    return whole_number.parse(value)


def _outline_level(value: int) -> int | None:
    """A heading level from an outline level, 0 for the top; 9 and above is body text."""
    return value + 1 if value < 9 else None


@dataclass
class _Block:
    """The line being collected: its label, its text, and, for a paragraph, what its own properties say of its style,
    its outline level, and its place in a list."""

    label: str
    parts: list[str] = field(default_factory=list)
    style: str | None = None
    outline: int | None = None
    numbered: bool = False  # it has numbering properties of its own, whatever they name
    number: int | None = None  # the numbering they name, 0 for none
    list_level: int | None = None
    cells: list[str] | None = None
    # A paragraph inside the line (in a table cell or a text box) began after text, so the next text is set off.
    pending: bool = False
    # Whether `parts` holds anything but whitespace, kept as they are added so that no paragraph reads them again.
    filled: bool = False

    def add(self, text: str) -> None:
        if self.pending and self.filled:
            self.parts.append(" / ")
        self.pending = False
        self.parts.append(text)
        self.filled = self.filled or bool(text.strip())

    def take_cell(self) -> str:
        """The text of the table cell that ends here, the line then holding none for the next cell."""
        text = _flat("".join(self.parts))
        self.parts, self.pending, self.filled = [], False, False
        return text


def _outside() -> ExtractionRefused:
    return ExtractionRefused(f"{MAIN_PART} holds text outside a paragraph or a table cell")


def _symbol(code: str, font: str) -> str:
    return f"[symbol {code} of font {font}]"


def _named_characters(code: str) -> frozenset[str]:
    """What the line would show for each form Word stores the character a `SYMBOL` field's code names in: the
    character itself, or a symbol of the code's font."""
    match = SYMBOL_FIELD.match(code)
    if match is None:
        return frozenset()
    number = int(match[1], 16) if match[1] else _number(match[2])
    if number is None or number > sys.maxunicode:
        return frozenset()
    numbers = [number]
    shown = set()
    if number < 256:
        numbers.append(SYMBOL_FONT_CHARACTERS + number)
        shown.add(bytes([number]).decode("cp1252", "ignore"))
    font = FIELD_FONT.search(code)
    for each in numbers:
        shown.add(chr(each))
        if font is not None:
            shown.add(_symbol(f"{each:04X}", font[1] or font[2] or ""))
    return frozenset(shown)


@dataclass
class _Field:
    """One open field. Its code is read until a separator, its end, or the end of the paragraph it is in."""

    simple: bool  # a `w:fldSimple`, whose code is an attribute
    # Each piece of its code: its place in what is held, and whether a tracked change added or removed it.
    code: list[tuple[int, bool, bool]] = field(default_factory=list)
    reading: bool = True  # its code is being read
    passed: bool = False  # its code went on past its paragraph, and is of a kind that is not shown
    # Where its result starts, and the result that says no more than its code does.
    result: tuple[list[str], int] | None = None
    named: frozenset[str] = frozenset()


class _Fields:
    """The fields open around the current element, and what stands in a code still being read, held back from its line
    until the code says whether the field is one of `DRAWN_FIELDS`."""

    def __init__(self) -> None:
        self.open: list[_Field] = []
        self.reading: list[_Field] = []  # the open fields whose code is being read, the innermost last
        self.passed = 0  # the open fields whose code went on past its paragraph
        self.held: list[str] = []

    def add(self, block: _Block, text: str) -> None:
        if self.reading:
            self.held.append(text)
        else:
            block.add(text)

    def parts(self, block: _Block) -> list[str]:
        """What the next text of the line is added to."""
        return self.held if self.reading else block.parts

    def begin(self, *, simple: bool = False) -> None:
        opened = _Field(simple)
        self.open.append(opened)
        self.reading.append(opened)

    def instruct(self, text: str, *, inserted: bool, deleted: bool) -> None:
        """Reads a piece of the innermost code being read."""
        if self.reading:
            self.reading[-1].code.append((len(self.held), inserted, deleted))
            self.held.append(text)
        elif not self.passed and DRAWN_FIELDS & _field_kinds(text):
            raise _unread_field()

    def separate(self, block: _Block) -> None:
        """The innermost field's code ends, and its result starts."""
        ended = self.open[-1]
        if ended.passed:
            ended.passed = False
            self.passed -= 1
        elif ended.reading:
            self.reading.pop()
            ended.reading = False
            codes = self._codes(ended)
            if DRAWN_FIELDS & _field_kinds(*codes):
                self._show(ended)
                ended.named = _named_characters(codes.pop()) if len(codes) == 1 else frozenset()
            else:
                self._drop(ended)
            if not self.reading:
                self._release(block)
        else:
            return
        parts = self.parts(block)
        ended.result = (parts, len(parts))

    def end(self, block: _Block, *, simple: bool = False) -> None:
        """The innermost field ends, and its result is dropped when it is only the character its code names."""
        if not self.open or self.open[-1].simple != simple:
            return
        self.separate(block)
        ended = self.open.pop()
        parts = self.parts(block)
        if ended.result is not None and parts is ended.result[0] and len(parts) == ended.result[1] + 1:
            parts[-1] = "" if parts[-1].strip() in ended.named else parts[-1]

    def leave_paragraph(self, block: _Block | None) -> None:
        """A paragraph starts or ends inside each code still being read, which only a field that is not shown may have
        there."""
        if block is None or not self.reading:
            return
        for left in self.reading:
            kinds = _field_kinds(*self._codes(left))
            if not kinds or kinds & DRAWN_FIELDS:
                raise _unread_field()
            self._drop(left)
            left.reading, left.passed = False, True
        self.passed += len(self.reading)
        self.reading = []
        self._release(block)

    def _codes(self, read: _Field) -> set[str]:
        """Each code a field has that is not blank: as it is now, as it was before its tracked changes, and with every
        piece, since one that was inserted and then deleted is in neither of the two."""
        codes = (
            "".join(self.held[place] for place, _, deleted in read.code if not deleted),
            "".join(self.held[place] for place, inserted, _ in read.code if not inserted),
            "".join(self.held[place] for place, _, _ in read.code),
        )
        return {code for code in codes if code.strip()}

    def _show(self, read: _Field) -> None:
        """Marks a code off where it stands, with the blank pieces around it dropped."""
        places = [place for place, _, _ in read.code]
        filled = [place for place in places if self.held[place].strip()]
        for place in places:
            if not filled[0] <= place <= filled[-1]:
                self.held[place] = ""
        self.held[filled[0]] = "[field " + self.held[filled[0]].lstrip()
        self.held[filled[-1]] = self.held[filled[-1]].rstrip() + "]"

    def _drop(self, read: _Field) -> None:
        for place, _, _ in read.code:
            self.held[place] = ""

    def _release(self, block: _Block) -> None:
        held, self.held = self.held, []
        for text in held:
            if text:
                block.add(text)


def _field_kinds(*codes: str) -> set[str]:
    return {match[1].upper() for code in codes if (match := FIELD_NAME.match(code))}


def _unread_field() -> ExtractionRefused:
    return ExtractionRefused(f"{MAIN_PART} holds a field whose code cannot be read whole")


def _is_structure(local: str, parent: str) -> bool:
    """Whether an element of an equation is a part of its structure, such as a fraction or its denominator, and not a
    run, its text, or a property."""
    return local not in {"r", "t"} and not local.endswith("Pr") and not parent.endswith("Pr")


def _set_property(block: _Block, local: str, parent: str, value: str) -> None:
    """Sets what a property of the line's own paragraph says of its style, its outline level, or its list level."""
    if parent == WORD + "pPr":
        if local == "pStyle":
            block.style = value
        elif local == "outlineLvl" and (level := _number(value)) is not None:
            block.outline = level
        elif local == "numPr":
            block.numbered = True
    elif parent == WORD + "numPr":
        if local == "ilvl":
            block.list_level = _number(value)
        elif local == "numId":
            block.number = _number(value)


class _Body:
    """The expat handlers that read `word/document.xml` into labelled lines."""

    def __init__(self, styles: _Styles) -> None:
        self.styles = styles
        self.lines: list[tuple[str, str]] = []
        self.stack: list[str] = []
        self.number = 0
        self.row = 0
        self.tables = 0  # tables open around the current element
        self.paragraphs = 0  # paragraphs open around the current element
        self.fallback = 0  # markup-compatibility fallbacks open around it
        self.former = 0  # former properties open around it
        self.equations = 0  # equations open around it
        self.inserted = 0  # tracked insertions open around it, in its line
        self.deleted = 0  # tracked deletions open around it, in its line
        # For each paragraph, table cell, and table row open around it, the tracked changes to it as a whole.
        self.changes: list[list[str]] = []
        # For each tracked change open around it, where in the stack the properties it marks stand, past any tracked
        # change around it, or 0 for a change to what a line shows.
        self.marked: list[int] = []
        self.shown = 0  # the characters that tracked changes to a whole mark, cell, row, or part of an equation show
        self.runs: list[int] = []  # for each run of an equation open around it, the brackets its properties opened
        self.fields = _Fields()
        self.block: _Block | None = None

    def _parent(self) -> str:
        return self.stack[-1] if self.stack else ""

    def _placed(self) -> _Block:
        """The line that holds what the current element shows, or the document's refusal when no line does, since what
        it shows would be lost."""
        if self.block is None or not self.paragraphs or self.former:
            raise _outside()
        return self.block

    def _show(self, text: str) -> None:
        self.fields.add(self._placed(), text)

    def start(self, name: str, attributes: dict[str, str]) -> None:
        parent = self._parent()
        self.stack.append(name)
        self.fallback += name == FALLBACK
        self.former += name in FORMER_PROPERTIES
        if self.fallback:
            return
        if name in SYMBOLS:
            code, font = (attributes.get(SYMBOLS[name] + attribute, "") for attribute in ("char", "font"))
            self._show(_symbol(code, font))
        elif name == EQUATION:
            self._show("[equation ")
            self.equations += 1
        elif self.former:
            return
        elif name.startswith(MATH):
            self._start_math(name[len(MATH) :], parent, attributes)
        elif name.startswith(WORD):
            self._start_word(name[len(WORD) :], parent, attributes)

    def _start_word(self, local: str, parent: str, attributes: dict[str, str]) -> None:
        if local in WHOLES:
            self.changes.append([])
        elif WORD + local in CHANGES:
            properties = len(self.stack) - 2 if parent.endswith("Pr") else 0
            self.marked.append(self.marked[-1] if parent in CHANGES else properties)
        if local in {"fldChar", "fldSimple"}:
            self._start_field(local, attributes)
        elif local == "tbl":
            if not self.tables and not self.paragraphs:
                self.number += 1
                self.row = 0
            self.tables += 1
        elif local == "tr" and self.tables == 1 and not self.paragraphs:
            self.row += 1
            self.block = _Block(f"P{self.number} R{self.row}", cells=[])
        elif local == "p":
            self.fields.leave_paragraph(self.block)
            if not self.tables and not self.paragraphs:
                self.number += 1
                self.block = _Block(f"P{self.number}")
            elif self.block is not None:
                self.block.pending = True
            self.paragraphs += 1
        elif self.block is not None:
            self._mark(self.block, local, parent, attributes.get(WORD + "val", ""))

    def _start_field(self, local: str, attributes: dict[str, str]) -> None:
        kind = attributes.get(WORD + "fldCharType")
        if local == "fldSimple" or kind == "begin":
            block = self._placed()
            self.fields.begin(simple=local == "fldSimple")
            if local == "fldSimple":
                self.fields.instruct(attributes.get(WORD + "instr", ""), inserted=False, deleted=False)
                self.fields.separate(block)
        elif self.block is not None and kind == "separate" and self.fields.open:
            self.fields.separate(self.block)
        elif self.block is not None and kind == "end":
            self.fields.end(self.block)

    def _start_math(self, local: str, parent: str, attributes: dict[str, str]) -> None:
        """What an element of an equation adds to its line: a part of the structure opens as its name and a bracket,
        and a property is its name and its value, such as the sign a sum is drawn with, which no text holds. Of a
        run's own properties only its alphabet decides the sign, so it opens around the run's text and the others,
        which decide how the sign looks or is laid out, add nothing."""
        if not self.equations or self.block is None:
            return
        parts = self.fields.parts(self.block)
        gap = "" if parts and parts[-1].endswith("(") else " "
        value = attributes.get(MATH + "val")
        if local == "r":
            self.runs.append(0)
        elif parent == MATH + "rPr":
            if local == "scr" and value not in {None, "roman"} and self.runs:
                self.runs[-1] += 1
                self._show(f"{gap}scr={value}(")
        elif _is_structure(local, parent):
            self._show(f"{gap}{local}(")
        elif parent.endswith("Pr") and not local.endswith("Pr"):
            self._show(f"{gap}{local} " if value is None else f"{gap}{local}={value} ")

    def _end_math(self, local: str) -> None:
        if not self.equations or self.block is None:
            return
        if local == "r":
            self._show(")" * self.runs.pop())
        elif _is_structure(local, self._parent()):
            self._show(")")

    def _mark(self, block: _Block, local: str, parent: str, value: str) -> None:
        """What an element inside the line adds to it: a paragraph property of a top-level paragraph, a tracked
        change's opening marker, or the text a tab, break, or hyphen stands for."""
        if WORD + local in CHANGES and self.marked[-1]:
            self._mark_whole(block, WORD + local, self.marked[-1])
        elif parent.endswith("Pr"):
            # A property, such as a change to a run's formatting, adds no text.
            if self.paragraphs == 1 and not self.tables:
                _set_property(block, local, parent, value)
        elif local in {"ins", "moveTo"}:
            self.inserted += 1
            self.fields.add(block, "{+")
        elif local in {"del", "moveFrom"}:
            self.deleted += 1
            self.fields.add(block, "[-")
        elif local in {"tab", "ptab", "br", "cr"} and parent in RUNS:
            self.fields.add(block, " ")
        elif local == "noBreakHyphen" and parent in RUNS:
            self.fields.add(block, "-")

    def _mark_whole(self, block: _Block, name: str, owner: int) -> None:
        """A tracked change to a whole paragraph mark, cell, or row is kept until that ends, and one to a part of an
        equation is shown in it; one to anything else, such as a run's formatting or a paragraph's numbering, is not
        shown."""
        properties, holder = self.stack[owner], self.stack[owner - 1]
        opening, closing = CHANGES[name]
        if properties in {WORD + "tcPr", WORD + "trPr"} or (properties, holder) == (WORD + "rPr", WORD + "pPr"):
            self._count_marks(opening + closing)
            self.changes[-1].append(name)
        elif properties == MATH + "ctrlPr" and self.equations:
            part = holder.removeprefix(MATH).removesuffix("Pr")
            parts = self.fields.parts(block)
            gap = "" if parts and parts[-1].endswith("(") else " "
            shown = f"{gap}{opening}{part}(){closing} "
            self._count_marks(shown.strip())
            self._show(shown)

    def _count_marks(self, shown: str) -> None:
        """Refuses the document as soon as what such changes show is past the limit by itself, since each shows more
        than the document spends on it: the name of a part of an equation again for each change to it."""
        self.shown += len(shown)
        if self.shown > MAX_EXTRACTED_BYTES:
            raise _too_long()

    def _ended(self, local: str) -> str:
        """What the tracked changes to the whole paragraph, cell, or row that ends here show, the first outermost."""
        names = self.changes.pop()
        if not names:
            return ""
        openings, closings = zip(*(CHANGES[name] for name in names), strict=True)
        return "".join([*openings, WHOLES[local], *reversed(closings)])

    def end(self, name: str) -> None:
        self.stack.pop()
        inside = self.fallback or self.former
        self.fallback -= name == FALLBACK
        self.former -= name in FORMER_PROPERTIES
        if inside:
            return
        if name == EQUATION:
            self.equations -= 1
            self._show("]")
        elif name.startswith(MATH):
            self._end_math(name[len(MATH) :])
        elif name.startswith(WORD):
            self._end_word(name[len(WORD) :], self.block)

    def _end_word(self, local: str, block: _Block | None) -> None:
        whole = self._ended(local) if local in WHOLES else ""
        marked = self.marked.pop() if WORD + local in CHANGES else 0
        if local == "tbl":
            self.tables -= 1
        elif local == "fldSimple" and block is not None:
            self.fields.end(block, simple=True)
        elif local == "p":
            self.fields.leave_paragraph(block)
            self.paragraphs -= 1
            if block is not None and not self.paragraphs and not self.tables:
                self._emit_paragraph(block, whole)
            elif block is not None and whole:
                block.add(whole)
        elif local == "tc" and block is not None and block.cells is not None and self.tables == 1:
            block.cells.append(block.take_cell() + whole)
        elif local == "tr" and block is not None and block.cells is not None and self.tables == 1:
            if block.take_cell():  # what follows the last cell
                raise _outside()
            if any(block.cells) or whole:
                self.lines.append((block.label, f"| {' | '.join(block.cells)} |" + (f" {whole}" if whole else "")))
            self.block = None
        elif block is not None and whole:
            self.fields.add(block, whole)
        elif block is not None and local in {"ins", "moveTo"} and not marked:
            self.inserted -= 1
            self.fields.add(block, "+}")
        elif block is not None and local in {"del", "moveFrom"} and not marked:
            self.deleted -= 1
            self.fields.add(block, "-]")

    def _emit_paragraph(self, block: _Block, mark: str) -> None:
        self.block = None
        text = _flat("".join(block.parts)) + mark
        if not text:
            return
        style = self.styles.default if block.style is None else block.style
        level = None if block.outline is None else _outline_level(block.outline)
        if level is None and style is not None:
            level = self.styles.headings.get(style)
        if level is not None:
            text = "#" * min(level, 6) + " " + text
        elif (listed := self._list_level(block, style)) is not None:
            text = "  " * min(listed, 8) + "- " + text
        elif HASH_FIRST.match(text):
            text = "\\" + text
        self.lines.append((block.label, text))

    def _list_level(self, block: _Block, style: str | None) -> int | None:
        """A paragraph's level in its list, or None outside one. Its own numbering and level come before its style's,
        each alone, and numbering zero takes it out of a list."""
        number, level = block.number, block.list_level
        if style is not None:
            number = self.styles.numbers.get(style) if number is None else number
            level = self.styles.list_levels.get(style) if level is None else level
        if number == 0 or (number is None and not block.numbered):
            return None
        return level or 0

    def text(self, data: str) -> None:
        parent = self._parent()
        if self.fallback or (parent not in TEXTS and parent not in INSTRUCTIONS):
            return
        if not data.strip() and (self.block is None or not self.paragraphs or self.former):
            return
        if parent in TEXTS:
            self._show(data)
            return
        self._placed()
        self.fields.instruct(data, inserted=self.inserted > 0, deleted=self.deleted > 0)


def _flat(text: str) -> str:
    """One line of a Word document: as `flat_text` makes it, with no empty tracked-change marker."""
    text = flat_text(text)
    if not any(empty in text for empty in EMPTY_CHANGES):
        return text
    # Dropping one empty change can leave the change around it empty, so each closing bracket is judged by the text
    # kept before it. No two of the four overlap, so the order they are dropped in changes nothing.
    kept: list[str] = []
    for character in text:
        kept.append(character)
        if character in "}]":
            for size in (4, 5):
                left = EMPTY_CHANGES.get("".join(kept[-size:]))
                if left is not None:
                    kept[-size:] = left
                    break
    return flat_text("".join(kept))


def split_label(line: str) -> tuple[str, str]:
    """An extracted line's label and its text, or an empty label for a line that has none."""
    match = LABEL.match(line)
    return ("", line) if match is None else (line[1 : match.end() - 2], line[match.end() :])


def unlabeled(text: str) -> list[str]:
    """An extracted text's lines without their labels, as `document_diff` matches them: two texts whose unlabeled
    lines are equal give a diff with no hunk."""
    return [split_label(line)[1] for line in text_lines(text)]


def locations(text: str) -> list[str]:
    """Each extracted line's place in the source document, for a report: its paragraph, its table row, and the
    nearest heading above it that has text, or a PDF's page and line."""
    places: list[str] = []
    heading = ""
    for line in text_lines(text):
        match = LABEL.match(line)
        if match is None:
            places.append("")
            continue
        if match.group(3) is not None:
            places.append(f"page {match.group(3)}, line {match.group(4)}")
            continue
        place = f"paragraph {match.group(1)}" + (f", table row {match.group(2)}" if match.group(2) else "")
        body = line[match.end() :]
        marker = HEADING_MARKER.match(body) if match.group(2) is None else None
        named = "" if marker is None else _without_mark(body[marker.end() :])
        if named:
            heading = named
            if len(heading) > MAX_HEADING_CHARACTERS:
                heading = heading[: MAX_HEADING_CHARACTERS - 3].rstrip() + "..."
            places.append(place)
            continue
        places.append(place + (f', under the heading "{heading}"' if heading else ""))
    return places


def _without_mark(heading: str) -> str:
    """A heading's text without the tracked change to the mark that ends its paragraph, which `_Body` shows last."""
    text, mark, closings = heading.rpartition(WHOLES["p"])
    openings = text[len(text) - len(closings) :]
    tracked = mark and closings and not closings.replace("+}", "").replace("-]", "")
    if not tracked or openings.replace("{+", "").replace("[-", ""):
        return heading
    return text[: len(text) - len(closings)]


def quoted_path(prefix: str, path: str) -> str:
    """`prefix` and `path` as git writes them in a diff header: quoted, with each byte outside printable ASCII and
    each quote and backslash escaped, when any is there."""
    raw = (prefix + path).encode("utf-8")
    if all(_plain(byte) for byte in raw):
        return prefix + path
    return '"' + "".join(chr(byte) if _plain(byte) else _escaped(byte) for byte in raw) + '"'


def _plain(byte: int) -> bool:
    return 0x20 <= byte < 0x7F and byte not in b'"\\'


def _escaped(byte: int) -> str:
    return "\\" + chr(byte) if byte in b'"\\' else f"\\{byte:03o}"


def document_diff(
    header: Sequence[str],
    old: str | None,
    new: str | None,
    base: str,
    head: str,
    *,
    base_refused: str | None = None,
    form: str = "docx",
    held: str = "",
    replaced: bool = False,
) -> str:
    """A file's diff block, from its `diff --git` header lines, its old and new paths (None for a side the change has
    no file on), and the extracted text of each side, in format `form`; `held` names where the snapshot holds the
    head text when that is not the document's own path. With `replaced`, the new file is no document: `head` is its own
    text, whose lines have no label.

    Lines are matched on their text without their labels, so a paragraph inserted early shows as one added line, not
    as every later line renumbered; each line is then shown with its own side's label, so the new side's lines are
    exactly the head file's, and a hunk's line numbers are that file's.
    """
    base_lines, head_lines = text_lines(base), text_lines(head)
    note = EXTRACTED_NOTES[form].format(held=held) + (REPLACED_NOTE if replaced else "")
    if base_refused is not None:
        note += NO_BASE_NOTE.format(reason=base_refused)
        base_lines = []
    lines = [*header, note]
    lines.append("--- " + ("/dev/null" if old is None else quoted_path("a/", old)))
    lines.append("+++ " + ("/dev/null" if new is None else quoted_path("b/", new)))
    matcher = _AnchoredMatcher(
        [split_label(line)[1] for line in base_lines],
        head_lines if replaced else [split_label(line)[1] for line in head_lines],
    )
    hunks = 0
    for group in matcher.get_grouped_opcodes(DIFF_CONTEXT):
        hunks += 1
        lines.append(f"@@ -{_range(group[0][1], group[-1][2])} +{_range(group[0][3], group[-1][4])} @@")
        for tag, first, last, start, stop in group:
            if tag == "equal":
                lines.extend(" " + line for line in head_lines[start:stop])
                continue
            lines.extend("-" + line for line in base_lines[first:last])
            lines.extend("+" + line for line in head_lines[start:stop])
    if not hunks:
        unchanged = SAME_TEXT_NOTE if head_lines else NO_TEXT_NOTE
        lines[len(header)] += unchanged if replaced else UNCHANGED_NOTE
        del lines[len(header) + 1 :]
    return "\n".join(lines) + "\n"


class _AnchoredMatcher(difflib.SequenceMatcher[str]):
    """A line matcher that matches the longest common start and end of two texts, then the fewest lines that differ
    between them, so `get_grouped_opcodes` writes the hunks from matches a reviewer can trust.

    difflib alone is not enough for documents, whose paragraphs and table rows repeat. It pairs the longest stretch of
    identical lines first, wherever that falls, so one paragraph inserted among identical ones shows as every line on
    one side of it removed and added again, and above 200 lines its popular-line heuristic leaves a repeated line
    unmatched altogether, so two changes around a long run show the whole run as changed. Without the heuristic it
    takes time that grows with the cube of a repeated run, minutes for a two-thousand-row table. So the anchored ends
    settle one change anywhere, and what lies between them is matched by a shortest edit search (`_shortest_edit`),
    whose time grows with the number of lines that differ rather than with the length of a repeated run; only a pair
    that needs more than `MATCH_STEPS` of it is matched by difflib, as before.
    """

    def __init__(self, base: list[str], head: list[str]) -> None:
        super().__init__(None, base, head)
        self.base, self.head = base, head

    @override
    def get_matching_blocks(self) -> list[difflib.Match]:
        base, head = self.base, self.head
        shorter = min(len(base), len(head))
        start = 0
        while start < shorter and base[start] == head[start]:
            start += 1
        end = 0
        while end < shorter - start and base[-1 - end] == head[-1 - end]:
            end += 1
        old, new = base[start : len(base) - end], head[start : len(head) - end]
        middle = _shortest_edit(old, new, MATCH_STEPS)
        if middle is None:
            middle = [
                (first, second, size)
                for first, second, size in difflib.SequenceMatcher(None, old, new).get_matching_blocks()[:-1]
            ]
        blocks = [difflib.Match(0, 0, start)] if start else []
        blocks.extend(difflib.Match(first + start, second + start, size) for first, second, size in middle)
        if end:
            blocks.append(difflib.Match(len(base) - end, len(head) - end, end))
        blocks.append(difflib.Match(len(base), len(head), 0))
        return blocks


def _shortest_edit(base: list[str], head: list[str], budget: int) -> list[tuple[int, int, int]] | None:
    """The matching blocks of a shortest edit turning `base` into `head`, as `(base, head, size)` triples, or None when
    finding it takes more than `budget` steps, each a diagonal tried or a pair of lines compared.

    This is Myers's greedy search: for each count d of lines that differ, the furthest point each diagonal of the edit
    graph reaches, so it takes about d squared steps and one more for each line matched, however long a run of
    identical lines is. Two lengths that differ by n need at least n(n+1)/2 steps, so a pair for which that passes the
    budget is given up on at once. The matches it finds are then moved within runs of identical lines (`_paired`).
    """
    if not base or not head:
        return []
    apart = abs(len(base) - len(head))
    if apart * (apart + 1) // 2 > budget:
        return None
    numbers: dict[str, int] = {}
    old = [numbers.setdefault(line, len(numbers)) for line in base]
    new = [numbers.setdefault(line, len(numbers)) for line in head]
    width, height = len(old), len(new)
    middle = width + height + 1
    reach = [0] * (2 * middle + 1)
    trace: list[array[int]] = []
    steps = 0
    for edits in range(width + height + 1):
        for diagonal in range(-edits, edits + 1, 2):
            if diagonal == -edits or (
                diagonal != edits and reach[middle + diagonal - 1] < reach[middle + diagonal + 1]
            ):
                x = reach[middle + diagonal + 1]
            else:
                x = reach[middle + diagonal - 1] + 1
            y = start = x - diagonal
            while x < width and y < height and old[x] == new[y]:
                x += 1
                y += 1
            steps += 1 + y - start
            reach[middle + diagonal] = x
            if x >= width and y >= height:
                return _paired(old, new, _backtrack(trace, width, height))
        trace.append(array("q", reach[middle - edits : middle + edits + 1 : 2]))
        if steps > budget:
            return None
    raise AssertionError("a shortest edit is at most every line of both sides")


def _backtrack(trace: list[array[int]], width: int, height: int) -> list[tuple[int, int, int]]:
    """The matching blocks of the path `_shortest_edit` found to (`width`, `height`), from `trace`, whose d-th entry
    holds the furthest point each diagonal from -d to d reached with d lines differing."""
    blocks: list[tuple[int, int, int]] = []
    x, y = width, height
    for edits in range(len(trace), 0, -1):
        reached = trace[edits - 1]
        diagonal = x - y
        if diagonal == -edits or (
            diagonal != edits and reached[(diagonal + edits - 2) // 2] < reached[(diagonal + edits) // 2]
        ):
            before = reached[(diagonal + edits) // 2]
            start, previous = before, (before, before - diagonal - 1)
        else:
            before = reached[(diagonal + edits - 2) // 2]
            start, previous = before + 1, (before, before - diagonal + 1)
        if x > start:
            blocks.append((start, start - diagonal, x - start))
        x, y = previous
    if x:
        blocks.append((0, 0, x))
    return blocks[::-1]


def _paired(old: list[int], new: list[int], blocks: list[tuple[int, int, int]]) -> list[tuple[int, int, int]]:
    """`blocks` with as many lines matched, moved within runs of identical lines so that a line one side drops sits,
    where it can, beside a line the other side adds.

    A shortest edit leaves open which of a run's identical lines is the one dropped, and the search picks one far from
    the change: a changed row in a table of identical rows comes out as a row added there and an identical row dropped
    elsewhere, as short an edit as that row removed and added but labelled at the wrong rows. Swapping a dropped line
    with a matched one of the same text keeps the matched text, and so the edit, unchanged.
    """
    kept_old, kept_new = bytearray(len(old)), bytearray(len(new))
    for first, second, size in blocks:
        kept_old[first : first + size] = b"\x01" * size
        kept_new[second : second + size] = b"\x01" * size
    _slide(old, kept_old, kept_new)
    _slide(new, kept_new, kept_old)
    paired: list[tuple[int, int, int]] = []
    for first, second in zip(
        (index for index, kept in enumerate(kept_old) if kept),
        (index for index, kept in enumerate(kept_new) if kept),
        strict=True,
    ):
        if paired and paired[-1][0] + paired[-1][2] == first and paired[-1][1] + paired[-1][2] == second:
            paired[-1] = (paired[-1][0], paired[-1][1], paired[-1][2] + 1)
        else:
            paired.append((first, second, 1))
    return paired


def _slide(lines: list[int], kept: bytearray, other: bytearray) -> None:
    """Moves the lines of `lines` that `kept` leaves unmatched, within each run of identical lines, into the gaps
    between matched pairs where `other` leaves lines of the other side unmatched, one for each."""
    mine, theirs = [0] * (sum(kept) + 1), [0] * (sum(kept) + 1)
    for flags, counts in ((kept, mine), (other, theirs)):
        gap = 0
        for flag in flags:
            gap += flag
            counts[gap] += not flag
    gap = start = 0
    while start < len(lines):
        stop = start + 1
        while stop < len(lines) and lines[stop] == lines[start]:
            stop += 1
        matched = sum(kept[start:stop])
        if 0 < matched < stop - start:
            _spread(kept, start, stop, gap, mine, theirs)
        gap += matched
        start = stop


def _spread(kept: bytearray, start: int, stop: int, first: int, mine: list[int], theirs: list[int]) -> None:
    """Rearranges the run of identical lines from `start` to `stop`, whose first gap is `first`: each unmatched line
    stays in a gap that needs it, else moves to the first gap that does, else stays, and `mine` counts it there."""
    gaps: list[int] = []
    gap = first
    for flag in kept[start:stop]:
        gap += flag
        if not flag:
            gaps.append(gap)
            mine[gap] -= 1
    last = gap
    placed = [0] * (last - first + 1)
    spare: list[int] = []
    for gap in gaps:
        if mine[gap] < theirs[gap]:
            mine[gap] += 1
            placed[gap - first] += 1
        else:
            spare.append(gap)
    target = first
    for gap in spare:
        while target <= last and mine[target] >= theirs[target]:
            target += 1
        chosen = target if target <= last else gap
        mine[chosen] += 1
        placed[chosen - first] += 1
    index = start
    for slot, count in enumerate(placed):
        kept[index : index + count] = bytes(count)
        index += count
        if slot < last - first:
            kept[index] = 1
            index += 1


def _range(start: int, stop: int) -> str:
    """A hunk's range as unified diff writes it: the first line, from 1, and the count when it is not 1; an empty
    range names the line before it."""
    length = stop - start
    if length == 1:
        return str(start + 1)
    return f"{start + 1 if length else start},{length}"


def _size(limit: int) -> str:
    """A limit as a reason names it: whole mebibytes, else bytes."""
    mebibyte = 1024 * 1024
    return f"{limit // mebibyte} MiB" if limit % mebibyte == 0 else f"{limit:,} bytes"
