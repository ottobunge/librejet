"""The ink of the neutral colours: black generation.

Ghostscript builds the black and the greys of a page from all four inks: the
black of an RGB page comes out as a rich black, a mixture of cyan, magenta,
yellow and black.  On an inkjet printer that is a defect: the black ink and
the colour inks are different heads, and a black made of four inks is a
different black from the one the black head prints.

This module turns the neutral colours of a page into the black ink alone.  It
takes two continuous-tone rasters of the same page -- the page in RGB and the
page in the CMYK of Ghostscript's own conversion -- and gives back the CMYK
raster with the neutral colours changed.  The rule is:

1. A pixel is **neutral** when its largest and its smallest RGB sample differ
   by at most `NEUTRAL_TOLERANCE` (2 of 255).
2. A neutral pixel that **carries colour ink** (any of its C, M, Y is not
   zero) is changed: C = M = Y = 0 and

       K = the larger of its K and round(255 * (1 - lin(V)) / (1 - BLACK_REFLECTANCE))

   where V is its lightest RGB sample over 255 and `lin` is the sRGB transfer
   function, the curve that turns an sRGB value into its relative light:

       lin(v) = v / 12.92                    when v <= 0.04045
       lin(v) = ((v + 0.055) / 1.055) ** 2.4  otherwise
3. Every other pixel is left exactly as it was.  A neutral pixel with no
   colour ink is already black only -- the paper, or a grey the page authored
   in CMYK such as `0 0 0 0.5 k` -- and the rule must not change it: that is
   how a grey the page authored keeps the coverage its author asked for.

The neutrality is tested in RGB and not in CMYK because in CMYK the two
overlap and cannot be told apart: Ghostscript gives a neutral pixel a CMYK
whose inks differ by 13 to 19 (a black comes out as C 184, M 173, Y 171,
K 226), while a real slight tint (5% magenta and yellow) differs by 7.

The transfer function is the one of IEC 61966-2-1, the sRGB standard.  The
same function is printed as `lin_sRGB` in the W3C "CSS Color Module Level 4",
section 19 "Sample code for Color Conversions"
(https://www.w3.org/TR/css-color-4/#color-conversion-code), with the same
constants: 0.04045, 12.92, 0.055, 1.055 and 2.4.

Nothing here comes from outside the standard library.
"""
from __future__ import annotations

import operator

#: How far apart the largest and the smallest RGB sample of a neutral pixel
#: may be, of 255.  Measured: a real slight tint (5% magenta and yellow) of
#: an RGB page differs by 3, so it is not neutral.
NEUTRAL_TOLERANCE = 2

#: The light a solid black returns next to the paper.  An **assumption**: no
#: part has been printed, so it has not been measured.  The black of a grey
#: is therefore not calibrated: the rule prints the lightness of the grey,
#: not a measured density.
BLACK_REFLECTANCE = 0.0

#: The rows of a page the rule is applied to at a time.  The rule works in
#: strips of rows so that the memory it needs does not grow with the page.
STRIP_ROWS = 256


def linear_light(value: int) -> float:
    """The sRGB transfer function: the light of a sample, of 255.

    The curve of IEC 61966-2-1, printed as `lin_sRGB` in the W3C "CSS Color
    Module Level 4", section 19 "Sample code for Color Conversions"
    (https://www.w3.org/TR/css-color-4/#color-conversion-code).
    """
    v = value / 255
    if v <= 0.04045:
        return v / 12.92
    return ((v + 0.055) / 1.055) ** 2.4


#: The black ink a neutral pixel of every lightness is given, of 255.
BLACK_OF_VALUE = bytes(
    min(255, round(255 * (1 - linear_light(value)) / (1 - BLACK_REFLECTANCE)))
    for value in range(256)
)

#: The mask of a neutral pixel: 0xFF where the largest and the smallest RGB
#: sample of the pixel are within `NEUTRAL_TOLERANCE` of each other.
_NEUTRAL = bytes(0xFF if value <= NEUTRAL_TOLERANCE else 0x00 for value in range(256))

#: The mask of a pixel that carries colour ink: 0xFF where any of C, M, Y is
#: not zero.
_COLOURED = bytes(0x00 if value == 0 else 0xFF for value in range(256))

#: The mask of the pixels that stay as they are: every bit turned over.
_KEEP = bytes(255 - value for value in range(256))


def generate_black(rgb: bytes, cmyk: bytes, width: int, height: int) -> tuple[bytes, int]:
    """Give every neutral pixel that carries colour ink black ink alone.

    The `rgb` raster holds three samples a pixel (red, green, blue) and the
    `cmyk` raster four (cyan, magenta, yellow, black), both of the same
    page, `width` by `height` pixels.  The changed CMYK raster is returned
    with the number of pixels that were changed.

    A pixel that is not neutral, or that carries no colour ink, is left
    exactly as it was; so is a neutral pixel that carries no colour ink,
    because it is black already.  A raster with no such pixel comes back
    unchanged, as the very raster that was given.
    """
    pixels = width * height
    if width < 0 or height < 0:
        raise ValueError(f"a page of {width}x{height} pixels has no size")
    if len(rgb) != 3 * pixels:
        raise ValueError(
            f"the RGB raster holds {len(rgb)} bytes, "
            f"a page of {width}x{height} pixels holds {3 * pixels}"
        )
    if len(cmyk) != 4 * pixels:
        raise ValueError(
            f"the CMYK raster holds {len(cmyk)} bytes, "
            f"a page of {width}x{height} pixels holds {4 * pixels}"
        )
    if not pixels:
        return cmyk, 0

    strips: list[bytes] = []
    changed = 0
    for first in range(0, height, STRIP_ROWS):
        rows = min(STRIP_ROWS, height - first)
        start = first * width
        stop = start + rows * width
        strip, moved = _change_strip(rgb[3 * start : 3 * stop], cmyk[4 * start : 4 * stop])
        strips.append(strip)
        changed += moved
    if not changed:
        # Nothing was changed: the raster that was given is the raster.
        return cmyk, changed
    return b"".join(strips), changed


def _change_strip(rgb: bytes, cmyk: bytes) -> tuple[bytes, int]:
    """The rule on one strip of pixels: the changed raster and how many changed.

    The masks are worked out with `bytes.translate`, which is a table of 256
    entries, and the and or or of two masks is done as whole-number
    arithmetic: an and or an or of two byte strings changes no byte but its
    own, because the two operations carry nothing from one byte to the next.
    """
    pixels = len(rgb) // 3
    red, green, blue = rgb[0::3], rgb[1::3], rgb[2::3]
    lightest = bytes(map(max, red, green, blue))
    darkest = bytes(map(min, red, green, blue))
    neutral = bytes(map(operator.sub, lightest, darkest)).translate(_NEUTRAL)

    cyan, magenta, yellow = cmyk[0::4], cmyk[1::4], cmyk[2::4]
    coloured = bytes(map(max, cyan, magenta, yellow)).translate(_COLOURED)

    change = int.from_bytes(neutral, "little") & int.from_bytes(coloured, "little")
    moved = change.bit_count() // 8  # eight bits a changed pixel
    if not moved:
        return cmyk, 0

    keep = int.from_bytes(change.to_bytes(pixels, "little").translate(_KEEP), "little")
    out = bytearray(cmyk)
    for index in range(3):
        # The colour inks of a changed pixel go to zero; the others stay.
        out[index::4] = (
            int.from_bytes(cmyk[index::4], "little") & keep
        ).to_bytes(pixels, "little")
    # The black ink of a changed pixel is the larger of the black it had and
    # the black of its lightness.  The larger of two bytes cannot be had with
    # and or or, so this one pass stays a map.
    ink = (
        int.from_bytes(lightest.translate(BLACK_OF_VALUE), "little") & change
    ).to_bytes(pixels, "little")
    out[3::4] = bytes(map(max, cmyk[3::4], ink))
    return bytes(out), moved
