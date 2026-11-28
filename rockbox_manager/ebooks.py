# SPDX-License-Identifier: GPL-2.0-only
"""Read e-books' details and predict, without running PodBox, whether it opens them.

The rules follow PodBox's Books index and reader: ``apps-ipod/files/book_index.c``,
``viewers/text_viewer/ts_zip.c``, ``ts_zipdoc.c``, ``ts_fb2.c``, ``ts_charset.c``,
``ts_markup.c`` and ``ts_mobi.c``, with ``screens/browse/ebook_shelf.c`` for what the
Books shelf shows. ``Book.problems`` are why PodBox refuses a book or loses part of it;
``Book.warnings`` are what it shows differently, and what may fail. Reading is bounded and
read-only: declared sizes and offsets are checked against the file, XML is parsed only
from capped reads, and nothing is unpacked past a fixed limit.
"""
from __future__ import annotations

import binascii
import codecs
import contextlib
import os
import re
import stat
import struct
import zipfile
import zlib
from dataclasses import dataclass
from xml.etree import ElementTree

BOOK_EXTENSIONS = frozenset({".epub", ".fb2", ".mobi", ".prc", ".azw", ".azw3", ".pdb"})  # book_index_is_book()
MAX_BOOK_BYTES = 512 * 1024 * 1024
MAX_XML_BYTES = 2 * 1024 * 1024         # container.xml, an OPF, a first page, an FB2's head
MAX_COVER_BYTES = 16 * 1024 * 1024
MAX_DIRECTORY_BYTES = 4 * 1024 * 1024   # a ZIP central directory handed to Python's zipfile
SPINE_MAX = 2048                        # ts_zipdoc.c MAX_SPINE
ZIP_MEMBERS_TESTED = 500                # txt_source.h TS_ARENA_ZIP: "EPUB / DOCX, up to ~500 parts"
SUBJECTS_MAX = 4                        # txt_source.h TS_BOOK_SUBJECT_MAX
SUBJECTS_BYTES = 192                    # TS_BOOK_SUBJECTS, one to a line with the terminator
COVER_IMAGES = 32                       # ts_zipdoc.c BOOK_IMAGES: image items searched for <meta name="cover">
RECORD_MAX = 8192                       # ts_mobi.c REC_MAX: record 0 is read this far
EOCD_SCAN = 66000                       # ts_zip.c SCAN_MAX
HUFF_CDIC = 17480
FONT_OBFUSCATION = frozenset({"http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC"})
DRM_FILES = {"META-INF/rights.xml": "Adobe", "META-INF/sinf.xml": "Apple FairPlay",
             "META-INF/license.lcpl": "Readium LCP"}
ZIP64 = "It is a zip64 archive, which PodBox refuses; save it again as an ordinary ZIP-based EPUB."

_METHODS = {0: "stored", 8: "deflate", 9: "Deflate64", 12: "bzip2", 14: "LZMA", 93: "Zstandard", 95: "XZ",
            98: "PPMd", 99: "AES-encrypted"}
_PALM_TYPES = {b"PNRdPPrs": "eReader", b"DataPlkr": "Plucker", b"zTXTGPlm": "zTXT", b"ToGoToGo": "iSilo",
               b"SDocSilX": "iSilo"}
# ts_charset.c cs_names[]: what PodBox makes of each declared encoding
_CHARSETS = {"utf-8": "utf-8", "utf8": "utf-8", "us-ascii": "utf-8", "ascii": "utf-8", "utf-16": "utf-16-le",
             "utf-16le": "utf-16-le", "utf-16be": "utf-16-be", "ucs-2": "utf-16-le", "iso-8859-1": "latin-1",
             "latin1": "latin-1", "iso-8859-15": "latin-1", "windows-1252": "cp1252", "cp1252": "cp1252",
             "iso-8859-2": "iso8859-2", "latin2": "iso8859-2", "windows-1250": "iso8859-2",
             "iso-8859-5": "iso8859-5", "windows-1251": "cp1251", "cp1251": "cp1251", "koi8-r": "cp1251",
             "iso-8859-7": "iso8859-7", "windows-1253": "iso8859-7", "iso-8859-9": "iso8859-9",
             "windows-1254": "iso8859-9"}
_CHARSET_VALUE = re.compile(rb"[^\"' >;?\r\n]{0,31}")
_PERCENT = re.compile(rb"%([0-9A-Fa-f]{2})")
_SPACE = re.compile(r"[ \t\r\n]+")
_TAG_STOP = re.compile(r"[\"'>]")
_DIGITS = re.compile(r"[0-9]{1,4}")
_FB2_ROOT = re.compile(r"<((?:[A-Za-z_][\w.-]*:)?FictionBook)(?=[\s/>])", re.I)
_FB2_DESCRIPTION = re.compile(r"<(?:[A-Za-z_][\w.-]*:)?description(?=[\s/>])", re.I)
_FB2_DESCRIPTION_END = re.compile(r"</(?:[A-Za-z_][\w.-]*:)?description\s*>", re.I)
_BINARY_OPEN = re.compile(rb"<binary(?=[\s/>])([^>]{0,4096})>", re.I)
_BINARY_CLOSE = re.compile(rb"</binary(?=[\s/>])[^>]{0,4096}>", re.I)


class BookError(ValueError):
    """A file refused unread, or one that is not a book at all."""


@dataclass(frozen=True)
class Book:
    """What PodBox's Books index reads from one book, and what stops PodBox reading it.

    ``authors`` are in the book's order; the shelf shows the first. ``series_index`` is
    printed as the shelf prints it ("2" or "2.5", from ``ts_series_pos()``), and is empty
    when the book gives none. ``has_cover`` says whether the index finds an embedded cover.
    The details are read even from a book PodBox refuses, so it can still be named.
    """

    format: str
    size: int
    title: str = ""
    authors: tuple[str, ...] = ()
    series: str = ""
    series_index: str = ""
    subjects: tuple[str, ...] = ()
    language: str = ""
    has_cover: bool = False
    problems: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def readable(self) -> bool:
        return not self.problems


def is_book(path) -> bool:
    """Whether the Books index takes the file, by its extension alone (book_index_is_book())."""
    return _extension(path) in BOOK_EXTENSIONS


def read_book(path, *, max_bytes: int = MAX_BOOK_BYTES) -> Book:
    """A book's details and PodBox's verdict on it.

    Links, non-regular files and files over ``max_bytes`` are refused unread, and a file
    that is not a book of its extension's kind at all raises ``BookError``; a book PodBox
    would refuse is returned with its ``problems``. Errors reading the file are raised.
    """
    with _opened(path, max_bytes) as (file, size, extension):
        return _inspect(file, size, extension).book(size)


def cover_bytes(path, *, max_bytes: int = MAX_BOOK_BYTES) -> bytes | None:
    """The embedded cover the Books index would choose, or None.

    An EPUB's manifest cover (or its first page's picture), an FB2's coverpage binary or a
    MOBI's EXTH 201 image record. The cover is returned even from a book PodBox refuses,
    but None when it is over ``MAX_COVER_BYTES``, not a known image type, or packed in a
    way PodBox cannot unpack. Files are refused as by ``read_book()``.
    """
    with _opened(path, max_bytes) as (file, size, extension):
        try:
            cover = _inspect(file, size, extension).cover
        except BookError:
            return None
        if cover is None:
            return None
        try:
            data = _cover_data(file, size, cover)
        except _Damaged:
            return None
    return data if data is not None and _is_image(data) else None


# ---- shared ---------------------------------------------------------------------------------------------------


class _Damaged(Exception):
    pass


class _Details:
    """A book's details while they are gathered."""

    def __init__(self, format):
        self.format = format
        self.title = ""
        self.authors = []
        self.series = ""
        self.position = 0
        self.subjects = []
        self.language = ""
        self.has_cover = False
        self.cover = None
        self.described = False     # the index's own details were read, so the shelf's fallbacks can be told
        self.problems = []
        self.warnings = []

    def problem(self, text):
        self.problems.append(text)
        return self

    def book(self, size):
        warnings = list(self.warnings)
        if self.described and not self.problems:
            warnings.extend(_shelf_warnings(self.title, self.authors))
        return Book(self.format, size, self.title, tuple(self.authors), self.series,
                    _series_label(self.position) if self.series else "", tuple(self.subjects), self.language,
                    self.has_cover, tuple(dict.fromkeys(self.problems)), tuple(dict.fromkeys(warnings)))


def _shelf_warnings(title, authors):
    """ebook_shelf.c collect_book(): what the shelf shows in place of a missing title or author."""
    if not title:
        yield "It names no title, so the Books shelf shows its file name."
    elif title.lower() in ("unknown", "unknown title"):
        yield f'Its title "{title}" is a placeholder, so the Books shelf shows its file name.'
    if not authors:
        yield "It names no author, so the Books shelf files it under its folder's name."


def _extension(path):
    name = os.path.basename(os.fsdecode(os.fspath(path)))
    dot = name.rfind(".")
    extension = name[dot:] if dot >= 0 else ""
    return extension.lower() if extension.isascii() else ""


@contextlib.contextmanager
def _opened(path, max_bytes):
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 1:
        raise ValueError("max_bytes must be a positive whole number.")
    path = os.fspath(path)
    label = os.path.basename(os.fsdecode(path)) or os.fsdecode(path)
    extension = _extension(path)
    if extension not in BOOK_EXTENSIONS:
        raise BookError(f'"{label}" is not a book the Books index takes ({", ".join(sorted(BOOK_EXTENSIONS))}).')
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode):
        raise BookError(f'"{label}" is a symbolic link; choose the book file itself.')
    if not stat.S_ISREG(info.st_mode):
        raise BookError(f'"{label}" is not a regular file.')
    if info.st_size > max_bytes:
        raise BookError(f'"{label}" is {info.st_size:,} bytes; books over {max_bytes:,} bytes are refused.')
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as file:
        opened = os.fstat(file.fileno())
        if not stat.S_ISREG(opened.st_mode) or opened.st_size > max_bytes:
            raise BookError(f'"{label}" changed while it was opened.')
        try:
            yield file, opened.st_size, extension
        except BookError as error:
            raise BookError(f'"{label}": {error}') from None


def _inspect(file, size, extension):
    if extension == ".fb2":
        return _read_fb2(file, size)
    if extension == ".epub":
        return _read_epub(file, size)
    return _read_palm(file, size)  # book_index.c write_new(): every other book is ts_mobi_book()'s


def _read_at(file, offset, count):
    if offset < 0 or count < 0:  # Python's zipfile can shift a damaged archive's offsets below zero
        return b""
    file.seek(offset)
    return file.read(count)


def _fold(text):
    """book_text()/fb2_text(): runs of space folded, trimmed."""
    return _SPACE.sub(" ", text).strip(" \t\r\n")


def _some(count, noun):
    return f"1 {noun}" if count == 1 else f"{count:,} {noun}s"


def _add_subject(subjects, value):
    """ts_book_subject(): four at most, each once, all of them in 191 bytes."""
    if not value or value in subjects or len(subjects) >= SUBJECTS_MAX:
        return
    used = len("\n".join(subjects).encode("utf-8", "surrogateescape"))
    if used + 1 + len(value.encode("utf-8", "surrogateescape")) < SUBJECTS_BYTES:
        subjects.append(value)


def _series_position(text):
    """ts_series_pos(): "3" or "3.0" is 300, "2.5" is 250, anything else 0."""
    text = text.lstrip(" #")
    match = _DIGITS.match(text)
    if match is None:
        return 0
    rest = text[match.end():]
    tenths = int(rest[1]) if len(rest) > 1 and rest[0] == "." and rest[1] in "0123456789" else 0
    return int(match.group()) * 100 + tenths * 10


def _series_label(position):
    """ebook_shelf.c book_info(): the place as the shelf prints it, kept in 16 bits by book_index.c."""
    position = min(position, 0xFFFF)
    if not position:
        return ""
    return f"{position // 100}.{position % 100 // 10}" if position % 100 else str(position // 100)


def _is_image(data):
    return (data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a", b"BM"))
            or (data[:4] == b"RIFF" and data[8:12] == b"WEBP"))


def _cover_data(file, size, cover):
    kind = cover[0]
    if kind == "zip":
        member = cover[1]
        if member.method not in (0, 8):
            return None
        data = _member_data(file, size, member, MAX_COVER_BYTES)
    elif kind == "range":
        start, length = cover[1], cover[2]
        if length > MAX_COVER_BYTES:
            return None
        data = _read_at(file, start, length)
    else:
        start, end = cover[1], cover[2]
        if end - start > MAX_COVER_BYTES * 2:
            return None
        try:
            data = binascii.a2b_base64(_read_at(file, start, end - start))
        except binascii.Error:
            return None
    return data if len(data) <= MAX_COVER_BYTES else None


def _xml(data):
    """An element tree from capped bytes, or None when over the cap, malformed or declaring entities."""
    if data is None or len(data) > MAX_XML_BYTES or b"<!ENTITY" in data.replace(b"\0", b""):
        return None
    try:
        return ElementTree.fromstring(data)
    except (ElementTree.ParseError, ValueError, LookupError):
        return None


def _name(element):
    """An element's local name in lower case, as tag_is() and fb2_is() compare names."""
    tag = element.tag
    return tag.rpartition("}")[2].lower() if isinstance(tag, str) else ""


def _attribute(element, name):
    """attr(): an unprefixed attribute, its name compared without case."""
    for key, value in element.attrib.items():
        if key.lower() == name:
            return value
    return None


def _attribute_any(element, name):
    """fb2_attr(): an attribute called name or ending in :name."""
    for key, value in element.attrib.items():
        if key.rpartition("}")[2].lower() == name:
            return value
    return None


def _text(element):
    return _fold("".join(element.itertext()))


# ---- EPUB ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Member:
    name: str       # the stored bytes as UTF-8 with surrogateescape, compared exactly as ts_zip_find() does
    method: int
    flags: int
    csize: int
    usize: int
    offset: int     # of the local header


def _central_directory(file, size):
    """ts_zip_open(): the members PodBox lists, and why it refuses the archive ("" when it does not)."""
    if size < 22:
        raise BookError("It is not a ZIP archive, so it is not an EPUB.")
    start = max(0, size - EOCD_SCAN)
    tail = _read_at(file, start, size - start)
    at = tail.rfind(b"PK\x05\x06")
    if at < 0:
        raise BookError("It is not a ZIP archive, so it is not an EPUB.")
    end = tail[at:at + 22]
    if len(end) < 22:
        return [], "Its ZIP end record is cut short."
    (total,) = struct.unpack_from("<H", end, 10)
    (position,) = struct.unpack_from("<I", end, 16)
    if total == 0xFFFF or position == 0xFFFFFFFF:
        return [], ZIP64
    if not total:
        return [], "Its ZIP archive lists no files."
    members = []
    for _ in range(total):
        header = _read_at(file, position, 46)
        if len(header) < 46 or header[:4] != b"PK\x01\x02":
            return [], "Its ZIP central directory is damaged."
        flags, method = struct.unpack_from("<HH", header, 8)
        csize, usize, name_length, extra_length, comment_length = struct.unpack_from("<IIHHH", header, 20)
        (offset,) = struct.unpack_from("<I", header, 42)
        if offset == 0xFFFFFFFF or csize == 0xFFFFFFFF:
            return [], ZIP64
        name = _read_at(file, position + 46, name_length)
        if len(name) < name_length:
            return [], "Its ZIP central directory is damaged."
        members.append(_Member(name.decode("utf-8", "surrogateescape"), method, flags, csize, usize, offset))
        position += 46 + name_length + extra_length + comment_length
    return members, ""


def _directory_bytes(file, size):
    """The central directory's size as Python's zipfile will read it, from the zip64 record when there is one."""
    start = max(0, size - EOCD_SCAN)
    tail = _read_at(file, start, size - start)
    at = tail.rfind(b"PK\x05\x06")
    if at < 0 or len(tail) - at < 22:
        return 0
    (length,) = struct.unpack_from("<I", tail, at + 12)
    eocd = start + at
    if eocd >= 76 and _read_at(file, eocd - 20, 4) == b"PK\x06\x07":
        record = _read_at(file, eocd - 76, 56)
        if len(record) == 56 and record[:4] == b"PK\x06\x06":
            (length,) = struct.unpack_from("<Q", record, 40)
    return length


def _python_members(file, size):
    """Python's reading of an archive PodBox refuses, for the book's details alone."""
    if _directory_bytes(file, size) > MAX_DIRECTORY_BYTES:
        raise BookError(f"Its ZIP central directory is over {MAX_DIRECTORY_BYTES:,} bytes.")
    try:
        file.seek(0)
        with zipfile.ZipFile(file) as archive:
            infos = archive.infolist()
    except (zipfile.BadZipFile, OSError, ValueError, EOFError, struct.error, NotImplementedError) as error:
        raise BookError(f"Its ZIP archive cannot be read ({error}).") from None
    members = []
    for info in infos:
        raw = info.orig_filename.encode("utf-8" if info.flag_bits & 0x800 else "cp437", "surrogateescape")
        members.append(_Member(raw.decode("utf-8", "surrogateescape"), info.compress_type, info.flag_bits,
                               info.compress_size, info.file_size, info.header_offset))
    return members


def _member_start(file, size, member):
    """ts_zip_extent(): where a member's data starts, past its local header."""
    local = _read_at(file, member.offset, 30)
    if len(local) < 30 or local[:4] != b"PK\x03\x04":
        raise _Damaged
    name_length, extra_length = struct.unpack_from("<HH", local, 26)
    start = member.offset + 30 + name_length + extra_length
    if start + member.csize > size:
        raise _Damaged
    return start


def _member_data(file, size, member, limit):
    """ts_zip_member(): up to limit + 1 unpacked bytes of a stored or deflated member, CRC unchecked as PodBox does."""
    file.seek(_member_start(file, size, member))
    if member.method == 0:
        return file.read(min(member.csize, limit + 1))
    inflater, out, left, pending = zlib.decompressobj(-15), bytearray(), member.csize, b""
    while len(out) <= limit and not inflater.eof:
        if not pending:
            if not left:
                break
            pending = file.read(min(left, 1 << 16))
            if not pending:
                raise _Damaged
            left -= len(pending)
        try:
            out += inflater.decompress(pending, limit + 1 - len(out))
        except zlib.error:
            raise _Damaged from None
        pending = inflater.unconsumed_tail
    return bytes(out)


def _method_name(method):
    return _METHODS.get(method, f"method {method}")


def _unescape(text):
    """url_unescape(): %XX bytes decoded, anything else kept."""
    raw = text.encode("utf-8", "surrogateescape")
    return _PERCENT.sub(lambda match: bytes((int(match.group(1), 16),)), raw).decode("utf-8", "surrogateescape")


def _path_join(base, href):
    """path_join(): href resolved against base's folder, its fragment cut, unescaped, "dir/../" collapsed."""
    slash = base.rfind("/")
    out = (base[:slash + 1] if slash >= 0 and not href.startswith("/") else "") + href
    out = _unescape(out.split("#", 1)[0])
    while True:
        up = out.find("../")
        if up <= 0 or up - 1 <= 0:
            return out
        cut = out.rfind("/", 0, up - 1)
        out = out[up + 3:] if cut < 0 else out[:cut + 1] + out[up + 3:]


def _scan_tags(text):
    """scan_markup(): each tag's text between < and >, quoted > kept, cut at TAGBUF."""
    position = 0
    while (start := text.find("<", position)) >= 0:
        cursor = start + 1
        while True:
            stop = _TAG_STOP.search(text, cursor)
            if stop is None:
                return
            if stop.group() == ">":
                break
            close = text.find(stop.group(), stop.end())
            if close < 0:
                return
            cursor = close + 1
        yield text[start + 1:stop.start()][:1023]
        position = stop.end()


def _tag_is(tag, name):
    """tag_is(): `name` or `prefix:name`, compared without case."""
    token = len(tag)
    for index, char in enumerate(tag):
        if char in " \t/":
            token = index
            break
    colon = tag.rfind(":", 0, token)
    if colon >= 0:
        tag = tag[colon + 1:]
    return tag[:len(name)].lower() == name and (len(tag) == len(name) or tag[len(name)] in " \t/\n\r")


def _scan_attribute(tag, name, cap=256):
    """attr(): the quoted value of the first ` name=` in a tag."""
    size = len(name)
    for at in range(len(tag)):
        if at and tag[at - 1] not in " \t":
            continue
        if tag[at:at + size].lower() != name or tag[at + size:at + size + 1] != "=":
            continue
        quote = tag[at + size + 1:at + size + 2]
        if quote not in ("'", '"'):
            continue
        end = tag.find(quote, at + size + 2)
        return (tag[at + size + 2:] if end < 0 else tag[at + size + 2:end])[:cap - 1]
    return None


class _Epub:
    def __init__(self, file, size, members, details, refused):
        self.file, self.size, self.members, self.details, self.refused = file, size, members, details, refused
        self.names = {}
        for member in members:
            self.names.setdefault(member.name, member)

    def find(self, name):
        return self.names.get(name)

    def read(self, member, what):
        """A member PodBox must read, or None after noting why it cannot."""
        if member.method not in (0, 8):
            self.details.problem(f"{what} uses {_method_name(member.method)} compression; "
                                 "PodBox reads only stored and deflated files.")
        elif member.flags & 1:
            self.details.problem(f"{what} is encrypted with a ZIP password, which PodBox cannot read.")
        else:
            try:
                return _member_data(self.file, self.size, member, MAX_XML_BYTES)
            except _Damaged:
                self.details.problem(f"{what} is damaged.")
        return None


def _read_epub(file, size):
    details = _Details("EPUB")
    members, refusal = _central_directory(file, size)
    if refusal:
        details.problem(refusal)
        try:
            members = _python_members(file, size)
        except BookError:
            if refusal != ZIP64:
                raise BookError("It is a damaged ZIP archive.") from None
            details.warnings.append("Its details could not be read.")
            return details
    epub = _Epub(file, size, members, details, bool(refusal))
    _epub_drm(epub)
    if len(members) > ZIP_MEMBERS_TESTED:
        details.warnings.append(
            f"It holds {len(members):,} files. PodBox's reader keeps about 100 bytes for each in a fixed 100 KiB "
            f"area, measured for books of up to about {ZIP_MEMBERS_TESTED} parts, so it may refuse this one "
            '("arena exhausted").')
    container = epub.find("META-INF/container.xml")
    if container is None:
        return details.problem("It has no META-INF/container.xml, so PodBox cannot find its contents.")
    data = epub.read(container, "Its META-INF/container.xml")
    if data is None:
        return details
    root = _xml(data)
    if root is None:
        details.warnings.append("Its META-INF/container.xml is over 2 MiB or not well-formed XML, "
                                "so the book was not checked further.")
        return details
    opf = ""
    for element in root.iter():
        value = _attribute(element, "full-path") if _name(element) == "rootfile" else None
        if value is not None:
            opf = _unescape(value)
            break
    if not opf:
        return details.problem("Its META-INF/container.xml names no package document (OPF).")
    package_member = epub.find(opf)
    if package_member is None:
        return details.problem(f"Its package document {opf} is missing.")
    data = epub.read(package_member, f"Its package document ({opf})")
    if data is None:
        return details
    package = _xml(data)
    if package is None:
        details.warnings.append(f"Its package document ({opf}) is over 2 MiB or not well-formed XML, "
                                "so its details were not read.")
        return details
    _package_details(package, details)
    details.described = True
    _check_chapters(epub, package, opf, {container, package_member})
    _find_cover(epub, package, opf)
    return details


def _package_details(package, details):
    """ts_zipdoc.c book_tag(): title, creators, subjects, language and series from the OPF's metadata."""
    metadata = next((element for element in package.iter() if _name(element) == "metadata"), None)
    if metadata is None:
        return
    for element in metadata.iter():
        name = _name(element)
        if name == "title":
            details.title = details.title or _text(element)
        elif name == "creator":
            if author := _text(element):
                details.authors.append(author)
        elif name == "subject":
            _add_subject(details.subjects, _text(element))
        elif name == "language":
            details.language = details.language or _text(element)
        elif name == "meta":
            key, content = (_attribute(element, "name") or "").lower(), _attribute(element, "content")
            if content is not None and key == "calibre:series" and not details.series:
                details.series = _fold(content)
            elif content is not None and key == "calibre:series_index" and not details.position:
                details.position = _series_position(content)
            prop = (_attribute(element, "property") or "").lower()
            if prop == "belongs-to-collection" and not details.series:
                details.series = _text(element)
            elif prop == "group-position" and not details.position:
                details.position = _series_position(_text(element))


def _check_chapters(epub, package, opf, required):
    """ts_open_epub() and sp_pull(): the reading order PodBox builds, and the chapters it would skip."""
    details, manifest, spine, in_spine = epub.details, {}, [], False
    for element in package.iter():
        name = _name(element)
        if name == "item":
            href, media, ident = (_attribute(element, key) for key in ("href", "media-type", "id"))
            if href is None or (media is not None and media[:6].lower() == "image/"):
                continue
            if media is not None and "html" not in media and "xml" not in media:
                continue
            member = epub.find(_path_join(opf, href)) if ident is not None else None
            if member is not None:
                manifest[ident] = member
        elif name == "spine":
            in_spine = True
        elif in_spine and name == "itemref":
            idref = _attribute(element, "idref")
            if idref is not None and idref in manifest:
                spine.append(manifest[idref])
    if not spine:
        spine = [member for member in epub.members
                 if member.name.encode("utf-8", "surrogateescape").lower().endswith((b".xhtml", b".html", b".htm"))]
        if not spine:
            details.problem("It has no chapters PodBox can find: no reading order and no XHTML files.")
    if len(spine) > SPINE_MAX:
        details.problem(f"It has {len(spine):,} chapters; PodBox reads only the first {SPINE_MAX:,}.")
    chapters = list(dict.fromkeys(spine[:SPINE_MAX]))
    unpacked, locked, damaged = {}, 0, 0
    for member in chapters:
        if member.method not in (0, 8):
            method = _method_name(member.method)
            unpacked[method] = unpacked.get(method, 0) + 1
        elif member.flags & 1:
            locked += 1
        else:
            try:
                _member_start(epub.file, epub.size, member)
            except _Damaged:
                damaged += 1
    for method, count in unpacked.items():
        details.problem(f"{_some(count, 'chapter')} {'uses' if count == 1 else 'use'} {method} compression, "
                        "which PodBox cannot unpack, so it skips them.")
    if locked:
        details.problem(f"{_some(locked, 'chapter')} {'is' if locked == 1 else 'are'} encrypted with a ZIP "
                        "password, which PodBox cannot read.")
    if damaged:
        details.problem(f"{_some(damaged, 'chapter')} {'is' if damaged == 1 else 'are'} damaged, "
                        "so PodBox skips them.")
    required = required | set(chapters)
    others = [member for member in epub.members if member.method not in (0, 8) and member not in required]
    if others:
        methods = ", ".join(dict.fromkeys(_method_name(member.method) for member in others))
        details.warnings.append(f"{_some(len(others), 'other file')} ({others[0].name}) "
                                f"{'uses' if len(others) == 1 else 'use'} compression PodBox cannot unpack "
                                f"({methods}); pictures among them do not show.")


def _find_cover(epub, package, opf):
    """ts_book_read(): cover-image, else <meta name="cover">, else an image called cover, else page one's picture."""
    details, images, by_property, by_name, by_meta, first_ref = epub.details, [], None, None, "", None
    for element in package.iter():
        name = _name(element)
        if name == "meta" and (_attribute(element, "name") or "").lower() == "cover":
            content = _attribute(element, "content")  # the last one counts
            by_meta = by_meta if content is None else content
        elif name == "item":
            href, media = _attribute(element, "href"), _attribute(element, "media-type")
            if href is None or media is None or media[:6].lower() != "image/":
                continue
            ident = _attribute(element, "id") or ""
            if by_property is None and "cover-image" in (_attribute(element, "properties") or ""):
                by_property = href
            if by_name is None and ("cover" in ident or "cover" in href):
                by_name = href
            if len(images) < COVER_IMAGES:
                images.append((ident, href))
        elif name == "itemref" and first_ref is None:
            first_ref = _attribute(element, "idref") or ""
    href = by_property
    if href is None and by_meta:
        for ident, image in images:
            if ident == by_meta:
                href = image
    href = href if href is not None else by_name
    if href is not None:
        path = _path_join(opf, _unescape(href))
    else:
        path = _first_picture(epub, package, opf, first_ref) if first_ref else None
    member = epub.find(path) if path else None
    if member is None:
        return
    details.cover = ("zip", member)
    if member.method not in (0, 8):
        details.warnings.append(f"Its cover image ({member.name}) uses {_method_name(member.method)} "
                                "compression, which PodBox cannot unpack.")
        return
    with contextlib.suppress(_Damaged):
        _member_start(epub.file, epub.size, member)
        details.has_cover = not epub.refused


def _first_picture(epub, package, opf, first_ref):
    """book_first_picture(): the first <img src> or SVG <image href> on the spine's first page."""
    href = None
    for element in package.iter():
        if _name(element) == "item" and _attribute(element, "id") == first_ref:
            href = _attribute(element, "href")
            if href is not None:
                break
    if not href:
        return None
    page = _path_join(opf, href)
    member = epub.find(page)
    if member is None or member.method not in (0, 8):
        return None
    try:
        text = _member_data(epub.file, epub.size, member, MAX_XML_BYTES)[:MAX_XML_BYTES].decode("latin-1")
    except _Damaged:
        return None
    for tag in _scan_tags(text):
        if tag.startswith("/"):
            continue
        if _tag_is(tag, "img"):
            picture = _scan_attribute(tag, "src")
        elif _tag_is(tag, "image"):
            picture = _scan_attribute(tag, "xlink:href")
            picture = picture if picture is not None else _scan_attribute(tag, "href")
        else:
            continue
        if picture is not None:
            break
    else:
        return None
    if not picture or picture[:5].lower() == "data:":
        return None
    return _path_join(page, picture.encode("latin-1").decode("utf-8", "surrogateescape"))


def _epub_drm(epub):
    """Signs of DRM, which PodBox neither checks for nor removes; font obfuscation alone is harmless."""
    signs = [f"{name} ({scheme})" for name, scheme in DRM_FILES.items() if epub.find(name)]
    member = epub.find("META-INF/encryption.xml")
    if member is not None:
        root = None
        if member.method in (0, 8):
            with contextlib.suppress(_Damaged):
                root = _xml(_member_data(epub.file, epub.size, member, MAX_XML_BYTES))
        if root is None:
            signs.append("META-INF/encryption.xml, which could not be read")
        else:
            encrypted = 0
            for element in root.iter():
                if _name(element) != "encrypteddata":
                    continue
                algorithm = next((_attribute(method, "algorithm") for method in element.iter()
                                  if _name(method) == "encryptionmethod"), None)
                encrypted += (algorithm or "").strip() not in FONT_OBFUSCATION
            if encrypted:
                signs.append(f"META-INF/encryption.xml encrypts {_some(encrypted, 'file')} beyond fonts")
    if signs:
        epub.details.warnings.append(f"It is probably DRM-protected: {'; '.join(signs)}. PodBox does not check "
                                     "for DRM or decrypt books, so encrypted chapters will not read.")


# ---- FB2 -------------------------------------------------------------------------------------------------------


def _utf8_plausible(data):
    """utf8_plausible(): lead and continuation bytes only, a sequence cut by the window's end allowed."""
    index, size = 0, len(data)
    while index < size:
        byte = data[index]
        if byte < 0x80:
            index += 1
            continue
        if byte & 0xE0 == 0xC0:
            need = 2
        elif byte & 0xF0 == 0xE0:
            need = 3
        elif byte & 0xF8 == 0xF0:
            need = 4
        else:
            return False
        if index + need > size:
            return True
        if any(data[index + k] & 0xC0 != 0x80 for k in range(1, need)):
            return False
        index += need
    return True


def _sniff(head):
    """ts_charset_sniff(): a BOM, BOM-less UTF-16's NUL bytes, UTF-8 validity, else Windows-1252."""
    if head.startswith(b"\xef\xbb\xbf"):
        return "utf-8"
    if head.startswith(b"\xff\xfe"):
        return "utf-16-le"
    if head.startswith(b"\xfe\xff"):
        return "utf-16-be"
    if len(head) >= 16:
        pairs = len(head) // 2
        even, odd = head[0:pairs * 2:2].count(0), head[1:pairs * 2:2].count(0)
        if odd * 4 > pairs * 3 and even * 8 < pairs:
            return "utf-16-le"
        if even * 4 > pairs * 3 and odd * 8 < pairs:
            return "utf-16-be"
    return "utf-8" if _utf8_plausible(head) else "cp1252"


def _declared_names(head):
    """ts_charset_decl()'s reading: each encoding= value in the first 2 KiB, then each charset= value."""
    head = head[:2048]
    lowered = head.lower()
    for key in (b"encoding=", b"charset="):
        start = 0
        while (at := lowered.find(key, start)) >= 0 and at + len(key) < len(head):
            start = at + 1
            value_at = at + len(key) + (head[at + len(key):at + len(key) + 1] in (b'"', b"'"))
            if value := _CHARSET_VALUE.match(head, value_at).group():
                yield value.decode("latin-1")


def _declared(head, current):
    """ts_charset_decl(): the first declared encoding PodBox knows beats the guess, but never UTF-16's."""
    if current.startswith("utf-16"):
        return current
    for value in _declared_names(head):
        if charset := _CHARSETS.get(value.lower()):
            return charset
    return current


def _read_fb2(file, size):
    details = _Details("FB2")
    data = _read_at(file, 0, MAX_XML_BYTES)
    if not data:
        raise BookError("It is empty.")
    head = data[:4096]
    index = _declared(head[:512], _sniff(head[:512]))       # ts_fb2.c fb2_charset()
    sniffed = _sniff(head)                                  # ts_open() and open_markup()
    utf16 = sniffed.startswith("utf-16")
    names = list(_declared_names(head))
    known = next((name for name in names if name.lower() in _CHARSETS), None)
    if _declared(head, sniffed).startswith("utf-16") and not utf16:
        details.problem("It declares UTF-16 but is not UTF-16 text, so PodBox shows it as garbage.")
    elif index.startswith("utf-16"):
        details.warnings.append(
            "It is UTF-16 text. PodBox reads it, but its Books index cannot, so the shelf shows its file and "
            "folder names instead of its title and author, without its subjects, series or cover, and its "
            "pictures do not show.")
    elif known is not None and known.lower() == "koi8-r":
        details.warnings.append("PodBox reads its KOI8-R text as Windows-1251, so its Cyrillic letters show wrongly.")
    elif known is None and names:
        details.warnings.append(f'PodBox does not know its declared encoding "{names[0]}", '
                                "so letters outside ASCII may show wrongly.")
    codec = sniffed
    if not utf16 and names:
        with contextlib.suppress(LookupError):
            declared = codecs.lookup(names[0]).name
            if not declared.startswith(("utf-16", "utf-32")):
                codec = declared
    try:
        text = data.decode(codec, "replace")
    except (LookupError, ValueError):
        codec, text = sniffed, data.decode(sniffed, "replace")
    root = _FB2_ROOT.search(text)
    if root is None:
        raise BookError("It is not an FB2 book: it has no <FictionBook> element.")
    end = _FB2_DESCRIPTION_END.search(text, root.end())
    if end is None:
        if _FB2_DESCRIPTION.search(text, root.end()):
            details.warnings.append("Its description is over 2 MiB or not closed, so its details were not read.")
        else:
            details.described = not index.startswith("utf-16")
        return details
    try:
        element = ElementTree.fromstring(text[root.start():end.end()] + f"</{root.group(1)}>")
    except ElementTree.ParseError:
        details.warnings.append("Its description is not well-formed XML, so its details were not read.")
        return details
    cover_id = _fb2_details(element, details)
    details.described = not index.startswith("utf-16")
    if cover_id and not utf16:
        found = _fb2_cover_range(file, cover_id, codec)
        if found is not None:
            details.cover = ("base64",) + found
            details.has_cover = not index.startswith("utf-16")
    return details


def _fb2_details(root, details):
    """ts_fb2.c book_tag(): title-info's title, authors, genres, first sequence, language and cover's id."""
    info = next((element for element in root.iter() if _name(element) == "title-info"), None)
    cover_id = ""
    if info is None:
        return cover_id
    for element in info.iter():
        name = _name(element)
        if name == "book-title":
            details.title = details.title or _text(element)
        elif name == "author":
            parts = {}
            for part in element.iter():
                if _name(part) in ("first-name", "middle-name", "last-name", "nickname"):
                    parts[_name(part)] = _text(part)
            names = (parts.get("first-name"), parts.get("middle-name"), parts.get("last-name"))
            if author := " ".join(part for part in names if part) or parts.get("nickname", ""):
                details.authors.append(author)
        elif name == "genre":
            _add_subject(details.subjects, _text(element).replace("_", " "))
        elif name == "sequence" and not details.series:
            series, number = _attribute_any(element, "name"), _attribute_any(element, "number")
            if series is not None:
                details.series = _fold(series)
            if number is not None:
                details.position = _series_position(number)
        elif name == "lang":
            details.language = details.language or _text(element)
        elif name == "coverpage" and not cover_id:
            for image in element.iter():
                href = _attribute_any(image, "href") if _name(image) == "image" else None
                if href and href.startswith("#") and len(href) > 1:
                    cover_id = href[1:]
                    break
    return cover_id


def _fb2_attribute(tag, name):
    """fb2_attr(): the quoted value of the first attribute called name or ending in :name."""
    size = len(name)
    for at in range(1, len(tag)):
        if tag[at - 1] not in " :\t\n" or tag[at:at + size].lower() != name or tag[at + size:at + size + 1] != "=":
            continue
        quote = tag[at + size + 1:at + size + 2]
        if quote not in ("'", '"'):
            continue
        end = tag.find(quote, at + size + 2)
        return tag[at + size + 2:] if end < 0 else tag[at + size + 2:end]
    return None


def _stream_search(file, pattern, offset, accept=None):
    """The first match at or after offset that accept takes, read a megabyte at a time: (start, end) or None."""
    overlap, buffer, base = 8192, b"", offset
    file.seek(offset)
    while True:
        chunk = file.read(1 << 20)
        buffer += chunk
        limit = max(0, len(buffer) - overlap) if chunk else len(buffer)
        for match in pattern.finditer(buffer):
            if match.start() >= limit:
                break
            if accept is None or accept(match):
                return base + match.start(), base + match.end()
        if not chunk:
            return None
        buffer, base = buffer[limit:], base + limit


def _fb2_cover_range(file, cover_id, codec):
    """ts_fb2.c: the base64 text of the <binary> the coverpage names, as offsets, or None."""
    def named(match):
        ident = _fb2_attribute("binary" + match.group(1).decode("latin-1"), "id")
        return ident is not None and ident.encode("latin-1").decode(codec, "replace") == cover_id

    opening = _stream_search(file, _BINARY_OPEN, 0, named)
    closing = _stream_search(file, _BINARY_CLOSE, opening[1]) if opening else None
    return (opening[1], closing[0]) if closing else None


# ---- MOBI, AZW3 and PalmDOC ------------------------------------------------------------------------------------


def _palm_text(value, utf8):
    """book_str(): an EXTH or name value as UTF-8 or Windows-1252, to its first NUL."""
    return value.split(b"\0", 1)[0].decode("utf-8" if utf8 else "cp1252", "replace")


def _palm_database(header, size):
    """Whether a header that is neither BOOKMOBI nor TEXtREAd is still a plausible Palm database."""
    if len(header) < 78 or b"\0" not in header[:32]:
        return False
    if any(byte < 0x20 or byte == 0x7F for byte in header[:32].split(b"\0", 1)[0]):
        return False
    (count,) = struct.unpack_from(">H", header, 76)
    return all(0x20 <= byte < 0x7F for byte in header[60:68]) and 1 <= count and 78 + 8 * count <= size


def _foreign_palm(header, size):
    """A Kindle or Palm file that ts_mobi.c open_container() refuses for want of a BOOKMOBI header."""
    if header.startswith(b"\xeaDRMION\xee"):
        return _Details("KFX").problem("It is a Kindle KFX book locked with DRM; PodBox reads only MOBI and AZW3 "
                                       "(BOOKMOBI) books.")
    if header.startswith(b"CONT"):
        return _Details("KFX").problem("It is a Kindle KFX book; PodBox reads only MOBI and AZW3 (BOOKMOBI) "
                                       "books, so convert it to AZW3 or EPUB.")
    if header.startswith(b"TPZ"):
        return _Details("Topaz").problem("It is a Kindle Topaz book; PodBox reads only MOBI and AZW3 (BOOKMOBI) "
                                         "books.")
    if header.startswith(b"PK\x03\x04"):
        return _Details("ZIP").problem("It is a ZIP archive, not a MOBI book, so PodBox's Books index cannot read "
                                       "it; an EPUB needs the .epub extension.")
    if _palm_database(header, size):
        kind = header[60:68]
        known = f" ({_PALM_TYPES[kind]})" if kind in _PALM_TYPES else ""
        return _Details("PDB").problem(f"It is a Palm database of type {kind.decode('ascii')}{known}, not a "
                                       "PalmDOC or MOBI book; PodBox reads only TEXtREAd and BOOKMOBI databases.")
    raise BookError("It is not a MOBI, AZW3 or PalmDOC book (it has no BOOKMOBI or TEXtREAd header).")


def _read_palm(file, size):
    """ts_mobi.c open_container() and ts_mobi_book()."""
    header = _read_at(file, 0, 78)
    kind = header[60:68]
    if kind not in (b"BOOKMOBI", b"TEXtREAd"):
        return _foreign_palm(header, size)
    plain = kind == b"TEXtREAd"
    details = _Details("PDB" if plain else "MOBI")
    if plain:  # the database's own name, with spaces for its underscores
        details.title = header[:32].split(b"\0", 1)[0].replace(b"_", b" ").decode("cp1252", "replace")
    if len(header) < 78:
        return details.problem("It is cut short.")
    (count,) = struct.unpack_from(">H", header, 76)
    if count < 2:
        return details.problem("It has no text records.")
    table = file.read(8 * count)
    if len(table) < 8 * count:
        return details.problem("Its record list is cut short.")
    offsets = [struct.unpack_from(">I", table, 8 * index)[0] for index in range(count)] + [size & 0xFFFFFFFF]
    if any(first > second for first, second in zip(offsets, offsets[1:])):
        return details.problem("Its record list is out of order, so PodBox cannot read it.")
    length = min(offsets[1] - offsets[0], RECORD_MAX)
    record = _read_at(file, offsets[0], length)
    if length < 16 or len(record) < length:
        return details.problem("Its first record is too short.")
    compression, text_records, lock = (struct.unpack_from(">H", record, at)[0] for at in (0, 8, 12))
    if lock and plain:
        details.problem(f"Its PalmDOC header keeps a reading position in bytes 12-13 ({lock}), which PodBox "
                        "takes for a DRM lock, so it refuses the book.")
    elif lock:
        details.problem(f"It is locked with DRM (MOBI encryption type {lock}); PodBox refuses it.")
    if compression == HUFF_CDIC:
        details.problem("It uses HUFF/CDIC compression, which PodBox does not support.")
    elif compression not in (1, 2):
        details.problem(f"It uses compression type {compression}; PodBox reads only uncompressed and "
                        "PalmDOC-compressed text.")
    if not 1 <= text_records < count:
        details.problem(f"Its header counts {text_records:,} text records in {count:,} records, "
                        "so PodBox cannot read it.")
    cover = _mobi_header(record, count, details) if not plain and length >= 132 and record[16:20] == b"MOBI" else None
    details.described = True
    if cover is not None:
        details.cover = ("range", offsets[cover], offsets[cover + 1] - offsets[cover])
        details.has_cover = not details.problems
    return details


def _mobi_header(record, count, details):
    """The MOBI header's version, encoding, full name and EXTH records; the cover's record index or None."""
    length = len(record)
    header_length, encoding, version = (struct.unpack_from(">I", record, at)[0] for at in (20, 28, 36))
    first_image, name_at, name_length, flags = (struct.unpack_from(">I", record, at)[0] for at in (108, 84, 88, 128))
    utf8 = encoding == 65001
    if version >= 8:  # KF8 alone; a joint MOBI/KF8 file is read through its MOBI half
        details.format = "AZW3"
    if name_at < length and name_length <= length - name_at:
        details.title = _palm_text(record[name_at:name_at + name_length], utf8)
    exth = 16 + header_length
    if not flags & 0x40 or header_length > length - 28 or record[exth:exth + 4] != b"EXTH":
        return None
    cover, cover_seen = None, False
    (left,) = struct.unpack_from(">I", record, exth + 8)
    position = exth + 12
    while left and position + 8 <= length:
        kind, size = struct.unpack_from(">II", record, position)
        if size < 8 or size > length - position:
            break
        value = record[position + 8:position + size]
        if kind == 503:  # each one replaces the last
            details.title = _palm_text(value, utf8)
        elif kind == 100:
            if author := _palm_text(value, utf8):
                details.authors.append(author)
        elif kind == 105:
            _add_subject(details.subjects, _palm_text(value, utf8))
        elif kind == 524:
            details.language = details.language or _palm_text(value, utf8)
        elif kind == 201 and size == 12 and not cover_seen and first_image != 0xFFFFFFFF:
            cover_seen = True  # exth_cover(): the first, counted from the first image record, in 32 bits
            (index,) = struct.unpack_from(">I", value)
            record_index = (first_image + index) & 0xFFFFFFFF
            if record_index < count and (index + 1) & 0xFFFFFFFF:
                cover = record_index
        position += size
        left -= 1
    return cover
