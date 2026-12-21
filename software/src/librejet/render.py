"""Pages from PDF and PostScript, rasterised by Ghostscript.

Ghostscript is run as a program, never linked into the host software: it is
free software under a copyleft licence, and `software/README.md` names it.
Two of its devices are used:

* `pbmraw` writes one binary PBM (P4) per page: the mono page.
* `tiffsep1` writes one bilevel TIFF per colour separation, one bit per
  sample: the four planes of a colour page.

Both are read into `raster.Raster`, the one-bit image the rest of the host
software works with: a 1 bit is ink, a 0 bit is paper.

The colour separation is the one Ghostscript makes: it converts the colours
of the page into its own CMYK and screens every separation on its own.  The
measurements of that are in `software/README.md`; the host does not change
what Ghostscript decides about the colours.
"""
from __future__ import annotations

import re
import struct
import subprocess
import tempfile
from pathlib import Path

from . import raster
from .machine import Machine
from .raster import Raster

#: The program that rasterises the pages.  It is looked for on the PATH.
GS = "gs"

#: How long Ghostscript may take for one file, in seconds.
GS_TIMEOUT = 120.0

#: The inks of a colour page, in the order the separation files are read.
INK_PLANES = ("C", "M", "Y", "K")

#: The names Ghostscript gives its separations, and the inks they hold.
SEPARATION_INKS = {"cyan": "C", "magenta": "M", "yellow": "Y", "black": "K"}

#: The name of a separation file: `base-<page>(<separation>).tif`.
_SEPARATION = re.compile(r"^(?P<stem>.*?)-(?P<page>\d+)\((?P<ink>[^)]*)\)\.tif$", re.IGNORECASE)

# The TIFF tags the reader needs, and the names it says when one is wrong.
_TIFF_TAGS = {
    256: "ImageWidth",
    257: "ImageLength",
    258: "BitsPerSample",
    259: "Compression",
    262: "PhotometricInterpretation",
    266: "FillOrder",
    273: "StripOffsets",
    277: "SamplesPerPixel",
    278: "RowsPerStrip",
    279: "StripByteCounts",
    284: "PlanarConfiguration",
}

# The size of every TIFF field type, in bytes.
_TIFF_TYPE_SIZES = {
    1: 1,  # BYTE
    2: 1,  # ASCII
    3: 2,  # SHORT
    4: 4,  # LONG
    5: 8,  # RATIONAL
    6: 1,  # SBYTE
    7: 1,  # UNDEFINED
    8: 2,  # SSHORT
    9: 4,  # SLONG
    10: 8,  # SRATIONAL
    11: 4,  # FLOAT
    12: 8,  # DOUBLE
}

# A byte with every bit turned over: the ink of a black-is-zero image.
_INVERTED = bytes(255 - value for value in range(256))


class RenderError(ValueError):
    """A page that cannot be rendered."""


# ---- Ghostscript ------------------------------------------------------------


def _run_gs(arguments: list[str], timeout: float = GS_TIMEOUT) -> subprocess.CompletedProcess:
    """Run Ghostscript with these arguments and return what it did.

    The arguments are a list, never a shell string.  A Ghostscript that
    fails is an error that keeps what it said on its error output.
    """
    command = [GS, "-q", "-dNOPAUSE", "-dBATCH", *arguments]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as error:
        raise RenderError(
            f"{GS} is not on the PATH: Ghostscript is needed to rasterise the pages"
        ) from error
    except subprocess.TimeoutExpired as error:
        said = _stderr(error.stderr)
        raise RenderError(
            f"{GS} did not finish in {timeout} seconds" + (f": {said}" if said else "")
        ) from error
    if done.returncode != 0:
        said = _stderr(done.stderr)
        raise RenderError(f"{GS} failed" + (f": {said}" if said else ""))
    return done


def _stderr(text: str | bytes | None) -> str:
    """What Ghostscript said on its error output, in one line."""
    if not text:
        return ""
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    return " ".join(text.split())


def _no_page(path: Path, done: subprocess.CompletedProcess) -> RenderError:
    """The error for a file Ghostscript did not turn into a page."""
    said = _stderr(done.stderr)
    return RenderError(f"{path}: {GS} made no page out of it" + (f": {said}" if said else ""))


# ---- the pages --------------------------------------------------------------


def render_pages(
    path: str | Path,
    dpi: int = 600,
    out_dir: str | Path | None = None,
    *,
    timeout: float = GS_TIMEOUT,
) -> list[Raster]:
    """Render every page of a PDF or PostScript file as a mono page.

    The pages are written into `out_dir` as `page-001.pbm`, `page-002.pbm`
    and so on, and returned as rasters.  Ghostscript renders the page at its
    own size: the host neither scales it nor places it on another one.
    """
    path = Path(path)
    if dpi <= 0:
        raise RenderError(f"{dpi} is not a resolution")
    with tempfile.TemporaryDirectory(prefix="librejet-render-") as work:
        out = Path(work)
        done = _run_gs(
            [
                "-sDEVICE=pbmraw",
                f"-r{dpi}",
                f"-sOutputFile={out / 'page-%03d.pbm'}",
                str(path),
            ],
            timeout,
        )
        files = sorted(out.glob("page-*.pbm"))
        if not files:
            raise _no_page(path, done)
        pages = [raster.load_pbm(file) for file in files]
    if out_dir is not None:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        for number, page in enumerate(pages, start=1):
            write_pbm(out_dir / f"page-{number:03d}.pbm", page)
    return pages


def separate_page(
    path: str | Path,
    dpi: int = 600,
    page: int = 1,
    out_dir: str | Path | None = None,
    *,
    timeout: float = GS_TIMEOUT,
) -> dict[str, Raster]:
    """Separate one page of a PDF or PostScript file into its four inks.

    The planes are the ones Ghostscript's `tiffsep1` device writes, read
    from their TIFF files: C, M, Y and K.  They are written into `out_dir`
    as `page-001-C.pbm` and so on, and returned by ink.
    """
    path = Path(path)
    if dpi <= 0:
        raise RenderError(f"{dpi} is not a resolution")
    if page < 1:
        raise RenderError(f"page {page} does not exist: the pages are counted from 1")
    with tempfile.TemporaryDirectory(prefix="librejet-separate-") as work:
        out = Path(work)
        done = _run_gs(
            [
                "-sDEVICE=tiffsep1",
                f"-r{dpi}",
                "-sCompression=none",
                f"-dFirstPage={page}",
                f"-dLastPage={page}",
                f"-sOutputFile={out / 'base-%d.tif'}",
                str(path),
            ],
            timeout,
        )
        found = _read_separations(out)
        if not found:
            raise _no_page(path, done)
        # Ghostscript numbers the pages of one file from 1, so the page that
        # was asked for is the only one here.
        planes = found[min(found)]
    if out_dir is not None:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        for ink, plane in planes.items():
            write_pbm(out_dir / f"page-{page:03d}-{ink}.pbm", plane)
    return planes


def separate_pages(
    path: str | Path,
    dpi: int = 600,
    out_dir: str | Path | None = None,
    *,
    timeout: float = GS_TIMEOUT,
) -> list[dict[str, Raster]]:
    """Separate every page of a PDF or PostScript file into its four inks.

    Ghostscript separates the whole file in one run; the planes are returned
    page by page, and written into `out_dir` as `page-001-C.pbm` and so on.
    """
    path = Path(path)
    if dpi <= 0:
        raise RenderError(f"{dpi} is not a resolution")
    with tempfile.TemporaryDirectory(prefix="librejet-separate-") as work:
        out = Path(work)
        done = _run_gs(
            [
                "-sDEVICE=tiffsep1",
                f"-r{dpi}",
                "-sCompression=none",
                f"-sOutputFile={out / 'base-%d.tif'}",
                str(path),
            ],
            timeout,
        )
        by_page = _read_separations(out)
        if not by_page:
            raise _no_page(path, done)
        pages = [by_page[number] for number in sorted(by_page)]
    if out_dir is not None:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        for number, planes in enumerate(pages, start=1):
            for ink, plane in planes.items():
                write_pbm(out_dir / f"page-{number:03d}-{ink}.pbm", plane)
    return pages


def _read_separations(directory: Path) -> dict[int, dict[str, Raster]]:
    """Read the separation files of a directory, by page and by ink."""
    by_page: dict[int, dict[str, Raster]] = {}
    for file in sorted(directory.glob("*.tif")):
        found = _SEPARATION.match(file.name)
        if found is None:
            continue
        ink = SEPARATION_INKS.get(found.group("ink").lower())
        if ink is None:
            continue  # a separation of another ink: the printer has no head for it
        number = int(found.group("page"))
        by_page.setdefault(number, {})[ink] = read_tiff(file)
    for number, planes in by_page.items():
        missing = [ink for ink in INK_PLANES if ink not in planes]
        if missing:
            raise RenderError(
                f"the separations of page {number} have no {', '.join(missing)}: "
                f"they hold {', '.join(sorted(planes))}"
            )
    return by_page


# ---- the TIFF reader --------------------------------------------------------


def read_tiff(path: str | Path) -> Raster:
    """Read a bilevel TIFF: one bit per sample, one sample, no compression.

    Only the shape Ghostscript's `tiffsep1` device writes is read: one bit
    per sample, one sample per pixel, uncompressed, the rows in strips, in
    either byte order.  Any other shape is refused, and the message names
    the tag that does not fit.
    """
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as error:
        raise RenderError(f"{path}: {error}") from error
    if len(data) < 8:
        raise RenderError(f"{path}: a TIFF holds at least 8 bytes, this one holds {len(data)}")
    if data[:2] == b"II":
        endian = "<"
    elif data[:2] == b"MM":
        endian = ">"
    else:
        raise RenderError(f"{path}: not a TIFF: it starts with {data[:2]!r}")
    magic, first = struct.unpack_from(endian + "HI", data, 2)
    if magic != 42:
        raise RenderError(f"{path}: not a TIFF: the magic number is {magic}")
    tags = _read_ifd(data, first, endian, path)

    width = _tag_number(tags, 256, path)
    height = _tag_number(tags, 257, path)
    bits = _tag_number(tags, 258, path)
    if bits != 1:
        raise RenderError(
            f"{path}: the BitsPerSample tag (258) is {bits}, "
            "this reader reads one bit per sample"
        )
    compression = _tag_number(tags, 259, path)
    if compression != 1:
        raise RenderError(
            f"{path}: the Compression tag (259) is {compression}, "
            "this reader reads uncompressed images only"
        )
    photometric = _tag_number(tags, 262, path)
    if photometric not in (0, 1):
        raise RenderError(
            f"{path}: the PhotometricInterpretation tag (262) is {photometric}, "
            "this reader reads white-is-zero or black-is-zero"
        )
    samples = _tag_number(tags, 277, path)
    if samples != 1:
        raise RenderError(
            f"{path}: the SamplesPerPixel tag (277) is {samples}, "
            "this reader reads one sample per pixel"
        )
    planar = _tag_number(tags, 284, path, default=1)
    if planar != 1:
        raise RenderError(
            f"{path}: the PlanarConfiguration tag (284) is {planar}, "
            "this reader reads contiguous planes"
        )
    fill = _tag_number(tags, 266, path, default=1)
    if fill != 1:
        raise RenderError(
            f"{path}: the FillOrder tag (266) is {fill}, "
            "this reader reads the most significant bit first"
        )
    offsets = tags.get(273)
    counts = tags.get(279)
    if not offsets or not counts:
        raise RenderError(
            f"{path}: the StripOffsets tag (273) or the StripByteCounts tag (279) is missing"
        )

    row_bytes = (width + 7) // 8
    rows: list[bytes] = []
    for offset, count in zip(offsets, counts):
        chunk = data[offset : offset + count]
        if len(chunk) != count:
            raise RenderError(
                f"{path}: the strip at {offset} holds {len(chunk)} bytes, expected {count}"
            )
        if count % row_bytes:
            raise RenderError(
                f"{path}: the strip at {offset} holds {count} bytes, "
                f"which is not a whole number of rows of {row_bytes} bytes"
            )
        for start in range(0, count, row_bytes):
            rows.append(chunk[start : start + row_bytes])
    if len(rows) != height:
        raise RenderError(
            f"{path}: the strips hold {len(rows)} rows, "
            f"the ImageLength tag (257) says {height}"
        )
    if photometric == 1:
        # BlackIsZero: a 0 bit is ink, so every bit is turned over.
        rows = [row.translate(_INVERTED) for row in rows]
    rows = [_mask_padding(row, width) for row in rows]
    return Raster(width, height, tuple(rows))


def _read_ifd(data: bytes, offset: int, endian: str, path: Path) -> dict[int, list[int]]:
    """Read the image file directory of a TIFF."""
    if offset + 2 > len(data):
        raise RenderError(f"{path}: the directory of the TIFF lies outside the file")
    count = struct.unpack_from(endian + "H", data, offset)[0]
    tags: dict[int, list[int]] = {}
    for number in range(count):
        place = offset + 2 + number * 12
        if place + 12 > len(data):
            raise RenderError(f"{path}: the directory of the TIFF is cut off")
        tag, kind, length = struct.unpack_from(endian + "HHI", data, place)
        size = _TIFF_TYPE_SIZES.get(kind)
        if size is None:
            continue  # a field type this reader does not know: it is not needed
        total = size * length
        if total <= 4:
            raw = data[place + 8 : place + 8 + total]
        else:
            where = struct.unpack_from(endian + "I", data, place + 8)[0]
            raw = data[where : where + total]
        if len(raw) != total:
            raise RenderError(f"{path}: the field {tag} of the TIFF lies outside the file")
        if kind == 3:
            values = list(struct.unpack(endian + f"{length}H", raw))
        elif kind == 4:
            values = list(struct.unpack(endian + f"{length}I", raw))
        elif kind == 1:
            values = list(raw)
        else:
            values = list(raw)
        tags[tag] = values
    return tags


def _tag_number(tags: dict[int, list[int]], tag: int, path: Path, default: int | None = None) -> int:
    """The one number of a TIFF tag."""
    values = tags.get(tag)
    if not values:
        if default is None:
            name = _TIFF_TAGS.get(tag, str(tag))
            raise RenderError(f"{path}: the {name} tag ({tag}) is missing")
        return default
    return values[0]


def _mask_padding(row: bytes, width: int) -> bytes:
    """Clear the bits that follow the last pixel of a row."""
    spare = (-width) % 8
    if not spare:
        return bytes(row)
    return bytes(row[:-1]) + bytes([row[-1] & ((0xFF << spare) & 0xFF)])


# ---- registration ------------------------------------------------------------


def shift(raster: Raster, dx: int, dy: int) -> Raster:
    """Move the ink of a plane by whole pixels: right and down.

    A positive `dx` moves the ink to the right and a positive `dy` moves it
    down; the space that is left behind is paper.  The ink that falls off
    the page is lost: a plane is never made larger.
    """
    width, height = raster.width, raster.height
    rows: list[bytes] = []
    for y in range(height):
        source = y - dy
        if 0 <= source < height:
            rows.append(_shift_row(raster.rows[source], dx, width))
        else:
            rows.append(bytes(raster.row_bytes))
    return Raster(width, height, tuple(rows))


def _shift_row(row: bytes, dx: int, width: int) -> bytes:
    """Move the bits of one row to the right by `dx` pixels."""
    if dx == 0:
        return bytes(row)
    value = int.from_bytes(row, "big")
    if dx > 0:
        value >>= dx
    else:
        value <<= -dx
    value &= (1 << width) - 1
    return value.to_bytes(len(row), "big")


# ---- the page size -----------------------------------------------------------


def check_page_size(machine: Machine, page: Raster, dpi: int) -> None:
    """Refuse a page that is not the page the machine prints.

    The page is printed at its own size: it is neither scaled nor placed, so
    a page of another size is an error that names both sizes.
    """
    if (page.width, page.height) == (machine.page_width_px, machine.page_height_px):
        return
    raise RenderError(
        f"the page is {_millimetres(page.width, dpi):.1f} x {_millimetres(page.height, dpi):.1f} mm "
        f"({page.width}x{page.height} pixels at {dpi} dpi), "
        f"{machine.name} prints {_millimetres(machine.page_width_px, dpi):.1f} x "
        f"{_millimetres(machine.page_height_px, dpi):.1f} mm "
        f"({machine.page_width_px}x{machine.page_height_px} pixels)"
    )


def _millimetres(pixels: int, dpi: int) -> float:
    """A length in pixels as millimetres."""
    return pixels * 25.4 / dpi


# ---- writing a page ----------------------------------------------------------


def write_pbm(path: str | Path, page: Raster) -> Path:
    """Write a raster as a binary PBM (P4): a 1 bit is ink."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"P4\n%d %d\n" % (page.width, page.height) + b"".join(page.rows))
    return path
