# SPDX-License-Identifier: GPL-2.0-only
"""Read-only checks of PodBox game carts (``.pbg``) and their shelf logos.

A cart is a run of little-endian chunks: a 4-byte ASCII tag, a u32 length,
the data and a CRC-32 of the data, starting with the PBG1 header. The layouts
follow PodBox's ``arcade/sdk/src/cart.js``, ``compiler.js`` and ``assets.js``
and the player's ``loader.c``, ``shelf.c`` and ``core_draw.c``. Nothing here
runs a cart; its bytecode, constants and assets are checked by the player
when the game loads.
"""
from __future__ import annotations

import os
import stat
import struct
import zlib
from dataclasses import dataclass

SUPPORTED_FORMATS = (1, 2, 3)
SUPPORTED_API = 1
LOGO_SIZE = 44
MAX_CART_BYTES = 8 * 1024 * 1024
RATES = (20, 25, 33, 50)
REQUIRED_CHUNKS = ("CODE", "CNST", "GLOB")
HEADER_BYTES = 20
NAME_BYTES = 31                         # shelf.c: char name[32]
LAZY_MAX = 64                           # vm.h: MAPC and IMGC chunks, each
LOGO_MAX_BYTES = LOGO_SIZE * LOGO_SIZE + 64   # shelf.c logo_load(): larger LOGOs are not shown
MUSIC_MODES = ("listen", "control", "own")
META_FIELDS = {1: "name", 2: "author", 3: "version", 4: "help"}
# core_draw.c default_rgb: the colours of a cart without PALS
DEFAULT_RGB = (0x000000, 0x1A2244, 0x6B2A5E, 0x0F6640, 0x8A5236, 0x4F4A52, 0xB8B4BC, 0xF6F2EA,
               0xE8304A, 0xF5962A, 0xF8E43C, 0x3CD250, 0x2F9CF0, 0x7E7AA8, 0xF27AB4, 0xF9C89A)


class CartError(ValueError):
    pass


def _shelf_cut(raw, limit=NAME_BYTES):
    """At most limit bytes, cut before a UTF-8 continuation byte as shelf.c meta_text() cuts."""
    k = min(len(raw), limit)
    while 0 < k < len(raw) and raw[k] & 0xC0 == 0x80:
        k -= 1
    return raw[:k]


@dataclass(frozen=True)
class Cart:
    size: int
    format: int
    api: int
    rate: int
    menu_button: int
    music_mode: str
    no_suspend: bool
    cart_id: str
    name: str
    author: str
    version: str
    help: str
    chunks: tuple[str, ...]
    has_logo: bool

    @property
    def compatible(self) -> bool:
        return self.format in SUPPORTED_FORMATS and self.api <= SUPPORTED_API

    @property
    def problems(self) -> tuple[str, ...]:
        """Why this PodBox would refuse the cart; empty when it is compatible."""
        found = []
        if self.format not in SUPPORTED_FORMATS:
            if self.format > max(SUPPORTED_FORMATS):
                found.append(f"Needs a newer PodBox (cart format {self.format}).")
            else:
                found.append(f"Unknown cart format {self.format}.")
        if self.api > SUPPORTED_API:
            found.append(f"Needs a newer PodBox (API {self.api}).")
        return tuple(found)

    def display_name(self, filename) -> str:
        """The name the Arcade shelf shows, as shelf.c read_cart() makes it.

        The META name cut to 31 bytes before a character, else the file's
        name cut the same way and then stripped from its last dot.
        """
        name = _shelf_cut(self.name.encode("utf-8")).split(b"\0", 1)[0]
        if not name:
            name = _shelf_cut(os.fsencode(os.path.basename(os.fspath(filename))))
            dot = name.rfind(b".")
            if dot >= 0:
                name = name[:dot]
        return name.decode("utf-8", errors="replace")


def lz4_decompress(src, size: int) -> bytes:
    """Unpack an LZ4 block into exactly size bytes, as PodBox's lz4_decode() does.

    The output never grows past size; malformed data, or data that makes any
    other number of bytes, raises CartError.
    """
    src = bytes(src)
    if size < 0:
        raise ValueError("size must not be negative.")
    end, s = len(src), 0
    out = bytearray()

    def broken():
        return CartError(f"The LZ4 data is malformed or does not unpack to {size} bytes.")

    def extend(value):
        nonlocal s
        while True:
            if s >= end:
                raise broken()
            byte = src[s]
            s += 1
            value += byte
            if byte != 255:
                return value

    while s < end:
        token = src[s]
        s += 1
        literals = token >> 4
        if literals == 15:
            literals = extend(literals)
        if literals > end - s or literals > size - len(out):
            raise broken()
        out += src[s:s + literals]
        s += literals
        if s >= end:
            break                       # the last sequence has no match
        if end - s < 2:
            raise broken()
        offset = src[s] | src[s + 1] << 8
        s += 2
        done = len(out)
        if not offset or offset > done:
            raise broken()
        length = (token & 15) + 4
        if token & 15 == 15:
            length = extend(length)
        if length > size - done:
            raise broken()
        if offset >= length:
            out += out[done - offset:done - offset + length]
        else:                           # an overlapping match repeats its last offset bytes
            pattern = out[done - offset:done]
            whole, rest = divmod(length, offset)
            out += pattern * whole + pattern[:rest]
    if len(out) != size:
        raise broken()
    return bytes(out)


def _walk(data):
    """Each chunk's (tag, data) in file order, every header, payload and CRC checked."""
    view = memoryview(data).cast("B")
    total = len(view)
    if not total:
        raise CartError("The file is empty; it is not a PodBox game.")
    if bytes(view[:4]) != b"PBG1":
        raise CartError("Not a PodBox game: the file does not start with a PBG1 header.")
    chunks, lazy, at = [], {"MAPC": 0, "IMGC": 0}, 0
    while at < total:
        if total - at < 8:
            raise CartError(f"The game file is damaged: {total - at} unexpected bytes follow the last chunk.")
        raw = bytes(view[at:at + 4])
        if not all(0x20 <= byte <= 0x7E for byte in raw):
            raise CartError(f"The game file is damaged: the chunk at byte {at} has an invalid tag {raw!r}.")
        tag = raw.decode("ascii")
        (length,) = struct.unpack_from("<I", view, at + 4)
        start = at + 8
        if length > total - start or total - start - length < 4:
            raise CartError(f"The game file is damaged: chunk {tag} at byte {at} is truncated.")
        payload = view[start:start + length]
        (crc,) = struct.unpack_from("<I", view, start + length)
        if zlib.crc32(payload) != crc:
            raise CartError(f"The game file is damaged: chunk {tag} at byte {at} fails its CRC check.")
        if tag in lazy:
            lazy[tag] += 1
            if lazy[tag] > LAZY_MAX:
                raise CartError(f"The game has more than {LAZY_MAX} {tag} chunks; PodBox loads at most "
                                f"{LAZY_MAX} maps and {LAZY_MAX} lazy images.")
        chunks.append((tag, payload))
        at = start + length + 4
    return chunks


def _meta(payloads):
    """META's texts by field name; a later META chunk overrides an earlier one's fields."""
    fields = {}
    for payload in payloads:
        own, at, end = {}, 0, len(payload)
        while at < end:
            if end - at < 3:
                raise CartError("The game file is damaged: the META chunk ends inside an entry.")
            tag = payload[at]
            (length,) = struct.unpack_from("<H", payload, at + 1)
            at += 3
            if length > end - at:
                raise CartError(f"The game file is damaged: META entry {tag} runs past the end of its chunk.")
            key = META_FIELDS.get(tag)
            if key and key not in own:  # shelf.c meta_text() takes the first entry with a tag
                own[key] = bytes(payload[at:at + length]).decode("utf-8", errors="replace")
            at += length
        fields.update(own)
    return fields


def parse_cart(data: bytes) -> Cart:
    """Check a cart's container and read its header and META texts.

    Raises CartError for a file the player cannot load as a game. A cart for
    a newer PodBox (format or API) parses; Cart.problems says why it would be
    refused.
    """
    chunks = _walk(data)
    tags = tuple(tag for tag, _ in chunks)
    found = {tag: payload for tag, payload in chunks}     # the player's loader keeps a tag's last chunk
    missing = [tag for tag in REQUIRED_CHUNKS if tag not in found]
    if missing:
        raise CartError("The game file is damaged: it has no " + ", ".join(missing) + " chunk"
                        + ("s." if len(missing) > 1 else "."))
    header = found["PBG1"]
    if len(header) < HEADER_BYTES:
        raise CartError(f"The game file is damaged: its PBG1 header is {len(header)} bytes, not {HEADER_BYTES}.")
    fmt, api, rate, menu_button, music, flags = struct.unpack_from("<HHBBBB", header)
    if fmt in SUPPORTED_FORMATS and api <= SUPPORTED_API and rate not in RATES:
        raise CartError(f"The game file is damaged: its frame rate is {rate}; PodBox plays at "
                        + ", ".join(str(value) for value in RATES[:-1]) + f" or {RATES[-1]}.")
    meta = _meta([payload for tag, payload in chunks if tag == "META"])
    return Cart(
        size=memoryview(data).nbytes, format=fmt, api=api, rate=rate, menu_button=menu_button,
        music_mode=MUSIC_MODES[music] if music < len(MUSIC_MODES) else "unknown", no_suspend=bool(flags & 1),
        cart_id=bytes(header[12:20]).hex(), name=meta.get("name", ""), author=meta.get("author", ""),
        version=meta.get("version", ""), help=meta.get("help", ""), chunks=tags, has_logo="LOGO" in found)


def read_cart(path, *, max_bytes: int = MAX_CART_BYTES) -> Cart:
    """Parse a cart file, refusing links, non-regular files and files over max_bytes unread."""
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 1:
        raise ValueError("max_bytes must be a positive whole number.")
    path = os.fspath(path)
    label = os.fsdecode(os.path.basename(path)) or os.fsdecode(path)
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode):
        raise CartError(f'"{label}" is a symbolic link; choose the game file itself.')
    if not stat.S_ISREG(info.st_mode):
        raise CartError(f'"{label}" is not a regular file.')
    if info.st_size > max_bytes:
        raise CartError(f'"{label}" is {info.st_size:,} bytes; game files over {max_bytes:,} bytes are refused.')
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as file:
        opened = os.fstat(file.fileno())
        if not stat.S_ISREG(opened.st_mode):
            raise CartError(f'"{label}" changed while it was opened.')
        data = file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise CartError(f'"{label}" is over {max_bytes:,} bytes; game files that large are refused.')
    return parse_cart(data)


def _first_palette(pals):
    """PALS's first palette as RGB bytes, or None when absent or malformed (core_draw.c palette_in())."""
    if pals is None or len(pals) < 3 or pals[0] < 1:
        return None
    (count,) = struct.unpack_from("<H", pals, 1)
    if not count or count > 256 or len(pals) - 3 < count * 3:
        return None
    return bytes(pals[3:3 + count * 3])


def logo_image(data: bytes):
    """The cart's shelf logo as an RGB PIL image, or None for a cart without a LOGO chunk.

    The LOGO's indices are coloured with the first PALS palette, or PodBox's
    sixteen colours when the cart has no usable PALS; an index past the
    palette is black. Raises CartError for a damaged container or LOGO.
    """
    found = {tag: payload for tag, payload in _walk(data)}
    logo = found.get("LOGO")
    if logo is None:
        return None
    if len(logo) > LOGO_MAX_BYTES:
        raise CartError(f"The logo is {len(logo):,} bytes; the player shows logos of at most {LOGO_MAX_BYTES:,}.")
    if len(logo) < 8:
        raise CartError("The logo is damaged: its header is truncated.")
    width, height, packed = struct.unpack_from("<HHI", logo)
    if not width or not height or width * height > LOGO_SIZE * LOGO_SIZE:
        raise CartError(f"The logo is damaged: {width}x{height} pixels do not fit {LOGO_SIZE}x{LOGO_SIZE}.")
    if packed > len(logo) - 8:
        raise CartError("The logo is damaged: its packed pixels run past the end of the chunk.")
    try:
        pixels = lz4_decompress(logo[8:8 + packed], width * height)
    except CartError as exc:
        raise CartError(f"The logo is damaged: {exc}") from exc
    palette = _first_palette(found.get("PALS"))
    if palette is None:
        palette = b"".join(colour.to_bytes(3, "big") for colour in DEFAULT_RGB)
    from PIL import Image

    image = Image.frombytes("P", (width, height), pixels)
    image.putpalette(palette + bytes(768 - len(palette)))
    return image.convert("RGB")
