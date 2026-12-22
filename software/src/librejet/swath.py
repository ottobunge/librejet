"""Cutting a page into swaths and packing them the way LPW-1 expects.

A swath is a band of raster rows of the page, as tall as one pass of the head.
Its payload holds the band of every colour plane, row by row: the planes are
interleaved, which is what the printer's capabilities call
`planes_interleaved`.  The order of the planes is the protocol's, K, C, M, Y.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .raster import Raster


@dataclass(frozen=True)
class Swath:
    """One band of a page."""

    row: int  # the first row of the page the band covers
    rows: int  # how many rows of the page it covers
    data: bytes  # the packed planes of the band


def pack_band(planes: Sequence[Sequence[bytes]], rows: int) -> bytes:
    """Interleave the planes of a band, row by row.

    `planes` holds one sequence of packed rows per colour plane; the rows of
    the band follow each other plane by plane, so the band is
    `rows * plane_count * row_bytes` bytes long.
    """
    if rows < 0:
        raise ValueError(f"a band of {rows} rows is empty")
    out = bytearray()
    for index in range(rows):
        for plane in planes:
            out += plane[index]
    return bytes(out)


def cut(planes: Sequence[Raster], swath_rows: int) -> list[Swath]:
    """Cut a page into swaths of `swath_rows` rows.

    `planes` holds the colour planes of one page, in the protocol's order.  They
    must all have the same size.
    """
    if not planes:
        raise ValueError("a page needs at least one plane")
    if swath_rows <= 0:
        raise ValueError(f"a swath of {swath_rows} rows is empty")
    first = planes[0]
    for plane in planes[1:]:
        if (plane.width, plane.height) != (first.width, first.height):
            raise ValueError("the planes of a page must have the same size")
    bands: list[Swath] = []
    for start in range(0, first.height, swath_rows):
        rows = min(swath_rows, first.height - start)
        data = pack_band([plane.rows[start : start + rows] for plane in planes], rows)
        bands.append(Swath(row=start, rows=rows, data=data))
    return bands
