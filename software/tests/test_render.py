"""Tests for the rendering of pages: Ghostscript, the TIFF reader, the shift.

The tests that need Ghostscript are skipped when it is not installed; the
reason is printed with the skip.
"""
from __future__ import annotations

import shutil
import struct
import subprocess
from pathlib import Path

import pytest

import pdfpages
from librejet.machine import load_machine
from librejet.raster import Raster
from librejet.render import (
    RenderError,
    check_page_size,
    read_tiff,
    render_pages,
    separate_page,
    separate_pages,
    shift,
    write_pbm,
)

GS = shutil.which("gs")
needs_gs = pytest.mark.skipif(GS is None, reason="ghostscript not available")

# A rectangle of 100 by 100 points, one inch from the top left corner.
RECT = (72.0, 72.0, 100.0, 100.0)

# The pixels of that rectangle at 600 dpi: 72 points is 600 pixels and the
# rectangle is 833.33 pixels wide, so it covers the columns 600 to 1433.
RECT_X = (600, 1433)
# The rows are counted from the top: the rectangle reaches from 841.89 - 172
# to 841.89 - 72 points, which is the row 5583 to 6415.
RECT_Y = (5583, 6415)


def a4(content: str, path: Path) -> Path:
    """A PDF with one A4 page."""
    return pdfpages.write_pdf(path, [(pdfpages.A4_PT, content)])


def rectangle_pages() -> str:
    """The content of a page with one black rectangle."""
    return pdfpages.rectangle(*RECT)


def ink_box(page: Raster) -> tuple[int, int, int, int]:
    """The box of the ink of a page: the first and last row and column."""
    first_x, last_x = page.width, -1
    first_y, last_y = page.height, -1
    for y, row in enumerate(page.rows):
        for x in range(page.width):
            if (row[x >> 3] >> (7 - (x & 7))) & 1:
                first_x = min(first_x, x)
                last_x = max(last_x, x)
                first_y = min(first_y, y)
                last_y = max(last_y, y)
    return (first_x, last_x, first_y, last_y)


def coverage(page: Raster, box: tuple[int, int, int, int]) -> float:
    """The share of the ink in a box: 1 for a full box, 0 for an empty one."""
    first_x, last_x, first_y, last_y = box
    ink = 0
    for y in range(first_y, last_y + 1):
        row = page.rows[y]
        for x in range(first_x, last_x + 1):
            ink += (row[x >> 3] >> (7 - (x & 7))) & 1
    return ink / ((last_x - first_x + 1) * (last_y - first_y + 1))


# ---- the pages --------------------------------------------------------------


@needs_gs
def test_the_a4_page_is_4961_by_7016_at_600_dpi(tmp_path):
    """The page is rendered at its own size: A4 at 600 dpi."""
    pages = render_pages(a4(rectangle_pages(), tmp_path / "a4.pdf"), 600)
    assert len(pages) == 1
    assert (pages[0].width, pages[0].height) == (4961, 7016)


@needs_gs
def test_the_black_rectangle_lands_on_the_pixels_its_points_say(tmp_path):
    """The rectangle is where its points say it is.

    A point is 1/72 inch and the page is rendered at 600 dpi, so a point is
    8.3333 pixels.  The edge of a rectangle therefore falls between two
    pixels and the host allows one pixel of difference: the pixel that the
    rectangle covers for the larger part is ink, and the one it covers for
    the smaller part is paper.
    """
    pages = render_pages(a4(rectangle_pages(), tmp_path / "a4.pdf"), 600)
    first_x, last_x, first_y, last_y = ink_box(pages[0])
    assert abs(first_x - RECT_X[0]) <= 1
    assert abs(last_x - RECT_X[1]) <= 1
    assert abs(first_y - RECT_Y[0]) <= 1
    assert abs(last_y - RECT_Y[1]) <= 1


@needs_gs
def test_the_page_is_white_outside_the_rectangle(tmp_path):
    """Only the rectangle carries ink."""
    pages = render_pages(a4(rectangle_pages(), tmp_path / "a4.pdf"), 600)
    page = pages[0]
    for y in range(0, 100):
        assert not any(page.rows[y]), f"row {y} carries ink"
    for y in range(page.height - 100, page.height):
        assert not any(page.rows[y]), f"row {y} carries ink"
    assert not any(page.rows[page.height // 2][: 600 // 8])


@needs_gs
def test_two_pages_give_two_files(tmp_path):
    """A file with two pages gives two pages and two files."""
    path = pdfpages.write_pdf(
        tmp_path / "two.pdf",
        [
            (pdfpages.A4_PT, rectangle_pages()),
            (pdfpages.A4_PT, pdfpages.rectangle(72, 600, 100, 100)),
        ],
    )
    pages = render_pages(path, 600, tmp_path / "out")
    assert len(pages) == 2
    assert sorted(file.name for file in (tmp_path / "out").iterdir()) == [
        "page-001.pbm",
        "page-002.pbm",
    ]


@needs_gs
def test_a_letter_file_is_refused_for_an_a4_profile(tmp_path):
    """A page of another size is refused, and the message names both sizes."""
    path = pdfpages.write_pdf(
        tmp_path / "letter.pdf", [(pdfpages.LETTER_PT, rectangle_pages())]
    )
    pages = render_pages(path, 600)
    machine = load_machine("librejet-a4-mono")
    with pytest.raises(RenderError) as error:
        check_page_size(machine, pages[0], 600)
    message = str(error.value)
    assert "5100x6600" in message  # the page that was rendered
    assert "4961x7016" in message  # the page the machine prints


@needs_gs
def test_a_broken_file_is_an_error_with_the_message_of_ghostscript(tmp_path):
    """A file Ghostscript cannot read is an error that keeps what it said."""
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"this is not a PDF at all\n")
    with pytest.raises(RenderError) as error:
        render_pages(path, 600)
    assert "Ghostscript" in str(error.value) or "gs" in str(error.value)


@needs_gs
def test_ghostscript_has_a_time_out(tmp_path):
    """Ghostscript that takes too long is an error."""
    path = a4(rectangle_pages(), tmp_path / "a4.pdf")
    with pytest.raises(RenderError) as error:
        render_pages(path, 600, timeout=0.001)
    assert "finish" in str(error.value)


# ---- the colour separation --------------------------------------------------


def a_colour_page(colour, path: Path) -> Path:
    """A PDF with one A4 page and one rectangle of that colour."""
    return a4(pdfpages.rectangle(*RECT, colour), path)


@needs_gs
def test_the_cyan_rectangle_puts_its_ink_in_the_cyan_plane(tmp_path):
    """The cyan rectangle is separated into the cyan ink.

    Ghostscript converts the colours of the page into its own CMYK before
    it screens them, so a cyan rectangle is not pure cyan ink: on 10.08.0
    the cyan plane carries 43% of the rectangle and the yellow plane 8%
    (measured).  The bands are wide because these numbers are Ghostscript's
    colour management, which is not the same in every version.
    """
    path = a_colour_page(pdfpages.CYAN, tmp_path / "cyan.pdf")
    planes = separate_page(path, 600, 1)
    assert set(planes) == {"C", "M", "Y", "K"}
    assert coverage(planes["C"], (RECT_X[0], RECT_X[1], RECT_Y[0], RECT_Y[1])) > 0.30
    assert coverage(planes["C"], (RECT_X[0], RECT_X[1], RECT_Y[0], RECT_Y[1])) > 3 * coverage(
        planes["Y"], (RECT_X[0], RECT_X[1], RECT_Y[0], RECT_Y[1])
    )
    assert coverage(planes["M"], (RECT_X[0], RECT_X[1], RECT_Y[0], RECT_Y[1])) < 0.05
    assert coverage(planes["K"], (RECT_X[0], RECT_X[1], RECT_Y[0], RECT_Y[1])) < 0.05


@needs_gs
def test_the_magenta_rectangle_puts_its_ink_in_the_magenta_plane(tmp_path):
    """The magenta rectangle is separated into the magenta ink.

    Measured on 10.08.0: the magenta plane carries 76% of the rectangle and
    the cyan plane 22%.
    """
    path = a_colour_page(pdfpages.MAGENTA, tmp_path / "magenta.pdf")
    planes = separate_page(path, 600, 1)
    box = (RECT_X[0], RECT_X[1], RECT_Y[0], RECT_Y[1])
    assert coverage(planes["M"], box) > 0.50
    assert coverage(planes["M"], box) > 2 * coverage(planes["C"], box)
    assert coverage(planes["K"], box) < 0.05


@needs_gs
def test_the_black_rectangle_puts_most_of_its_ink_in_the_black_plane(tmp_path):
    """The black rectangle carries most of its ink in the black plane.

    Measured on 10.08.0: the black plane carries 84% of the rectangle, and
    the colour planes 58% to 65% each.  Ghostscript makes a rich black: it
    is made for offset printing, where black is a mixture of the four inks.
    The host does not change that; see the note in `software/README.md`.

    This is the separation without the black generation: with it, the black
    of an RGB page is given to the black ink alone.
    """
    path = a_colour_page(pdfpages.BLACK, tmp_path / "black.pdf")
    planes = separate_page(path, 600, 1, black_generation=False)
    box = (RECT_X[0], RECT_X[1], RECT_Y[0], RECT_Y[1])
    black = coverage(planes["K"], box)
    assert black > 0.60
    for ink in ("C", "M", "Y"):
        assert black > coverage(planes[ink], box)


@needs_gs
def test_a_grey_rectangle_is_spread_over_the_planes_of_ghostscript(tmp_path):
    """What a grey rectangle becomes, measured on 10.08.0.

    The lane brief expected about half of a grey in the black plane.  That
    is what Ghostscript does with a page that is already in CMYK, but not
    with the RGB page of a PDF: its colour management puts a 50% grey over
    the colour planes (43% cyan, 35% magenta, 36% yellow) and only 6% of it
    in the black plane.  The host does not change what Ghostscript decides
    about the colours, so this is what the test holds.

    This is the separation without the black generation: with it, the grey
    of an RGB page is given to the black ink alone.
    """
    path = a_colour_page(pdfpages.GREY, tmp_path / "grey.pdf")
    planes = separate_page(path, 600, 1, black_generation=False)
    box = (RECT_X[0], RECT_X[1], RECT_Y[0], RECT_Y[1])
    assert coverage(planes["K"], box) < 0.20
    for ink in ("C", "M", "Y"):
        assert 0.25 < coverage(planes[ink], box) < 0.60


@needs_gs
def test_the_separations_are_written_as_four_planes(tmp_path):
    """The four planes are written as binary PBM files."""
    path = a_colour_page(pdfpages.CYAN, tmp_path / "cyan.pdf")
    planes = separate_page(path, 600, 1, tmp_path / "out")
    assert sorted(file.name for file in (tmp_path / "out").iterdir()) == [
        "page-001-C.pbm",
        "page-001-K.pbm",
        "page-001-M.pbm",
        "page-001-Y.pbm",
    ]
    for ink, plane in planes.items():
        assert (plane.width, plane.height) == (4961, 7016)


@needs_gs
def test_every_page_of_a_file_is_separated(tmp_path):
    """A file with two pages gives two sets of four planes."""
    path = pdfpages.write_pdf(
        tmp_path / "two.pdf",
        [
            (pdfpages.A4_PT, pdfpages.rectangle(*RECT, pdfpages.CYAN)),
            (pdfpages.A4_PT, pdfpages.rectangle(*RECT, pdfpages.MAGENTA)),
        ],
    )
    pages = separate_pages(path, 600)
    assert len(pages) == 2
    for planes in pages:
        assert set(planes) == {"C", "M", "Y", "K"}


# ---- the black generation ----------------------------------------------------

# The pages of these tests are separated at 100 dpi: the rule is the same at
# every resolution, and a page at 100 dpi is quick to separate.
DPI = 100


def points_box(x: float, y: float, width: float, height: float, dpi: int) -> tuple[int, int, int, int]:
    """The box of a rectangle in points, in pixels, the rows counted from the top."""
    scale = dpi / 72
    height_pt = pdfpages.A4_PT[1]
    return (
        int(x * scale),
        int((x + width) * scale) - 1,
        int(height_pt * scale - (y + height) * scale),
        int(height_pt * scale - y * scale) - 1,
    )


def text_page() -> str:
    """A page with a black text and a grey text.

    The colour is written before each text: a text object keeps the colour
    of the one before it.
    """
    return (
        "0 0 0 rg\n"
        + pdfpages.text(72, 400, 24, "Black text")
        + "0.5 0.5 0.5 rg\n"
        + pdfpages.text(72, 350, 24, "Grey text")
    )


@needs_gs
def test_the_neutral_colours_of_an_rgb_page_go_to_the_black_ink(tmp_path):
    """A black text and a grey text of an RGB page put ink in the black plane only.

    Measured on 10.08.0 at 100 dpi: the black text covers 16% of its box in
    the black plane and the grey text 10%, and the colour planes carry
    nothing at all.  Without the rule the black text puts 11% of its box in
    each of the colour planes.
    """
    path = a4(text_page(), tmp_path / "text.pdf")
    planes = separate_page(path, DPI, 1)
    black = points_box(72, 400, 120, 30, DPI)
    grey = points_box(72, 350, 120, 30, DPI)
    for ink in ("C", "M", "Y"):
        assert coverage(planes[ink], black) == 0
        assert coverage(planes[ink], grey) == 0
    assert coverage(planes["K"], black) > 0.10
    assert coverage(planes["K"], grey) > 0.05
    # the black text is the darker one: its coverage is the larger
    assert coverage(planes["K"], black) > coverage(planes["K"], grey)


@needs_gs
def test_the_black_generation_is_on_by_default(tmp_path):
    """The black of an RGB page is given to the black ink alone.

    Measured on 10.08.0 at 100 dpi: the black rectangle covers its box
    fully in the black plane, and without the rule it covers 72% of it in
    each of the colour planes as well.
    """
    path = a4(pdfpages.rectangle(72, 600, 100, 100, pdfpages.BLACK), tmp_path / "black.pdf")
    region = points_box(72, 600, 100, 100, DPI)
    on = separate_page(path, DPI, 1)
    off = separate_page(path, DPI, 1, black_generation=False)
    assert coverage(on["K"], region) > 0.95
    for ink in ("C", "M", "Y"):
        assert coverage(on[ink], region) == 0
        assert coverage(off[ink], region) > 0.50


@needs_gs
def test_a_cyan_rectangle_keeps_its_ink_in_the_cyan_plane(tmp_path):
    """A coloured pixel is not neutral: it keeps its colours.

    The planes of the page are the ones of the run without the rule, byte
    for byte.
    """
    path = a4(pdfpages.rectangle(72, 600, 100, 100, pdfpages.CYAN), tmp_path / "cyan.pdf")
    region = points_box(72, 600, 100, 100, DPI)
    planes = separate_page(path, DPI, 1)
    assert coverage(planes["C"], region) > 0.40
    assert coverage(planes["M"], region) < 0.05
    assert coverage(planes["K"], region) < 0.05
    off = separate_page(path, DPI, 1, black_generation=False)
    for ink in planes:
        assert planes[ink].rows == off[ink].rows


@needs_gs
def test_a_grey_authored_in_cmyk_keeps_the_coverage_its_author_asked_for(tmp_path):
    """A grey the page authored in CMYK is left exactly as it was.

    The rule leaves a neutral pixel with no colour ink alone, so nothing
    changes and the four planes are the ones of the direct separation.
    """
    path = a4("0 0 0 0.5 k 72 600 100 100 re f\n", tmp_path / "grey.pdf")
    planes = separate_page(path, DPI, 1)
    off = separate_page(path, DPI, 1, black_generation=False)
    for ink in planes:
        assert planes[ink].rows == off[ink].rows
    region = points_box(72, 600, 100, 100, DPI)
    assert coverage(planes["K"], region) == pytest.approx(0.50, abs=0.02)


@needs_gs
def test_a_page_with_nothing_to_change_gives_the_same_files(tmp_path):
    """A page with no neutral pixel that carries colour ink gives the same files."""
    path = a4(pdfpages.rectangle(72, 600, 100, 100, pdfpages.CYAN), tmp_path / "cyan.pdf")
    separate_page(path, DPI, 1, tmp_path / "with")
    separate_page(path, DPI, 1, tmp_path / "without", black_generation=False)
    names = sorted(file.name for file in (tmp_path / "with").iterdir())
    assert names == ["page-001-C.pbm", "page-001-K.pbm", "page-001-M.pbm", "page-001-Y.pbm"]
    for name in names:
        assert (tmp_path / "with" / name).read_bytes() == (tmp_path / "without" / name).read_bytes()


@needs_gs
def test_without_the_rule_the_output_is_the_direct_separation(tmp_path):
    """With the option off the output is what `main` gives today.

    The four planes are the ones Ghostscript makes of the page itself, which
    is what the host did before the black generation.
    """
    path = a4(pdfpages.rectangle(72, 600, 100, 100, pdfpages.BLACK), tmp_path / "black.pdf")
    planes = separate_page(path, DPI, 1, black_generation=False)
    work = tmp_path / "direct"
    work.mkdir()
    subprocess.run(
        [
            GS, "-q", "-dNOPAUSE", "-dBATCH", "-sDEVICE=tiffsep1", f"-r{DPI}",
            "-sCompression=none", f"-sOutputFile={work / 'base-%d.tif'}", str(path),
        ],
        check=True,
        capture_output=True,
    )
    for ink, name in (("C", "Cyan"), ("M", "Magenta"), ("Y", "Yellow"), ("K", "Black")):
        assert planes[ink].rows == read_tiff(work / f"base-1({name}).tif").rows


# ---- the TIFF reader --------------------------------------------------------


def write_tiff(
    path: Path,
    width: int,
    height: int,
    rows: list[bytes],
    *,
    compression: int = 1,
    bits: int = 1,
    samples: int = 1,
    photometric: int = 1,
    rows_per_strip: int | None = None,
    big_endian: bool = False,
    offsets: list[int] | None = None,
) -> Path:
    """Write a small TIFF for the reader tests.

    Only the tags the reader needs are written, so a test can change one of
    them and see the reader refuse the file.  The offsets of the strips may be
    given, so a test can point a strip past the end of the file.
    """
    endian = ">" if big_endian else "<"
    rows_per_strip = rows_per_strip or height
    counts: list[int] = []
    if offsets is None:
        offsets = []
        position = 0
        for start in range(0, len(rows), rows_per_strip):
            chunk = rows[start : start + rows_per_strip]
            offsets.append(8 + position)
            counts.append(sum(len(row) for row in chunk))
            position += counts[-1]
    else:
        counts = [sum(len(row) for row in rows)]

    tags = [
        (256, 3, 1, [width]),
        (257, 3, 1, [height]),
        (258, 3, 1, [bits]),
        (259, 3, 1, [compression]),
        (262, 3, 1, [photometric]),
        (266, 3, 1, [1]),
        (273, 4, len(offsets), offsets),
        (277, 3, 1, [samples]),
        (278, 3, 1, [rows_per_strip]),
        (279, 4, len(counts), counts),
        (284, 3, 1, [1]),
    ]
    if photometric == 1:
        # BlackIsZero: a 0 bit is the ink, so the bits are turned over.
        rows = [bytes(255 - byte for byte in row) for row in rows]
    out = bytearray((b"MM" if big_endian else b"II") + struct.pack(endian + "HI", 42, 0))
    out += b"".join(rows)
    ifd_at = len(out)
    out[4:8] = struct.pack(endian + "I", ifd_at)
    values_at = ifd_at + 2 + len(tags) * 12 + 4
    entries = b""
    values = b""
    for tag, kind, length, numbers in tags:
        raw = struct.pack(endian + ("H" * length if kind == 3 else "I" * length), *numbers)
        if len(raw) <= 4:
            field = raw + b"\x00" * (4 - len(raw))
        else:
            field = struct.pack(endian + "I", values_at + len(values))
            values += raw
            if len(values) % 2:
                values += b"\x00"
        entries += struct.pack(endian + "HHI", tag, kind, length) + field
    out += struct.pack(endian + "H", len(tags)) + entries + struct.pack(endian + "I", 0)
    out += values
    path.write_bytes(bytes(out))
    return path


def a_tiff(tmp_path: Path, **kwargs) -> Path:
    """A TIFF of a small dot: one ink pixel at (2, 1) of an 8 by 4 image."""
    rows = [bytes(1) for _ in range(4)]
    rows[1] = bytes([0b00100000])
    return write_tiff(tmp_path / "dot.tif", 8, 4, rows, **kwargs)


def test_the_reader_reads_a_bilevel_tiff(tmp_path):
    """A one bit TIFF is read into a raster where a 1 bit is ink."""
    page = read_tiff(a_tiff(tmp_path))
    assert (page.width, page.height) == (8, 4)
    assert page.pixel(2, 1) == 1
    assert page.pixel(1, 1) == 0
    assert page.pixel(2, 0) == 0


def test_the_reader_reads_a_big_endian_tiff(tmp_path):
    """The bytes of the TIFF may be in either order."""
    page = read_tiff(a_tiff(tmp_path, big_endian=True))
    assert page.pixel(2, 1) == 1
    assert page.pixel(1, 1) == 0


def test_the_reader_reads_several_strips(tmp_path):
    """The rows may be in more than one strip."""
    rows = [bytes(1) for _ in range(4)]
    rows[3] = bytes([0b10000000])
    path = write_tiff(tmp_path / "strips.tif", 8, 4, rows, rows_per_strip=1)
    page = read_tiff(path)
    assert page.pixel(0, 3) == 1
    assert page.pixel(2, 3) == 0


def test_the_reader_turns_the_bits_over_for_black_is_zero(tmp_path):
    """A black-is-zero image has a 0 bit for the ink; a white-is-zero a 1.

    Both hold the same image and are read the same way.
    """
    rows = [bytes(1) for _ in range(4)]
    rows[1] = bytes([0b00100000])
    zero = write_tiff(tmp_path / "zero.tif", 8, 4, rows, photometric=1)
    one = write_tiff(tmp_path / "one.tif", 8, 4, rows, photometric=0)
    assert zero.read_bytes() != one.read_bytes()
    for page in (read_tiff(zero), read_tiff(one)):
        assert page.pixel(2, 1) == 1
        assert page.pixel(1, 1) == 0


def test_the_reader_refuses_a_compressed_file_naming_compression(tmp_path):
    """A file that is compressed is refused, and the tag is named."""
    path = a_tiff(tmp_path, compression=5)
    with pytest.raises(RenderError) as error:
        read_tiff(path)
    assert "Compression" in str(error.value)
    assert "259" in str(error.value)


def test_the_reader_refuses_more_than_one_bit_naming_the_tag(tmp_path):
    """Only one bit per sample is read."""
    path = a_tiff(tmp_path, bits=8)
    with pytest.raises(RenderError) as error:
        read_tiff(path)
    assert "BitsPerSample" in str(error.value)


def test_the_reader_refuses_more_than_one_sample_naming_the_tag(tmp_path):
    """Only one sample per pixel is read."""
    path = a_tiff(tmp_path, samples=4)
    with pytest.raises(RenderError) as error:
        read_tiff(path)
    assert "SamplesPerPixel" in str(error.value)


def test_the_reader_refuses_a_file_that_is_not_a_tiff(tmp_path):
    """A file that is not a TIFF is refused, and the message says why."""
    path = tmp_path / "not.tif"
    path.write_bytes(b"not a TIFF at all")
    with pytest.raises(RenderError) as error:
        read_tiff(path)
    assert "not a TIFF" in str(error.value)


def test_the_reader_refuses_a_truncated_file(tmp_path):
    """A file that is cut off is refused, and the message says where."""
    path = a_tiff(tmp_path)
    cut = tmp_path / "cut.tif"
    cut.write_bytes(path.read_bytes()[:20])
    with pytest.raises(RenderError) as error:
        read_tiff(cut)
    assert "cut off" in str(error.value)


def test_the_reader_refuses_a_strip_past_the_end_of_the_file(tmp_path):
    """A strip that lies past the end of the file is refused."""
    path = write_tiff(
        tmp_path / "past.tif", 8, 4, [bytes(1) for _ in range(4)], offsets=[4096]
    )
    with pytest.raises(RenderError) as error:
        read_tiff(path)
    assert "the strip at 4096" in str(error.value)


# ---- the shift ---------------------------------------------------------------


def _bits(row: bytes) -> list[int]:
    """The bits of a packed row, one per pixel."""
    return [(byte >> (7 - (number & 7))) & 1 for byte in row for number in range(8)]


def a_dot(width: int = 8, height: int = 6, x: int = 3, y: int = 2) -> Raster:
    """A page with one ink pixel."""
    rows = []
    for y in range(height):
        row = bytearray((width + 7) // 8)
        if y == 2:
            row[x >> 3] |= 0x80 >> (x & 7)
        rows.append(bytes(row))
    return Raster(width, height, tuple(rows))


def test_a_shift_moves_the_ink_exactly_as_told():
    """The ink moves by whole pixels and the space it leaves is paper."""
    moved = shift(a_dot(), 2, 0)
    assert moved.pixel(5, 2) == 1
    assert moved.pixel(3, 2) == 0
    assert moved.pixel(4, 2) == 0


def test_a_shift_moves_the_ink_down():
    """The ink moves down by whole rows."""
    moved = shift(a_dot(), 0, 2)
    assert moved.pixel(3, 4) == 1
    assert moved.pixel(3, 2) == 0
    assert moved.pixel(3, 0) == 0


def test_a_shift_to_the_left_leaves_paper_on_the_right():
    """The ink moves left and the space it leaves is paper."""
    moved = shift(a_dot(), -2, 0)
    assert moved.pixel(1, 2) == 1
    assert moved.pixel(3, 2) == 0


def test_a_shift_that_leaves_the_page_drops_the_ink():
    """Ink that falls off the page is lost: a plane is never made larger."""
    moved = shift(a_dot(), 100, 0)
    assert all(pixel == 0 for row in moved.rows for pixel in _bits(row))
    moved = shift(a_dot(), 0, -100)
    assert all(pixel == 0 for row in moved.rows for pixel in _bits(row))


def test_a_shift_of_nothing_changes_nothing():
    """A shift of zero pixels leaves the page as it is."""
    page = a_dot()
    moved = shift(page, 0, 0)
    assert moved.rows == page.rows


def test_a_shift_keeps_the_size_of_the_page():
    """A plane is shifted, never made larger."""
    moved = shift(a_dot(), 3, 3)
    assert (moved.width, moved.height) == (8, 6)


# ---- writing ----------------------------------------------------------------


def test_a_page_is_written_as_a_binary_pbm(tmp_path):
    """A raster is written as a PBM that can be read back."""
    from librejet.raster import load_pbm

    page = a_dot()
    path = write_pbm(tmp_path / "dot.pbm", page)
    again = load_pbm(path)
    assert (again.width, again.height) == (page.width, page.height)
    assert again.rows == page.rows
