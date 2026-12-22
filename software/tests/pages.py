"""Small helpers that write page rasters for the tests."""
from __future__ import annotations

from pathlib import Path


def packed_row(width: int, pixel, y: int) -> bytes:
    """One packed row of a page: `pixel(x, y)` says whether the pixel is ink."""
    row = bytearray((width + 7) // 8)
    for x in range(width):
        if pixel(x, y):
            row[x >> 3] |= 0x80 >> (x & 7)
    return bytes(row)


def write_pbm(path: Path, width: int, height: int, rows) -> Path:
    """Write a binary PBM (P4).

    `rows` is a sequence of packed rows or a callable `(y) -> packed row`.
    """
    row_bytes = (width + 7) // 8
    body = bytearray()
    for y in range(height):
        row = rows(y) if callable(rows) else rows[y]
        if len(row) != row_bytes:
            raise ValueError(f"row {y} holds {len(row)} bytes, expected {row_bytes}")
        body += row
    path.write_bytes(b"P4\n%d %d\n" % (width, height) + bytes(body))
    return path


def write_pgm(path: Path, width: int, height: int, samples, maxval: int = 255) -> Path:
    """Write a binary PGM (P5).

    `samples` is a callable `(y) -> the samples of that row`.
    """
    body = bytearray()
    for y in range(height):
        body += bytes(samples(y))
    path.write_bytes(b"P5\n%d %d\n%d\n" % (width, height, maxval) + bytes(body))
    return path


def blank_page(path: Path, width: int, height: int, ink_rows=()) -> Path:
    """A page of the given size, with the rows in `ink_rows` full of ink."""
    filled = set(ink_rows)
    row_bytes = (width + 7) // 8

    def rows(y: int) -> bytes:
        return b"\xff" * row_bytes if y in filled else b"\x00" * row_bytes

    return write_pbm(path, width, height, rows)
