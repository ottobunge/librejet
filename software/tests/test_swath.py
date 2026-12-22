"""Tests for cutting a page into swaths and packing them."""
from __future__ import annotations

import random

import pytest

import pages
from librejet.lpw1 import lpw1
from librejet.raster import Raster, load_pbm
from librejet.swath import cut, pack_band


def plane_raster(path, width: int, height: int, seed: int) -> Raster:
    """A plane of the given size, written as a PBM and read back."""
    rng = random.Random(seed)
    pages.write_pbm(
        path,
        width,
        height,
        lambda y: lpw1.pack_row(bytes(rng.randrange(2) for _ in range(width))),
    )
    return load_pbm(path)


def test_a_page_is_cut_into_swaths_that_cover_it(tmp_path):
    raster = plane_raster(tmp_path / "p.pbm", 64, 250, 1)
    bands = cut([raster], 100)
    assert [band.row for band in bands] == [0, 100, 200]
    assert [band.rows for band in bands] == [100, 100, 50]
    assert bands[0].row + bands[0].rows == bands[1].row
    assert bands[-1].row + bands[-1].rows == raster.height


def test_the_planes_of_a_swath_are_interleaved_row_by_row():
    """Row 0 of every plane, then row 1 of every plane, and so on."""
    one = [b"\x01", b"\x02"]
    two = [b"\x11", b"\x12"]
    three = [b"\x21", b"\x22"]
    assert pack_band([one, two, three], 2) == b"\x01\x11\x21\x02\x12\x22"


def test_the_data_of_a_swath_is_the_size_the_protocol_expects(tmp_path):
    raster = plane_raster(tmp_path / "p.pbm", 64, 250, 2)
    bands = cut([raster, raster], 100)
    for band in bands:
        assert len(band.data) == band.rows * 2 * lpw1.row_bytes(64)


def test_a_swath_round_trips_through_the_protocol_decoder(tmp_path):
    """The swath the host packs is the swath the protocol reads back, bit for bit."""
    width = 96
    planes = [plane_raster(tmp_path / f"p{index}.pbm", width, 120, 10 + index) for index in range(2)]
    bands = cut(planes, 60)
    assert len(bands) == 2
    for band in bands:
        body = lpw1.encode_body(
            lpw1.T_SWATH,
            job_id=1,
            page_no=1,
            row=band.row,
            rows=band.rows,
            width_px=width,
            plane_count=len(planes),
            data=band.data,
        )
        back = lpw1.decode_body(lpw1.T_SWATH, body)
        assert back["data"] == band.data
        assert back["row"] == band.row and back["rows"] == band.rows
        assert back["row_bytes"] == lpw1.row_bytes(width)
        # and the pixels of the planes come back unchanged
        for plane_index, plane in enumerate(planes):
            for row in range(band.rows):
                offset = (row * len(planes) + plane_index) * lpw1.row_bytes(width)
                chunk = band.data[offset : offset + lpw1.row_bytes(width)]
                assert chunk == plane.rows[band.row + row]


def test_the_planes_of_a_page_must_have_the_same_size(tmp_path):
    small = plane_raster(tmp_path / "small.pbm", 64, 10, 3)
    large = plane_raster(tmp_path / "large.pbm", 64, 20, 4)
    with pytest.raises(ValueError):
        cut([small, large], 5)


def test_a_swath_of_no_rows_is_refused(tmp_path):
    raster = plane_raster(tmp_path / "p.pbm", 64, 10, 5)
    with pytest.raises(ValueError):
        cut([raster], 0)
