"""Tests for the raster reader: binary PBM (P4) and binary PGM (P5)."""
from __future__ import annotations

import random

import pytest

import pages
from librejet.lpw1 import lpw1
from librejet.raster import Raster, RasterError, load, load_pbm, load_pgm, pack_bits


def test_pbm_reads_the_pixels(tmp_path):
    checker = lambda x, y: (x + y) % 2  # noqa: E731
    path = pages.write_pbm(tmp_path / "page.pbm", 9, 2, lambda y: pages.packed_row(9, checker, y))
    raster = load_pbm(path)
    assert (raster.width, raster.height) == (9, 2)
    assert raster.row_bytes == 2
    assert raster.bits(0) == [0, 1, 0, 1, 0, 1, 0, 1, 0]
    assert raster.bits(1) == [1, 0, 1, 0, 1, 0, 1, 0, 1]
    assert raster.pixel(0, 0) == 0 and raster.pixel(1, 0) == 1


def test_the_bits_after_the_last_pixel_are_cleared(tmp_path):
    path = pages.write_pbm(tmp_path / "page.pbm", 9, 1, lambda y: b"\xff\xff")
    raster = load_pbm(path)
    assert raster.rows[0] == b"\xff\x80"  # the ninth pixel is ink, the padding is not
    assert raster.bits(0) == [1] * 9


def test_a_blank_page_is_blank_and_one_inked_pixel_is_not(tmp_path):
    assert Raster(9, 2, (b"\x00\x00", b"\x00\x00")).is_blank()
    last = lambda x, y: int(x == 8 and y == 1)  # noqa: E731
    path = pages.write_pbm(tmp_path / "page.pbm", 9, 2, lambda y: pages.packed_row(9, last, y))
    assert not load_pbm(path).is_blank()  # one inked pixel, the last of its row


def test_the_header_takes_comments_and_spaces(tmp_path):
    path = tmp_path / "page.pbm"
    path.write_bytes(b"P4\n# a comment\n  9   2\n" + b"\x80\x00" + b"\x00\x80")
    raster = load(path)
    assert (raster.width, raster.height) == (9, 2)
    assert raster.bits(0) == [1] + [0] * 8
    assert raster.bits(1) == [0] * 8 + [1]


def test_pgm_makes_ink_of_the_dark_samples(tmp_path):
    path = pages.write_pgm(tmp_path / "page.pgm", 4, 1, lambda y: [0, 60, 127, 200], maxval=255)
    raster = load_pgm(path)
    assert raster.bits(0) == [1, 1, 1, 0]  # everything below half of maxval is ink


def test_the_threshold_of_a_pgm_can_be_given(tmp_path):
    path = pages.write_pgm(tmp_path / "page.pgm", 4, 1, lambda y: [0, 60, 127, 200], maxval=255)
    assert load_pgm(path, threshold=100).bits(0) == [1, 1, 0, 0]
    assert load_pgm(path, threshold=0).bits(0) == [0, 0, 0, 0]


def test_a_pgm_with_a_wide_range_uses_two_bytes_per_sample(tmp_path):
    path = tmp_path / "page.pgm"
    path.write_bytes(b"P5\n2 1\n65535\n" + b"\x00\x00" + b"\xff\xff")
    raster = load_pgm(path)
    assert raster.bits(0) == [1, 0]


def test_pack_bits_agrees_with_the_protocol():
    rng = random.Random(20261221)
    for width in (1, 7, 8, 9, 63, 64, 100):
        bits = bytes(rng.randrange(2) for _ in range(width))
        assert pack_bits(bits) == lpw1.pack_row(bits)


def test_the_generic_loader_reads_a_pbm_and_a_pgm(tmp_path):
    """`load` takes either format; a PGM is thresholded like `load_pgm`."""
    pbm = pages.write_pbm(tmp_path / "page.pbm", 4, 1, lambda y: b"\xa0")
    pgm = pages.write_pgm(tmp_path / "page.pgm", 4, 1, lambda y: [0, 60, 127, 200], maxval=255)
    assert load(pbm).bits(0) == [1, 0, 1, 0]
    assert load(pgm).bits(0) == load_pgm(pgm).bits(0) == [1, 1, 1, 0]


def test_a_pgm_with_a_maxval_the_format_does_not_allow_is_refused(tmp_path):
    """The format allows a maxval of 1 to 65535; more than that is not a PGM."""
    path = tmp_path / "page.pgm"
    path.write_bytes(b"P5\n2 1\n65536\n" + b"\x00\x00\xff\xff")
    with pytest.raises(RasterError):
        load_pgm(path)


def test_a_pgm_with_a_maxval_of_zero_is_refused(tmp_path):
    path = tmp_path / "page.pgm"
    path.write_bytes(b"P5\n2 1\n0\n" + b"\x00\x00")
    with pytest.raises(RasterError):
        load_pgm(path)


def test_a_pgm_with_a_truncated_body_is_refused(tmp_path):
    path = tmp_path / "page.pgm"
    path.write_bytes(b"P5\n4 1\n255\n" + b"\x00\x00")
    with pytest.raises(RasterError):
        load(path)


def test_a_page_of_no_size_is_refused(tmp_path):
    for name, data in (
        ("zero.pbm", b"P4\n0 0\n"),
        ("zero.pgm", b"P5\n0 0\n255\n"),
    ):
        path = tmp_path / name
        path.write_bytes(data)
        with pytest.raises(RasterError):
            load(path)


def test_a_file_that_is_not_a_pbm_or_pgm_is_refused(tmp_path):
    path = tmp_path / "page.pbm"
    path.write_bytes(b"P1\n1 1\n0\n")
    with pytest.raises(RasterError):
        load(path)


def test_a_file_that_is_too_short_is_refused(tmp_path):
    path = tmp_path / "page.pbm"
    path.write_bytes(b"P4\n9 2\n" + b"\x80")
    with pytest.raises(RasterError):
        load(path)


def test_a_header_without_a_number_is_refused(tmp_path):
    path = tmp_path / "page.pbm"
    path.write_bytes(b"P4\nnine 2\n")
    with pytest.raises(RasterError):
        load(path)


def test_a_raster_with_a_wrong_row_length_is_refused():
    with pytest.raises(RasterError):
        Raster(8, 2, (b"\x00", b"\x00\x00"))
