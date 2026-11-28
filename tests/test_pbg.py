"""PodBox .pbg cart checks against synthetic carts built as PodBox's SDK writes them."""
import os
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from rockbox_manager import pbg

CART_ID = bytes.fromhex("3f9a0c1d2e4b5a67")
RED, GREEN, BACK = (255, 0, 0), (0, 255, 0), (10, 20, 30)


def chunk(tag, data):
    return tag + struct.pack("<I", len(data)) + data + struct.pack("<I", zlib.crc32(data))


def header(fmt=2, api=1, rate=33, menu=0, music=0, flags=0, cart_id=CART_ID):
    """compiler.js header(): format, api, rate, menu button, music level, flags, memory, id."""
    return struct.pack("<HHBBBBI", fmt, api, rate, menu, music, flags, 0) + cart_id


def meta(*entries):
    """compiler.js meta(): (tag, text) entries, each a u8 tag, u16 length and UTF-8."""
    out = b""
    for tag, text in entries:
        raw = text if isinstance(text, bytes) else text.encode("utf-8")
        out += struct.pack("<BH", tag, len(raw)) + raw
    return out


def palettes(*colours):
    """assets.js PALS: a palette count; each palette's entry count, then r, g and b bytes."""
    return struct.pack("<BH", 1, len(colours)) + bytes(value for colour in colours for value in colour)


def logo_chunk(packed, width=pbg.LOGO_SIZE, height=pbg.LOGO_SIZE):
    """assets.js LOGO: width, height, LZ4 size, LZ4 pixels."""
    return struct.pack("<HHI", width, height, len(packed)) + packed


def sdk_lz4_compress(src):
    """A port of arcade/sdk/src/lz4.js lz4Compress(), the SDK's greedy compressor."""
    n, out, table = len(src), bytearray(), [-1] * (1 << 14)
    anchor = i = 0

    def length(extra):
        while extra >= 255:
            out.append(255)
            extra -= 255
        out.append(extra)

    def sequence(lit, offset, mlen):
        ml = mlen - 4 if mlen else 0
        out.append((15 if lit >= 15 else lit) << 4 | (15 if mlen and ml >= 15 else ml))
        if lit >= 15:
            length(lit - 15)
        out.extend(src[anchor:anchor + lit])
        if not mlen:
            return
        out.extend((offset & 0xFF, offset >> 8))
        if ml >= 15:
            length(ml - 15)

    while i + 12 <= n:
        value = int.from_bytes(src[i:i + 4], "little")
        key = (value * 2654435761 & 0xFFFFFFFF) >> 18
        ref, table[key] = table[key], i
        if ref >= 0 and i - ref < 65536 and src[ref:ref + 4] == src[i:i + 4]:
            size = 4
            while i + size < n - 5 and src[ref + size] == src[i + size]:
                size += 1
            sequence(i - anchor, i - ref, size)
            i += size
            anchor = i
        else:
            i += 1
    sequence(n - anchor, 0, 0)
    return bytes(out)


def logo_pixels():
    """44x44 indices: 1 and 2 alternating, then index 3 (past a three-colour palette) and 0."""
    return bytes([1, 2]) * 967 + bytes([3, 0])


def hand_packed_logo():
    """logo_pixels() as one overlapping match: literals 1, 2, a 1932-byte match at offset 2, literals 3, 0."""
    extra = 1932 - 4 - 15
    return (bytes([0x2F, 1, 2, 2, 0]) + bytes([255]) * (extra // 255) + bytes([extra % 255])
            + bytes([0x20, 3, 0]))


def build(*extra, pbg1=None, meta_entries=((1, "Cave Run"), (2, "Ada"), (3, "1.2"), (4, "Jump with Select.")),
          required=("CODE", "CNST", "GLOB")):
    """compiler.js chunk order: PBG1, META, CODE, CNST, GLOB, LINE, then assets and SRC_."""
    data = chunk(b"PBG1", header() if pbg1 is None else pbg1)
    if meta_entries is not None:
        data += chunk(b"META", meta(*meta_entries))
    for tag in required:
        data += chunk(tag.encode("ascii"), b"\x00\x00\x00\x00")
    data += chunk(b"LINE", b"\x00\x00\x00\x00")
    for tag, payload in extra:
        data += chunk(tag, payload)
    return data + chunk(b"SRC_", b"sources")


class CartParsingTests(unittest.TestCase):
    def test_valid_cart_with_meta_and_logo(self):
        data = build((b"PALS", palettes(BACK, RED, GREEN)), (b"LOGO", logo_chunk(sdk_lz4_compress(logo_pixels()))),
                     pbg1=header(fmt=3, rate=50, menu=1, music=2, flags=1))
        cart = pbg.parse_cart(data)
        self.assertEqual(cart.size, len(data))
        self.assertEqual((cart.format, cart.api, cart.rate, cart.menu_button), (3, 1, 50, 1))
        self.assertEqual(cart.music_mode, "own")
        self.assertTrue(cart.no_suspend)
        self.assertEqual(cart.cart_id, "3f9a0c1d2e4b5a67")
        self.assertEqual((cart.name, cart.author, cart.version, cart.help),
                         ("Cave Run", "Ada", "1.2", "Jump with Select."))
        self.assertEqual(cart.chunks, ("PBG1", "META", "CODE", "CNST", "GLOB", "LINE", "PALS", "LOGO", "SRC_"))
        self.assertTrue(cart.has_logo)
        self.assertTrue(cart.compatible)
        self.assertEqual(cart.problems, ())
        self.assertEqual(cart.display_name("cave.pbg"), "Cave Run")

        image = pbg.logo_image(data)
        self.assertEqual((image.mode, image.size), ("RGB", (44, 44)))
        self.assertEqual(image.getpixel((0, 0)), RED)
        self.assertEqual(image.getpixel((1, 0)), GREEN)
        self.assertEqual(image.getpixel((0, 1)), RED)
        self.assertEqual(image.getpixel((42, 43)), (0, 0, 0))      # index 3 is past the palette
        self.assertEqual(image.getpixel((43, 43)), BACK)

    def test_header_flags_and_music_modes(self):
        for level, mode in ((0, "listen"), (1, "control"), (2, "own"), (7, "unknown")):
            cart = pbg.parse_cart(build(pbg1=header(music=level)))
            self.assertEqual(cart.music_mode, mode)
            self.assertFalse(cart.no_suspend)
            self.assertFalse(cart.has_logo)
        self.assertTrue(pbg.parse_cart(build(pbg1=header(flags=0xFF))).no_suspend)
        self.assertFalse(pbg.parse_cart(build(pbg1=header(flags=0xFE))).no_suspend)

    def test_logo_without_pals_uses_podbox_colours_and_no_logo_is_none(self):
        data = build((b"LOGO", logo_chunk(hand_packed_logo())))
        image = pbg.logo_image(data)
        self.assertEqual(image.getpixel((0, 0)), (0x1A, 0x22, 0x44))
        self.assertEqual(image.getpixel((1, 0)), (0x6B, 0x2A, 0x5E))
        self.assertEqual(image.getpixel((42, 43)), (0x0F, 0x66, 0x40))
        self.assertEqual(image.getpixel((43, 43)), (0, 0, 0))
        self.assertIsNone(pbg.logo_image(build((b"PALS", palettes(RED)))))
        malformed = struct.pack("<BH", 1, 2) + bytes(RED)          # two entries declared, one present
        self.assertEqual(pbg.logo_image(build((b"PALS", malformed), (b"LOGO", logo_chunk(hand_packed_logo()))))
                         .getpixel((0, 0)), (0x1A, 0x22, 0x44))

    def test_not_a_cart(self):
        for data in (b"", b"PB", b"RIFF\x04\x00\x00\x00WAVE", chunk(b"META", meta((1, "x"))) + build()):
            with self.assertRaisesRegex(pbg.CartError, "empty|PBG1"):
                pbg.parse_cart(data)

    def test_bad_crc(self):
        data = bytearray(build())
        data[-5] ^= 1                                               # the last byte of SRC_'s data
        with self.assertRaisesRegex(pbg.CartError, "SRC_ .*CRC"):
            pbg.parse_cart(bytes(data))

    def test_truncated_chunk(self):
        data = build()
        for cut in (1, 4, 9, len(data) - 30):
            with self.assertRaisesRegex(pbg.CartError, "truncated|unexpected bytes"):
                pbg.parse_cart(data[:-cut])
        oversized = chunk(b"PBG1", header())[:4] + struct.pack("<I", 0xFFFFFFFF) + header()
        with self.assertRaisesRegex(pbg.CartError, "PBG1 at byte 0 is truncated"):
            pbg.parse_cart(oversized)

    def test_trailing_bytes(self):
        with self.assertRaisesRegex(pbg.CartError, "4 unexpected bytes"):
            pbg.parse_cart(build() + b"junk")
        with self.assertRaisesRegex(pbg.CartError, "invalid tag"):
            pbg.parse_cart(build() + b"\x00" * 12)

    def test_invalid_tag(self):
        with self.assertRaisesRegex(pbg.CartError, "invalid tag"):
            pbg.parse_cart(build((b"AB\x01D", b"")))

    def test_missing_required_chunks(self):
        for tag in pbg.REQUIRED_CHUNKS:
            with self.assertRaisesRegex(pbg.CartError, f"no {tag} chunk"):
                pbg.parse_cart(build(required=[name for name in pbg.REQUIRED_CHUNKS if name != tag]))
        with self.assertRaisesRegex(pbg.CartError, "no CODE, CNST, GLOB chunks"):
            pbg.parse_cart(build(required=()))

    def test_header_length(self):
        with self.assertRaisesRegex(pbg.CartError, "PBG1 header is 19 bytes"):
            pbg.parse_cart(build(pbg1=header()[:19]))
        # loader.c load_header() refuses only a header shorter than 20 bytes
        self.assertEqual(pbg.parse_cart(build(pbg1=header() + b"\x00" * 4)).cart_id, "3f9a0c1d2e4b5a67")

    def test_newer_format_and_api_are_problems_not_errors(self):
        cart = pbg.parse_cart(build(pbg1=header(fmt=4)))
        self.assertFalse(cart.compatible)
        self.assertEqual(cart.problems, ("Needs a newer PodBox (cart format 4).",))
        cart = pbg.parse_cart(build(pbg1=header(api=2)))
        self.assertFalse(cart.compatible)
        self.assertEqual(cart.problems, ("Needs a newer PodBox (API 2).",))
        cart = pbg.parse_cart(build(pbg1=header(fmt=0, api=3, rate=60)))
        self.assertEqual(cart.problems, ("Unknown cart format 0.", "Needs a newer PodBox (API 3)."))
        self.assertTrue(pbg.parse_cart(build(pbg1=header(fmt=1, api=0))).compatible)

    def test_rate_checked_for_compatible_carts(self):
        for rate in pbg.RATES:
            self.assertEqual(pbg.parse_cart(build(pbg1=header(rate=rate))).rate, rate)
        with self.assertRaisesRegex(pbg.CartError, "frame rate is 60; PodBox plays at 20, 25, 33 or 50"):
            pbg.parse_cart(build(pbg1=header(rate=60)))
        # loader.c checks format and API first, so a newer cart reports those instead
        self.assertEqual(pbg.parse_cart(build(pbg1=header(fmt=4, rate=60))).rate, 60)


class MetaTests(unittest.TestCase):
    def test_name_truncated_to_31_bytes_on_a_character_boundary(self):
        cases = (("a" * 31, "a" * 31), ("a" * 32, "a" * 31), ("a" * 30 + "é", "a" * 30),
                 ("a" * 29 + "é", "a" * 29 + "é"), ("€" * 11, "€" * 10), ("a" * 28 + "😀", "a" * 28))
        for name, shown in cases:
            cart = pbg.parse_cart(build(meta_entries=[(1, name)]))
            self.assertEqual(cart.name, name)
            self.assertEqual(cart.display_name("game.pbg"), shown)
            self.assertLessEqual(len(shown.encode("utf-8")), 31)

    def test_filename_fallback(self):
        for entries in (None, [(2, "Ada")], [(1, "")]):
            cart = pbg.parse_cart(build(meta_entries=entries))
            self.assertEqual(cart.name, "")
            self.assertEqual(cart.display_name("Cave Run.pbg"), "Cave Run")
            self.assertEqual(cart.display_name(Path("/Volumes/IPOD/Games/cave.v2.pbg")), "cave.v2")
            self.assertEqual(cart.display_name("README"), "README")
            # shelf.c cuts the file's name to 31 bytes before stripping from its last dot
            self.assertEqual(cart.display_name("my.game.version.2.long-name-here.pbg"), "my.game.version.2")
            self.assertEqual(cart.display_name("ééééééééééééééé.pbg"), "ééééééééééééééé")
            self.assertEqual(cart.display_name("éééééééééééééééé.pbg"), "ééééééééééééééé")

    def test_first_entry_wins_and_unknown_tags_are_skipped(self):
        cart = pbg.parse_cart(build(meta_entries=[(9, "skip"), (1, "First"), (1, "Second"), (4, "Help")]))
        self.assertEqual((cart.name, cart.help, cart.author, cart.version), ("First", "Help", "", ""))

    def test_invalid_utf8_is_replaced(self):
        cart = pbg.parse_cart(build(meta_entries=[(1, b"Bad\xff name"), (2, b"\xc3")]))
        self.assertEqual(cart.name, "Bad� name")
        self.assertEqual(cart.author, "�")

    def test_damaged_meta(self):
        for payload in (b"\x01\x05\x00abc", b"\x01\x03\x00abc\x02", b"\x01\x03"):
            start = len(chunk(b"PBG1", header()))
            data = chunk(b"PBG1", header()) + chunk(b"META", payload) + build(meta_entries=None)[start:]
            with self.assertRaisesRegex(pbg.CartError, "META"):
                pbg.parse_cart(data)

    def test_duplicate_chunks_follow_the_player(self):
        later = chunk(b"PBG1", header(cart_id=bytes(range(8)))) + chunk(b"META", meta((2, "Bo")))
        cart = pbg.parse_cart(build() + later)
        self.assertEqual(cart.cart_id, "0001020304050607")
        self.assertEqual((cart.name, cart.author), ("Cave Run", "Bo"))
        self.assertEqual(cart.chunks.count("PBG1"), 2)

    def test_lazy_chunk_limit(self):
        maps = [(b"MAPC", b"")] * pbg.LAZY_MAX
        self.assertEqual(pbg.parse_cart(build(*maps)).chunks.count("MAPC"), pbg.LAZY_MAX)
        with self.assertRaisesRegex(pbg.CartError, "more than 64 MAPC"):
            pbg.parse_cart(build(*maps, (b"MAPC", b"")))


class Lz4Tests(unittest.TestCase):
    def test_round_trips_the_sdk_compressor(self):
        samples = (b"", b"a", bytes(range(256)) * 3, b"\x07" * 5000, b"abcabcabcabd" * 400,
                   bytes((i * 7919) % 251 for i in range(4000)) + b"\x00" * 300 + bytes(range(40)))
        for sample in samples:
            self.assertEqual(pbg.lz4_decompress(sdk_lz4_compress(sample), len(sample)), sample)
        self.assertEqual(pbg.lz4_decompress(hand_packed_logo(), 1936), logo_pixels())

    def test_corrupt_lz4(self):
        packed = sdk_lz4_compress(logo_pixels())
        corrupt = {
            "zero offset": bytes([0x10, 1, 0, 0]),
            "offset before the start": bytes([0x10, 1, 2, 0]),
            "truncated offset": bytes([0x14, 1, 1]),
            "truncated literal length": bytes([0xF0]),
            "truncated match length": bytes([0x1F, 1, 1, 0]),
            "literals past the end": bytes([0x50, 1, 2]),
            "short output": packed[:-1],
            "bytes after the last literals": packed + bytes([0x10, 9]),
        }
        for label, data in corrupt.items():
            with self.subTest(label), self.assertRaises(pbg.CartError):
                pbg.lz4_decompress(data, len(logo_pixels()))
        for data, size in ((sdk_lz4_compress(b"abc"), 2), (bytes([0x10, 1, 1, 0]), 4), (b"", 1)):
            with self.subTest(size=size), self.assertRaisesRegex(pbg.CartError, f"unpack to {size} bytes"):
                pbg.lz4_decompress(data, size)
        self.assertEqual(pbg.lz4_decompress(bytes([0x10, 1, 1, 0]), 5), b"\x01" * 5)

    def test_corrupt_logo(self):
        good = hand_packed_logo()
        cases = (
            ("unpack", logo_chunk(good[:-1])),
            ("unpack", logo_chunk(bytes([0x10, 1, 0, 0]))),
            ("fit", logo_chunk(good, width=45)),
            ("fit", logo_chunk(good, width=0)),
            ("run past", struct.pack("<HHI", 44, 44, len(good) + 1) + good),
            ("truncated", b"\x2c\x00\x2c\x00"),
            ("at most 2,000", logo_chunk(good) + bytes(2000)),
        )
        for expected, payload in cases:
            with self.subTest(expected), self.assertRaisesRegex(pbg.CartError, f"logo .*{expected}"):
                pbg.logo_image(build((b"LOGO", payload)))
        # the player also accepts other shapes of at most 44x44 pixels, and LZ4 data shorter than the chunk
        image = pbg.logo_image(build((b"LOGO", logo_chunk(good, width=22, height=88) + b"spare")))
        self.assertEqual(image.size, (22, 88))
        # a corrupt logo does not stop the cart itself from loading, as on the player
        self.assertTrue(pbg.parse_cart(build((b"LOGO", logo_chunk(good, width=45)))).has_logo)
        with self.assertRaisesRegex(pbg.CartError, "CRC"):
            damaged = bytearray(build((b"LOGO", logo_chunk(good))))
            damaged[-1] ^= 1
            pbg.logo_image(bytes(damaged))


class ReadCartTests(unittest.TestCase):
    def test_reads_a_regular_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cave.pbg"
            path.write_bytes(build())
            cart = pbg.read_cart(path)
            self.assertEqual(cart.name, "Cave Run")
            self.assertEqual(pbg.read_cart(str(path), max_bytes=len(build())).size, len(build()))

    def test_refuses_oversize_files_before_reading(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "big.pbg"
            path.write_bytes(build())
            with patch.object(pbg.os, "open", side_effect=AssertionError("opened")), \
                    self.assertRaisesRegex(pbg.CartError, "over .* bytes are refused"):
                pbg.read_cart(path, max_bytes=len(build()) - 1)
            with self.assertRaises(ValueError):
                pbg.read_cart(path, max_bytes=0)

    def test_refuses_symlinks_and_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cave.pbg"
            target.write_bytes(build())
            with self.assertRaisesRegex(pbg.CartError, "not a regular file"):
                pbg.read_cart(tmp)
            link = Path(tmp) / "link.pbg"
            try:
                os.symlink(target, link)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"symlinks unavailable: {exc}")
            with patch.object(pbg.os, "open", side_effect=AssertionError("opened")), \
                    self.assertRaisesRegex(pbg.CartError, "symbolic link"):
                pbg.read_cart(link)


if __name__ == "__main__":
    unittest.main()
