"""Page rasters: binary PBM (P4) and binary PGM (P5) read into packed bits.

A raster holds one bit per pixel, MSB first, in the order the protocol writes
them (`lpw1.pack_row`): a 1 bit is ink, a 0 bit is paper, and every row is
padded to a byte boundary with zero bits.  The bit order of this module and the
protocol is the same thing, and a test holds them to it.
"""
from __future__ import annotations

import array
import sys
from dataclasses import dataclass
from pathlib import Path

from .lpw1 import lpw1


class RasterError(ValueError):
    """A raster file that cannot be read."""


@dataclass(frozen=True)
class Raster:
    """A one-bit image: `rows` holds one packed row per line of the page."""

    width: int
    height: int
    rows: tuple[bytes, ...]

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise RasterError(f"a raster is {self.width}x{self.height}")
        if len(self.rows) != self.height:
            raise RasterError(f"{len(self.rows)} rows for a height of {self.height}")
        want = lpw1.row_bytes(self.width)
        for index, row in enumerate(self.rows):
            if len(row) != want:
                raise RasterError(f"row {index} holds {len(row)} bytes, expected {want}")

    @property
    def row_bytes(self) -> int:
        """The bytes one row of this raster occupies."""
        return lpw1.row_bytes(self.width)

    def pixel(self, x: int, y: int) -> int:
        """The bit at (x, y): 1 for ink, 0 for paper."""
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise IndexError(f"({x}, {y}) is outside a {self.width}x{self.height} raster")
        return (self.rows[y][x >> 3] >> (7 - (x & 7))) & 1

    def bits(self, y: int) -> list[int]:
        """The bits of row `y`, one per pixel."""
        return lpw1.unpack_row(self.rows[y], self.width)

    def is_blank(self) -> bool:
        """True when the raster carries no ink at all."""
        return not any(any(row) for row in self.rows)


# PBM and PGM: a 1 bit is ink in a PBM (black), and in a PGM a sample darker
# than the threshold is ink.
_TO_BINARY = bytes.maketrans(b"\x00\x01", b"01")
_WHITESPACE = b" \t\r\n\v\f"


def pack_bits(bits: bytes) -> bytes:
    """Pack one byte per pixel (0 or 1) into bits, MSB first, zero padded.

    This is `lpw1.pack_row` for a row that is already a byte per pixel; it
    packs a whole row in one step instead of one pixel at a time.
    """
    if not bits:
        return b""
    binary = bits.translate(_TO_BINARY)
    spare = (-len(binary)) % 8
    return int(binary + b"0" * spare, 2).to_bytes((len(binary) + spare) // 8, "big")


def load(path: str | Path) -> Raster:
    """Read a page raster: a binary PBM (P4) or a binary PGM (P5).

    A PGM is thresholded at half of its maxval, the way `load_pgm` does.
    """
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as error:
        raise RasterError(f"{path}: {error}") from error
    magic = data[:2]
    if magic == b"P4":
        return _read_pbm(data)
    if magic == b"P5":
        return _read_pgm(data, None)
    raise RasterError(f"{path}: not a binary PBM (P4) or a binary PGM (P5): {magic!r}")


def load_pbm(path: str | Path) -> Raster:
    """Read a binary PBM (P4).  A 1 bit is ink."""
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as error:
        raise RasterError(f"{path}: {error}") from error
    if data[:2] != b"P4":
        raise RasterError(f"{path}: not a binary PBM (P4): {data[:2]!r}")
    return _read_pbm(data)


def load_pgm(path: str | Path, threshold: int | None = None) -> Raster:
    """Read a binary PGM (P5).  A sample darker than `threshold` is ink.

    The threshold defaults to half of maxval, so a mid grey prints no ink.
    """
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as error:
        raise RasterError(f"{path}: {error}") from error
    if data[:2] != b"P5":
        raise RasterError(f"{path}: not a binary PGM (P5): {data[:2]!r}")
    return _read_pgm(data, threshold)


def _header(data: bytes, count: int) -> tuple[list[int], int]:
    """Read `count` numbers from the header; return them and where the raster starts.

    The header of a PBM or PGM is whitespace separated numbers; a `#` runs to
    the end of the line and is a comment.  Exactly one whitespace character
    follows the last number, and the raster data starts after it.
    """
    values: list[int] = []
    index = 2
    size = len(data)
    for number in range(count):
        while True:
            while index < size and data[index] in _WHITESPACE:
                index += 1
            if index < size and data[index : index + 1] == b"#":
                while index < size and data[index] not in (10, 13):
                    index += 1
                continue
            break
        if index >= size:
            raise RasterError("the header ends before the raster data")
        start = index
        while index < size and data[index] not in _WHITESPACE and data[index : index + 1] != b"#":
            index += 1
        token = data[start:index]
        if not token.isdigit():
            raise RasterError(f"the header holds {token!r} where a number was expected")
        values.append(int(token))
        if index < size and data[index : index + 1] == b"#":
            while index < size and data[index] not in (10, 13):
                index += 1
        if number == count - 1:
            if index >= size or data[index] not in _WHITESPACE:
                raise RasterError("the header does not end with whitespace")
            index += 1  # exactly one whitespace character ends the header
            if data[index - 1 : index] == b"\r" and data[index : index + 1] == b"\n":
                index += 1  # a CRLF line ending is one break
    return values, index


def _read_pbm(data: bytes) -> Raster:
    (width, height), offset = _header(data, 2)
    if width <= 0 or height <= 0:
        raise RasterError(f"the raster is {width}x{height}")
    row_bytes = lpw1.row_bytes(width)
    want = height * row_bytes
    body = data[offset : offset + want]
    if len(body) != want:
        raise RasterError(f"the raster holds {len(body)} bytes, expected {want}")
    rows = tuple(
        _mask_padding(body[y * row_bytes : (y + 1) * row_bytes], width) for y in range(height)
    )
    return Raster(width, height, rows)


def _read_pgm(data: bytes, threshold: int | None) -> Raster:
    (width, height, maxval), offset = _header(data, 3)
    if width <= 0 or height <= 0:
        raise RasterError(f"the raster is {width}x{height}")
    if maxval <= 0 or maxval > 65535:
        raise RasterError(f"maxval is {maxval}, the format allows 1..65535")
    if threshold is None:
        threshold = (maxval + 1) // 2
    if not 0 <= threshold <= maxval:
        raise RasterError(f"the threshold {threshold} is outside 0..{maxval}")
    sample_bytes = 1 if maxval < 256 else 2
    want = width * height * sample_bytes
    body = data[offset : offset + want]
    if len(body) != want:
        raise RasterError(f"the raster holds {len(body)} bytes, expected {want}")
    if sample_bytes == 1:
        table = bytes(1 if value < threshold else 0 for value in range(256))
        rows = tuple(
            pack_bits(body[y * width : (y + 1) * width].translate(table)) for y in range(height)
        )
    else:
        samples = array.array("H")
        samples.frombytes(body)
        if sys.byteorder == "little":
            samples.byteswap()
        rows = tuple(
            pack_bits(bytes(1 if value < threshold else 0 for value in samples[y * width : (y + 1) * width]))
            for y in range(height)
        )
    return Raster(width, height, rows)


def _mask_padding(row: bytes, width: int) -> bytes:
    """Clear the bits that follow the last pixel of a row."""
    spare = (-width) % 8
    if not spare:
        return bytes(row)
    return bytes(row[:-1]) + bytes([row[-1] & ((0xFF << spare) & 0xFF)])
