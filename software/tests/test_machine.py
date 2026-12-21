"""Tests for the machine profile: the page size, the heads and the planes."""
from __future__ import annotations

import pytest

from librejet.machine import ProfileError


def test_the_page_size_comes_from_the_profile(mono, cmyk):
    """A4 at 600 dpi: 210 mm by 297 mm."""
    assert (mono.page_width_px, mono.page_height_px) == (4961, 7016)
    assert (cmyk.page_width_px, cmyk.page_height_px) == (4961, 7016)


def test_the_resolution_comes_from_the_profile(mono):
    assert mono.dpi == (600, 600)


def test_the_heads_come_from_the_profile(mono, cmyk):
    assert [head.ink for head in mono.heads] == ["K"]
    assert [head.ink for head in cmyk.heads] == ["C", "M", "Y", "K"]
    assert [head.index for head in cmyk.heads] == [0, 1, 2, 3]


def test_the_colour_sets_come_from_the_profile(mono, cmyk):
    assert mono.colour_sets == (("K",),)
    assert cmyk.colour_sets == (("K",), ("K", "C", "M", "Y"))


def test_a_swath_is_as_tall_as_the_head(mono):
    assert mono.swath_rows == mono.nozzles.swath_rows == 300


def test_the_plane_set_of_a_colour(mono, cmyk):
    assert mono.plane_set(["K"]) == 0
    assert cmyk.plane_set(["K", "C", "M", "Y"]) == 1
    assert cmyk.plane_order(1) == ("K", "C", "M", "Y")


def test_the_mono_machine_cannot_print_colour(mono):
    with pytest.raises(ProfileError):
        mono.plane_set(["K", "C", "M", "Y"])


def test_the_trays_come_from_the_profile(mono):
    assert mono.trays == (1, 2)
