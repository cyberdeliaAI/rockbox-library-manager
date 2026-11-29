"""E-book checks against synthetic EPUB, FB2, MOBI and PalmDOC files built in temporary folders."""
import base64
import io
import os
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from rockbox_manager import ebooks


def picture(kind):
    out = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(out, kind)
    return out.getvalue()


JPEG, PNG = picture("JPEG"), picture("PNG")
CHAPTER = '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><body><p>Text</p></body></html>'
CONTAINER = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="{opf}" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""


def package(metadata, manifest, spine, version="2.0"):
    return f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="{version}" unique-identifier="id">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">{metadata}</metadata>
  <manifest>{manifest}</manifest>
  <spine toc="ncx">{spine}</spine>
</package>"""


EPUB2 = package(
    '<dc:title>Dune</dc:title><dc:creator opf:role="aut">Frank Herbert</dc:creator>'
    "<dc:creator>Brian Herbert</dc:creator><dc:language>en</dc:language>"
    + "".join(f"<dc:subject>{subject}</dc:subject>" for subject in
              ("Science Fiction", "Classics", "Science Fiction", "Desert", "Politics", "Ecology"))
    + '<meta name="calibre:series" content="Dune Chronicles"/><meta name="calibre:series_index" content="1.50"/>'
    '<meta name="cover" content="front"/>',
    '<item id="front" href="images/front.jpg" media-type="image/jpeg"/>'
    '<item id="ch1" href="text/ch1.xhtml" media-type="application/xhtml+xml"/>'
    '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
    '<itemref idref="ch1"/>')
EPUB2_FILES = (("OEBPS/images/front.jpg", JPEG), ("OEBPS/text/ch1.xhtml", CHAPTER), ("OEBPS/toc.ncx", "<ncx/>"))
ENCRYPTION = """<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container"
  xmlns:enc="http://www.w3.org/2001/04/xmlenc#">{}</encryption>"""
ENCRYPTED = ('<enc:EncryptedData><enc:EncryptionMethod Algorithm="{}"/><enc:CipherData>'
             '<enc:CipherReference URI="{}"/></enc:CipherData></enc:EncryptedData>')


def write_epub(path, opf, files=(), opf_path="OEBPS/content.opf", methods=None, extra=()):
    """An EPUB as calibre or Sigil lay one out; methods picks members' compression."""
    methods = methods or {}
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        for name, data in (("META-INF/container.xml", CONTAINER.format(opf=opf_path)), (opf_path, opf),
                           *files, *extra):
            archive.writestr(name, data, compress_type=methods.get(name, zipfile.ZIP_DEFLATED))
    return path


def zip64(data):
    """The same archive ended as zip64 does: a zip64 end record and locator, the classic record's fields maxed."""
    end = data.rfind(b"PK\x05\x06")
    count, size, offset = struct.unpack_from("<HII", data, end + 10)
    record = struct.pack("<4sQHHIIQQQQ", b"PK\x06\x06", 44, 45, 45, 0, 0, count, count, size, offset)
    locator = struct.pack("<4sIQI", b"PK\x06\x07", 0, end, 1)
    classic = struct.pack("<4sHHHHIIH", b"PK\x05\x06", 0, 0, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0)
    return data[:end] + record + locator + classic


FB2 = """<?xml version="1.0" encoding="{encoding}"?>
<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0" xmlns:l="http://www.w3.org/1999/xlink">
 <description>
  <title-info>
   <genre>sf_space</genre>
   <author><first-name>Аркадий</first-name><last-name>Стругацкий</last-name></author>
   <author><nickname>Boris</nickname></author>
   <book-title>Пикник на обочине</book-title>
   <coverpage><image l:href="#cover.jpg"/></coverpage>
   <lang>ru</lang>
   <sequence name="Мир Полудня" number="7"/>
  </title-info>
 </description>
 <body><section><p>Текст</p></section></body>
 <binary id="cover.jpg" content-type="image/jpeg">{cover}</binary>
</FictionBook>
"""


def fb2(encoding):
    return FB2.format(encoding=encoding, cover=base64.encodebytes(JPEG).decode("ascii"))


def palm(kind, records, name=b"Book_Name"):
    """A Palm database: name, dates, type and creator, the record list, then the records."""
    header = name.ljust(32, b"\0")[:32] + struct.pack(">HHIIIIII", 0, 0, 0, 0, 0, 0, 0, 0) + kind
    header += struct.pack(">IIH", 0, 0, len(records))
    table, offset = b"", 78 + 8 * len(records) + 2
    for index, record in enumerate(records):
        table += struct.pack(">IB", offset, 0) + index.to_bytes(3, "big")
        offset += len(record)
    return header + table + b"\0\0" + b"".join(records)


def mobi_record0(exth=(), title=b"Full Name", compression=2, encryption=0, version=6, first_image=2):
    """Record 0 as kindlegen and calibre write it: the PalmDOC header, a 232-byte MOBI header, EXTH, full name."""
    data = b"".join(struct.pack(">II", kind, 8 + len(value)) + value for kind, value in exth)
    block = b"EXTH" + struct.pack(">II", 12 + len(data), len(exth)) + data
    block += b"\0" * (-len(block) % 4)
    mobi = bytearray(232)
    mobi[:4] = b"MOBI"
    struct.pack_into(">IIII", mobi, 4, 232, 2, 65001, 0x1234)   # length, type, UTF-8, id
    struct.pack_into(">I", mobi, 20, version)
    struct.pack_into(">II", mobi, 68, 16 + 232 + len(block), len(title))
    struct.pack_into(">I", mobi, 92, first_image)
    struct.pack_into(">I", mobi, 112, 0x40 if exth else 0)
    palmdoc = struct.pack(">HHIHHHH", compression, 0, 11, 1, 4096, encryption, 0)
    return palmdoc + bytes(mobi) + block + title + b"\0\0"


EXTH = ((503, "Хроники".encode()), (100, b"Ursula K. Le Guin"), (100, b"Second Author"), (105, b"Fantasy"),
        (524, b"en"), (201, struct.pack(">I", 0)))


def mobi(**record0):
    return palm(b"BOOKMOBI", [mobi_record0(EXTH, **record0), b"Hello world", JPEG])


class EbookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def file(self, name, data):
        path = self.dir / name
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def test_is_book_matches_the_index_extensions_without_case(self):
        for name, expected in (("Dune.EPUB", True), ("a.Azw3", True), ("b.pdb", True), ("c.PRC", True),
                               ("notes.txt", False), ("epub", False), ("folder.epub/readme", False)):
            with self.subTest(name=name):
                self.assertIs(ebooks.is_book(name), expected)
        self.assertTrue(ebooks.is_book(Path("x.fb2")))

    def test_epub2_with_calibre_series_and_meta_cover(self):
        path = write_epub(self.dir / "dune.epub", EPUB2, EPUB2_FILES)
        book = ebooks.read_book(path)
        self.assertEqual((book.format, book.title, book.authors), ("EPUB", "Dune", ("Frank Herbert", "Brian Herbert")))
        self.assertEqual((book.series, book.series_index, book.language), ("Dune Chronicles", "1.5", "en"))
        self.assertEqual(book.subjects, ("Science Fiction", "Classics", "Desert", "Politics"))
        self.assertTrue(book.has_cover)
        self.assertEqual((book.problems, book.warnings, book.readable), ((), (), True))
        self.assertEqual(book.size, path.stat().st_size)
        self.assertEqual(ebooks.cover_bytes(path), JPEG)

    def test_epub3_collection_and_cover_image_beside_the_package(self):
        opf = package(
            "<dc:title>  The\n  Dispossessed </dc:title><dc:creator>Ursula K. Le Guin</dc:creator>"
            '<meta property="belongs-to-collection" id="c01">Hainish Cycle</meta>'
            '<meta refines="#c01" property="collection-type">series</meta>'
            '<meta refines="#c01" property="group-position">5</meta>',
            '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
            '<item id="art" href="Images/Front%20Art.png" media-type="image/png" properties="cover-image"/>'
            '<item id="c1" href="Text/c1.xhtml" media-type="application/xhtml+xml"/>',
            '<itemref idref="c1"/>', version="3.0")
        path = write_epub(self.dir / "d.epub", opf, (("book/Images/Front Art.png", PNG), ("book/Text/c1.xhtml",
                          CHAPTER), ("book/nav.xhtml", CHAPTER)), opf_path="book/package.opf")
        book = ebooks.read_book(path)
        self.assertEqual((book.title, book.authors), ("The Dispossessed", ("Ursula K. Le Guin",)))
        self.assertEqual((book.series, book.series_index), ("Hainish Cycle", "5"))
        self.assertTrue(book.has_cover and book.readable)
        self.assertEqual(book.warnings, ())
        self.assertEqual(ebooks.cover_bytes(path), PNG)

    def test_epub_cover_from_first_page_and_shelf_fallbacks(self):
        page = '<html><body><p>x</p><img alt="a > b" src="../img/plate.jpg"/></body></html>'
        files = (("OEBPS/text/p1.xhtml", page), ("OEBPS/img/plate.jpg", JPEG))
        manifest = ('<item id="p1" href="text/p1.xhtml" media-type="application/xhtml+xml"/>'
                    '<item id="pic" href="img/plate.jpg" media-type="image/jpeg"/>')
        path = write_epub(self.dir / "plain.epub", package("", manifest, '<itemref idref="p1"/>'), files)
        book = ebooks.read_book(path)
        self.assertTrue(book.has_cover and book.readable)
        self.assertEqual(ebooks.cover_bytes(path), JPEG)
        self.assertTrue(any("no title" in warning for warning in book.warnings), book.warnings)
        self.assertTrue(any("no author" in warning for warning in book.warnings), book.warnings)
        opf = package("<dc:title>Unknown</dc:title><dc:creator>A</dc:creator>", manifest, '<itemref idref="p1"/>')
        book = ebooks.read_book(write_epub(self.dir / "unknown.epub", opf, files))
        self.assertEqual(len(book.warnings), 1)
        self.assertIn("placeholder", book.warnings[0])

    def test_font_obfuscation_is_harmless_but_real_encryption_warns(self):
        fonts = ENCRYPTION.format(ENCRYPTED.format("http://ns.adobe.com/pdf/enc#RC", "OEBPS/fonts/a.otf")
                                  + ENCRYPTED.format("http://www.idpf.org/2008/embedding", "OEBPS/fonts/b.otf"))
        path = write_epub(self.dir / "fonts.epub", EPUB2, EPUB2_FILES, extra=(("META-INF/encryption.xml", fonts),))
        book = ebooks.read_book(path)
        self.assertEqual((book.problems, book.warnings), ((), ()))
        locked = ENCRYPTION.format(ENCRYPTED.format("http://www.w3.org/2001/04/xmlenc#aes128-cbc",
                                                    "OEBPS/text/ch1.xhtml"))
        path = write_epub(self.dir / "drm.epub", EPUB2, EPUB2_FILES,
                          extra=(("META-INF/encryption.xml", locked), ("META-INF/rights.xml", "<rights/>")))
        book = ebooks.read_book(path)
        self.assertTrue(book.readable)
        self.assertEqual(len(book.warnings), 1)
        self.assertIn("probably DRM-protected", book.warnings[0])
        self.assertIn("META-INF/rights.xml (Adobe)", book.warnings[0])
        self.assertIn("encrypts 1 file", book.warnings[0])

    def test_zip64_epub_is_refused_but_still_named(self):
        plain = write_epub(self.dir / "plain.epub", EPUB2, EPUB2_FILES)
        path = self.file("big.epub", zip64(plain.read_bytes()))
        with zipfile.ZipFile(path) as archive:   # still a valid archive to Python
            self.assertIn("OEBPS/content.opf", archive.namelist())
        book = ebooks.read_book(path)
        self.assertEqual(book.problems, (ebooks.ZIP64,))
        self.assertFalse(book.readable or book.has_cover)
        self.assertEqual((book.title, book.series), ("Dune", "Dune Chronicles"))
        self.assertEqual(ebooks.cover_bytes(path), JPEG)

    def test_members_packed_with_methods_podbox_cannot_unpack(self):
        chapter = write_epub(self.dir / "bz.epub", EPUB2, EPUB2_FILES,
                             methods={"OEBPS/text/ch1.xhtml": zipfile.ZIP_BZIP2})
        book = ebooks.read_book(chapter)
        self.assertFalse(book.readable)
        self.assertEqual(len(book.problems), 1)
        self.assertIn("1 chapter uses bzip2 compression", book.problems[0])
        self.assertEqual(book.title, "Dune")
        self.assertTrue(book.has_cover)
        opf = write_epub(self.dir / "lzma.epub", EPUB2, EPUB2_FILES, methods={"OEBPS/content.opf": zipfile.ZIP_LZMA})
        book = ebooks.read_book(opf)
        self.assertIn("package document (OEBPS/content.opf) uses LZMA compression", book.problems[0])
        self.assertEqual(book.title, "")
        cover = write_epub(self.dir / "cover.epub", EPUB2, EPUB2_FILES,
                           methods={"OEBPS/images/front.jpg": zipfile.ZIP_LZMA})
        book = ebooks.read_book(cover)
        self.assertTrue(book.readable)
        self.assertFalse(book.has_cover)
        self.assertTrue(any("cover image" in warning for warning in book.warnings), book.warnings)
        self.assertIsNone(ebooks.cover_bytes(cover))

    def test_spine_past_podbox_limit_and_crowded_archive(self):
        count = ebooks.SPINE_MAX + 1
        manifest = "".join(f'<item id="c{n}" href="c{n}.xhtml" media-type="application/xhtml+xml"/>'
                           for n in range(count))
        spine = "".join(f'<itemref idref="c{n}"/>' for n in range(count))
        files = [(f"OEBPS/c{n}.xhtml", CHAPTER) for n in range(count)]
        book = ebooks.read_book(write_epub(self.dir / "long.epub", package("<dc:title>L</dc:title>"
                                                                            "<dc:creator>A</dc:creator>",
                                                                            manifest, spine), files))
        self.assertEqual(book.problems, ("It has 2,049 chapters; PodBox reads only the first 2,048.",))
        self.assertTrue(any("arena exhausted" in warning for warning in book.warnings), book.warnings)

    def test_unpacking_is_capped_and_damaged_offsets_are_survived(self):
        bomb = self.dir / "bomb.epub"
        with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("META-INF/container.xml", b" " * (4 * ebooks.MAX_XML_BYTES))
        book = ebooks.read_book(bomb)
        self.assertEqual(book.problems, ())
        self.assertEqual(len(book.warnings), 1)   # no shelf guesses from details never read
        self.assertIn("over 2 MiB", book.warnings[0])
        data = bytearray(write_epub(self.dir / "plain.epub", EPUB2, EPUB2_FILES).read_bytes())
        end = data.rfind(b"PK\x05\x06")
        struct.pack_into("<I", data, end + 16, struct.unpack_from("<I", data, end + 16)[0] + 1)
        book = ebooks.read_book(self.file("shifted.epub", bytes(data)))   # Python's zipfile offsets go below 0
        self.assertIn("Its ZIP central directory is damaged.", book.problems)

    def test_zip_without_container_is_a_problem_not_an_error(self):
        path = self.dir / "bare.epub"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("OEBPS/a.xhtml", CHAPTER)
        book = ebooks.read_book(path)
        self.assertIn("no META-INF/container.xml", book.problems[0])

    def test_fb2_utf8_details_and_cover(self):
        path = self.file("picnic.fb2", fb2("UTF-8"))
        book = ebooks.read_book(path)
        self.assertEqual((book.format, book.title), ("FB2", "Пикник на обочине"))
        self.assertEqual(book.authors, ("Аркадий Стругацкий", "Boris"))
        self.assertEqual((book.subjects, book.language), (("sf space",), "ru"))
        self.assertEqual((book.series, book.series_index), ("Мир Полудня", "7"))
        self.assertTrue(book.has_cover and book.readable)
        self.assertEqual(book.warnings, ())
        self.assertEqual(ebooks.cover_bytes(path), JPEG)

    def test_fb2_utf16_opens_but_is_not_indexed(self):
        # ts_fb2.c fb2_charset() refuses UTF-16 for the index; ts_markup.c reads it through ts_charset.c
        path = self.file("wide.fb2", fb2("UTF-16").encode("utf-16"))
        book = ebooks.read_book(path)
        self.assertEqual(book.problems, ())
        self.assertEqual(len(book.warnings), 1)
        self.assertIn("UTF-16", book.warnings[0])
        self.assertEqual(book.title, "Пикник на обочине")
        self.assertFalse(book.has_cover)
        self.assertIsNone(ebooks.cover_bytes(path))
        book = ebooks.read_book(self.file("false.fb2", fb2("UTF-16")))
        self.assertIn("declares UTF-16 but is not", book.problems[0])

    def test_fb2_single_byte_encodings(self):
        book = ebooks.read_book(self.file("cp.fb2", fb2("windows-1251").encode("cp1251")))
        self.assertEqual((book.title, book.warnings, book.has_cover), ("Пикник на обочине", (), True))
        book = ebooks.read_book(self.file("koi.fb2", fb2("koi8-r").encode("koi8-r")))
        self.assertEqual(book.title, "Пикник на обочине")
        self.assertIn("KOI8-R", book.warnings[0])

    def test_mobi_exth_details_and_cover(self):
        path = self.file("book.mobi", mobi())
        book = ebooks.read_book(path)
        self.assertEqual((book.format, book.title), ("MOBI", "Хроники"))
        self.assertEqual(book.authors, ("Ursula K. Le Guin", "Second Author"))
        self.assertEqual((book.subjects, book.language), (("Fantasy",), "en"))
        self.assertTrue(book.has_cover and book.readable)
        self.assertEqual(book.warnings, ())
        self.assertEqual(ebooks.cover_bytes(path), JPEG)
        book = ebooks.read_book(self.file("book.azw3", mobi(version=8)))
        self.assertEqual((book.format, book.readable), ("AZW3", True))
        no_exth = palm(b"BOOKMOBI", [mobi_record0(), b"Hello world"])
        self.assertEqual(ebooks.read_book(self.file("n.mobi", no_exth)).title, "Full Name")

    def test_locked_and_huff_cdic_mobi_are_refused(self):
        book = ebooks.read_book(self.file("locked.azw", mobi(encryption=2)))
        self.assertFalse(book.readable or book.has_cover)
        self.assertIn("locked with DRM (MOBI encryption type 2)", book.problems[0])
        self.assertEqual(book.title, "Хроники")
        self.assertEqual(ebooks.cover_bytes(self.dir / "locked.azw"), JPEG)
        book = ebooks.read_book(self.file("huff.mobi", mobi(compression=ebooks.HUFF_CDIC)))
        self.assertEqual(book.problems, ("It uses HUFF/CDIC compression, which PodBox does not support.",))

    def test_kindle_and_palm_files_without_bookmobi(self):
        book = ebooks.read_book(self.file("kfx.azw", b"CONT" + bytes(200)))
        self.assertEqual(book.format, "KFX")
        self.assertIn("KFX", book.problems[0])
        book = ebooks.read_book(self.file("drm.azw", b"\xeaDRMION\xee" + bytes(200)))
        self.assertIn("locked with DRM", book.problems[0])
        book = ebooks.read_book(self.file("reader.pdb", palm(b"PNRdPPrs", [b"x" * 20, b"y" * 20])))
        self.assertEqual(book.format, "PDB")
        self.assertIn("eReader", book.problems[0])

    def test_palmdoc_title_and_position_quirk(self):
        record0 = struct.pack(">HHIHHI", 1, 0, 5, 1, 4096, 0)
        book = ebooks.read_book(self.file("doc.pdb", palm(b"TEXtREAd", [record0, b"Hello"], name=b"My_Book")))
        self.assertEqual((book.format, book.title, book.readable, book.has_cover), ("PDB", "My Book", True, False))
        self.assertTrue(any("no author" in warning for warning in book.warnings))
        self.assertIsNone(ebooks.cover_bytes(self.dir / "doc.pdb"))
        record0 = struct.pack(">HHIHHI", 1, 0, 5, 1, 4096, 0x10000)
        book = ebooks.read_book(self.file("kept.pdb", palm(b"TEXtREAd", [record0, b"Hello"])))
        self.assertIn("reading position", book.problems[0])

    def test_refuses_links_folders_oversize_and_other_extensions(self):
        target = write_epub(self.dir / "dune.epub", EPUB2, EPUB2_FILES)
        folder = self.dir / "folder.epub"
        folder.mkdir()
        with self.assertRaisesRegex(ebooks.BookError, "not a regular file"):
            ebooks.read_book(folder)
        with patch.object(ebooks.os, "open", side_effect=AssertionError("opened")), \
                self.assertRaisesRegex(ebooks.BookError, "books over .* bytes are refused"):
            ebooks.read_book(target, max_bytes=target.stat().st_size - 1)
        with self.assertRaises(ValueError):
            ebooks.read_book(target, max_bytes=0)
        with self.assertRaisesRegex(ebooks.BookError, "not a book"):
            ebooks.read_book(self.file("notes.txt", "text"))
        link = self.dir / "link.epub"
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlinks unavailable: {exc}")
        with patch.object(ebooks.os, "open", side_effect=AssertionError("opened")), \
                self.assertRaisesRegex(ebooks.BookError, "symbolic link"):
            ebooks.read_book(link)
        with self.assertRaisesRegex(ebooks.BookError, "symbolic link"):
            ebooks.cover_bytes(link)

    def test_garbage_is_not_a_book(self):
        for name in ("x.epub", "x.mobi", "x.azw3", "x.pdb", "x.fb2"):
            with self.subTest(name=name):
                path = self.file(name, b"\xff" * 300)
                with self.assertRaisesRegex(ebooks.BookError, f'"{name}": It'):
                    ebooks.read_book(path)
                self.assertIsNone(ebooks.cover_bytes(path))
        with self.assertRaises(ebooks.BookError):
            ebooks.read_book(self.file("empty.fb2", b""))


if __name__ == "__main__":
    unittest.main()
