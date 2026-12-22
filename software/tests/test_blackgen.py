"""Tests for the black generation: the rule on rasters built by hand.

The rasters are built here, so every answer is exact: the rule is a
formula, and the formula is what is checked.  The rasters of a real page
are checked in `test_render.py`, through Ghostscript.
"""
from __future__ import annotations

import pytest

from librejet.blackgen import (
    BLACK_REFLECTANCE,
    BLACK_OF_VALUE,
    NEUTRAL_TOLERANCE,
    generate_black,
    linear_light,
)


def rgb(*pixels: tuple[int, int, int]) -> bytes:
    """The RGB raster of the given pixels, three samples a pixel."""
    return bytes(value for pixel in pixels for value in pixel)


def cmyk(*pixels: tuple[int, int, int, int]) -> bytes:
    """The CMYK raster of the given pixels, four samples a pixel."""
    return bytes(value for pixel in pixels for value in pixel)


def at(raster: bytes, index: int, samples: int) -> tuple[int, ...]:
    """The samples of one pixel of a raster."""
    return tuple(raster[index * samples : (index + 1) * samples])


# ---- the rule ----------------------------------------------------------------


def test_a_neutral_pixel_with_colour_ink_becomes_black_only():
    """A neutral pixel that carries colour ink is given to the black ink.

    The grey of 128 has a black of 200 by the formula, and the black it
    already had (20) is not the larger one.
    """
    changed, moved = generate_black(rgb((128, 128, 128)), cmyk((130, 111, 112, 20)), 1, 1)
    assert moved == 1
    assert at(changed, 0, 4) == (0, 0, 0, 200)


def test_a_neutral_pixel_with_no_colour_ink_is_untouched():
    """A neutral pixel with no colour ink is black already: it stays as it is."""
    given = cmyk((0, 0, 0, 64))
    changed, moved = generate_black(rgb((128, 128, 128)), given, 1, 1)
    assert moved == 0
    assert changed == given


def test_a_coloured_pixel_is_untouched():
    """A pixel that is not neutral keeps its colours."""
    given = cmyk((217, 153, 45, 6))
    changed, moved = generate_black(rgb((51, 102, 153)), given, 1, 1)
    assert moved == 0
    assert changed == given


def test_a_pixel_at_the_tolerance_is_neutral_and_one_three_apart_is_not():
    """The tolerance of 2 is the rule: two apart is neutral, three apart is not.

    The pixel of 128, 126, 128 is two apart, so it is neutral and it is
    changed; the pixel of 128, 125, 128 is three apart, so it keeps its
    magenta.
    """
    changed, moved = generate_black(rgb((128, 126, 128)), cmyk((0, 100, 0, 0)), 1, 1)
    assert moved == 1
    assert at(changed, 0, 4) == (0, 0, 0, 200)
    given = cmyk((0, 100, 0, 0))
    changed, moved = generate_black(rgb((128, 125, 128)), given, 1, 1)
    assert moved == 0
    assert changed == given


def test_the_black_never_falls_below_the_black_it_had():
    """The black of a changed pixel is the larger of the two blacks."""
    # the grey of 200 has a black of 108 by the formula, and the pixel had 150
    changed, moved = generate_black(rgb((200, 200, 200)), cmyk((130, 111, 112, 150)), 1, 1)
    assert moved == 1
    assert at(changed, 0, 4) == (0, 0, 0, 150)
    # the same grey without a black of its own
    changed, moved = generate_black(rgb((200, 200, 200)), cmyk((130, 111, 112, 0)), 1, 1)
    assert moved == 1
    assert at(changed, 0, 4) == (0, 0, 0, 108)


def test_an_empty_page_changes_nothing_and_returns_the_raster_it_was_given():
    """A page with no pixel gives back the very raster it was given."""
    given = b""
    changed, moved = generate_black(given, given, 0, 0)
    assert moved == 0
    assert changed is given


def test_a_raster_of_the_wrong_size_is_refused():
    """A raster that does not hold the page is an error."""
    with pytest.raises(ValueError):
        generate_black(b"\x00\x00", b"", 1, 1)
    with pytest.raises(ValueError):
        generate_black(b"", b"\x00", 1, 1)


# ---- the formula -------------------------------------------------------------


def test_the_black_of_a_grey_is_the_formula():
    """The black of a neutral pixel is the formula of the rule.

    The formula is K = the larger of the black the pixel had and
    round(255 * (1 - lin(V)) / (1 - BLACK_REFLECTANCE)), where V is the
    lightest RGB sample of the pixel over 255 and lin is the sRGB transfer
    function.
    """
    for value in (0, 1, 10, 64, 128, 200, 254, 255):
        expected = min(255, round(255 * (1 - linear_light(value)) / (1 - BLACK_REFLECTANCE)))
        assert BLACK_OF_VALUE[value] == expected


def test_the_transfer_function_is_the_one_of_the_srgb_standard():
    """The transfer function is the sRGB one: IEC 61966-2-1.

    The same function is printed as `lin_sRGB` in the W3C "CSS Color Module
    Level 4", section 19 "Sample code for Color Conversions"
    (https://www.w3.org/TR/css-color-4/#color-conversion-code).
    """
    assert linear_light(0) == 0.0
    assert linear_light(255) == 1.0
    # the break of the standard: 0.04045 of 255 is 10.31475
    assert linear_light(10) == pytest.approx(10 / 255 / 12.92, abs=1e-12)
    assert linear_light(11) == pytest.approx(((11 / 255 + 0.055) / 1.055) ** 2.4)
    assert BLACK_REFLECTANCE == 0.0  # an assumption: the light of a solid black is not measured
    assert NEUTRAL_TOLERANCE == 2


# ---- a page of several pixels ------------------------------------------------


def test_only_the_neutral_pixels_that_carry_colour_ink_are_changed():
    """The rule works on a whole page, pixel by pixel."""
    given_rgb = rgb(
        (128, 128, 128),  # neutral, with colour ink: changed
        (128, 128, 128),  # neutral, without colour ink: untouched
        (51, 102, 153),  # coloured: untouched
        (255, 255, 255),  # paper: untouched
    )
    given_cmyk = cmyk(
        (130, 111, 112, 20),
        (0, 0, 0, 64),
        (217, 153, 45, 6),
        (0, 0, 0, 0),
    )
    changed, moved = generate_black(given_rgb, given_cmyk, 4, 1)
    assert moved == 1
    assert at(changed, 0, 4) == (0, 0, 0, 200)
    assert at(changed, 1, 4) == (0, 0, 0, 64)
    assert at(changed, 2, 4) == (217, 153, 45, 6)
    assert at(changed, 3, 4) == (0, 0, 0, 0)


def test_a_page_of_several_rows_is_changed_the_same_way():
    """The rule works in strips of rows: the answer does not depend on the strip."""
    rows = [
        (rgb((128, 128, 128), (51, 102, 153)), cmyk((130, 111, 112, 20), (217, 153, 45, 6))),
        (rgb((128, 128, 128), (200, 200, 200)), cmyk((130, 111, 112, 20), (62, 52, 53, 0))),
    ]
    given_rgb = b"".join(pixels[0] for pixels in rows)
    given_cmyk = b"".join(pixels[1] for pixels in rows)
    changed, moved = generate_black(given_rgb, given_cmyk, 2, 2)
    assert moved == 3
    assert at(changed, 0, 4) == (0, 0, 0, 200)
    assert at(changed, 1, 4) == (217, 153, 45, 6)
    assert at(changed, 2, 4) == (0, 0, 0, 200)
    assert at(changed, 3, 4) == (0, 0, 0, 108)
