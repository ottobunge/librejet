"""Tests for the nozzle map of the HP45 head."""
from __future__ import annotations

import pytest

from librejet.nozzles import NozzleMapError, load_nozzle_map


def test_the_head_has_three_hundred_nozzles(nozzle_map):
    assert nozzle_map.count == 300
    assert nozzle_map.raster_rows == 300


def test_every_raster_row_has_its_own_nozzle(nozzle_map):
    rows = [nozzle.nozzle for nozzle in nozzle_map.nozzles]
    assert sorted(rows) == list(range(1, 301))
    for raster_row in range(300):
        assert nozzle_map.nozzle_at(raster_row).raster_row == raster_row


def test_the_addresses_and_the_primitives_are_in_range(nozzle_map):
    assert (nozzle_map.addresses, nozzle_map.primitives) == (22, 14)
    for nozzle in nozzle_map.nozzles:
        assert 1 <= nozzle.address <= 22
        assert 1 <= nozzle.primitive <= 14


def test_the_nozzles_are_spaced_at_the_resolution_of_the_head(nozzle_map):
    """The nozzles sit 1/600 inch apart along the head, within the vendor's jitter."""
    positions = sorted(nozzle.y_um for nozzle in nozzle_map.nozzles)
    pitches = [b - a for a, b in zip(positions, positions[1:])]
    mean = sum(pitches) / len(pitches)
    assert mean == pytest.approx(25.4 * 1000 / 600, abs=0.5)  # 42.33 um


def test_the_two_rows_of_the_head_are_four_millimetres_apart(nozzle_map):
    """One row sits about 2.05 mm either side of the middle of the head."""
    offsets = [abs(nozzle.x_um) for nozzle in nozzle_map.nozzles]
    assert min(offsets) == pytest.approx(2035.0, abs=1.0)
    assert max(offsets) == pytest.approx(2071.25, abs=1.0)


def test_a_swath_is_as_tall_as_the_nozzle_array(nozzle_map):
    assert nozzle_map.swath_rows == nozzle_map.count == 300


def test_a_row_outside_the_head_is_refused(nozzle_map):
    with pytest.raises(IndexError):
        nozzle_map.nozzle_at(300)


def test_a_file_that_is_not_a_nozzle_map_is_refused(tmp_path):
    path = tmp_path / "nozzles.json"
    path.write_text('{"nozzles": []}', encoding="utf-8")
    with pytest.raises(NozzleMapError):
        load_nozzle_map(path)


def test_a_nozzle_map_with_a_gap_in_its_raster_rows_is_refused(tmp_path):
    path = tmp_path / "nozzles.json"
    path.write_text(
        '{"summary": {"count": 2}, "nozzles": ['
        '{"nozzle": 1, "address": 1, "primitive": 1, "row": "x_pos", "x_um": 1.0, "y_um": 2.0, "raster_row": 0},'
        '{"nozzle": 2, "address": 2, "primitive": 2, "row": "x_neg", "x_um": -1.0, "y_um": 1.0, "raster_row": 2}]}',
        encoding="utf-8",
    )
    with pytest.raises(NozzleMapError):
        load_nozzle_map(path)
