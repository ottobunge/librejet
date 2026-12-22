"""Pages from PDF and PostScript, rasterised by Ghostscript.

Ghostscript is run as a program, never linked into the host software: it is
free software under a copyleft licence, and `software/README.md` names it.
Four of its devices are used:

* `pbmraw` writes one binary PBM (P4) per page: the mono page.
* `tiffsep1` writes one bilevel TIFF per colour separation, one bit per
  sample: the four planes of a colour page.
* `tiff24nc` writes the page in RGB, three samples a pixel.
* `tiff32nc` writes the page in the CMYK of Ghostscript's own conversion,
  four samples a pixel.

The first two are read into `raster.Raster`, the one-bit image the rest of
the host software works with: a 1 bit is ink, a 0 bit is paper.  The last
two are read as the bytes of their samples: they are the two continuous-tone
rasters of the page that the black generation needs.

The colour separation is the one Ghostscript makes: it converts the colours
of the page into its own CMYK and screens every separation on its own.  The
measurements of that are in `software/README.md`; the host does not change
what Ghostscript decides about the colours, except for the neutral colours
of the page, which the host gives to the black ink alone (see `blackgen`).
"""
from __future__ import annotations

import re
import struct
import subprocess
import tempfile
from pathlib import Path

from . import raster
from .blackgen import generate_black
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

#: The device that writes the page in RGB: three samples a pixel.
RGB_DEVICE = "tiff24nc"

#: The device that writes the page in the CMYK of Ghostscript: four samples
#: a pixel.
CMYK_DEVICE = "tiff32nc"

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

# The tags the reader reads.  The other fields of the file are skipped, of
# any type: the continuous-tone rasters of Ghostscript carry an ICC profile,
# which is a field of type 7 that this reader does not use.
_READ_TAGS = frozenset({256, 257, 258, 259, 262, 266, 273, 277, 279, 284})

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


def _run_gs(
    arguments: list[str],
    timeout: float = GS_TIMEOUT,
    stdin: bytes | None = None,
) -> subprocess.CompletedProcess:
    """Run Ghostscript with these arguments and return what it did.

    The arguments are a list, never a shell string.  A Ghostscript that
    fails is an error that keeps what it said on its error output.  The
    bytes of `stdin` are given to Ghostscript on its standard input, which
    is how a raster is fed to it.
    """
    command = [GS, "-q", "-dNOPAUSE", "-dBATCH", *arguments]
    try:
        if stdin is None:
            done = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        else:
            done = subprocess.run(command, input=stdin, capture_output=True, timeout=timeout)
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
    black_generation: bool = True,
) -> dict[str, Raster]:
    """Separate one page of a PDF or PostScript file into its four inks.

    The planes are the ones Ghostscript's `tiffsep1` device writes, read
    from their TIFF files: C, M, Y and K.  They are written into `out_dir`
    as `page-001-C.pbm` and so on, and returned by ink.

    With the black generation on -- and it is on by default -- the neutral
    colours of the page are given to the black ink alone: the page is
    rasterised twice more, in RGB and in CMYK, the pixels that are neutral
    and carry colour ink are changed, and the changed raster is separated
    again.  The planes of that second separation are the ones returned.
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
        if black_generation:
            planes, _ = _black_generate(path, dpi, page, planes, out, timeout)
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
    black_generation: bool = True,
) -> list[dict[str, Raster]]:
    """Separate every page of a PDF or PostScript file into its four inks.

    Ghostscript separates the whole file in one run; the planes are returned
    page by page, and written into `out_dir` as `page-001-C.pbm` and so on.

    With the black generation on -- and it is on by default -- the neutral
    colours of every page are given to the black ink alone, as in
    `separate_page`.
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
        if black_generation:
            rasters = _contone_rasters(path, dpi, out, timeout)
            for index, number in enumerate(sorted(by_page)):
                pages[index], _ = _black_generate(
                    path, dpi, number, pages[index], out, timeout, rasters
                )
    if out_dir is not None:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        for number, planes in enumerate(pages, start=1):
            for ink, plane in planes.items():
                write_pbm(out_dir / f"page-{number:03d}-{ink}.pbm", plane)
    return pages


# ---- the black generation ----------------------------------------------------


def _contone_rasters(
    path: Path, dpi: int, work: Path, timeout: float, page: int | None = None
) -> dict[str, Path]:
    """The continuous-tone rasters of the pages of a file.

    Two passes of Ghostscript: the page in RGB and the page in the CMYK of
    Ghostscript's own conversion.  The files are named after the page they
    hold, `tiff24nc-1.tif` and so on.  With a page given, only that page is
    rasterised.
    """
    out = work / "contone"
    out.mkdir(exist_ok=True)
    rasters: dict[str, Path] = {}
    for device in (RGB_DEVICE, CMYK_DEVICE):
        arguments = [
            f"-sDEVICE={device}",
            f"-r{dpi}",
            "-sCompression=none",
        ]
        if page is None:
            arguments.append(f"-sOutputFile={out / (device + '-%d.tif')}")
        else:
            arguments += [
                f"-dFirstPage={page}",
                f"-dLastPage={page}",
                f"-sOutputFile={out / f'{device}-{page}.tif'}",
            ]
        arguments.append(str(path))
        _run_gs(arguments, timeout)
    for device in (RGB_DEVICE, CMYK_DEVICE):
        if page is None:
            for file in sorted(out.glob(f"{device}-*.tif")):
                rasters[file.stem] = file
        else:
            rasters[f"{device}-{page}"] = out / f"{device}-{page}.tif"
    return rasters


def _black_generate(
    path: Path,
    dpi: int,
    page: int,
    planes: dict[str, Raster],
    work: Path,
    timeout: float,
    rasters: dict[str, Path] | None = None,
) -> tuple[dict[str, Raster], int]:
    """The planes of one page with the neutral colours given to the black ink.

    The two continuous-tone rasters of the page are read, the neutral pixels
    that carry colour ink are changed, and the changed raster is separated
    again.  The planes of that second separation are the ones returned, with
    the number of pixels that were changed.  When no pixel was changed the
    planes of the direct separation are returned as they are.
    """
    width = planes["C"].width
    height = planes["C"].height
    for ink, plane in planes.items():
        if (plane.width, plane.height) != (width, height):
            raise RenderError(
                f"the separations of page {page} are not of one size: the {ink} plane is "
                f"{plane.width}x{plane.height} pixels and the C plane is {width}x{height}"
            )
    if rasters is None:
        rasters = _contone_rasters(path, dpi, work, timeout, page)
    rgb_file = rasters.get(f"{RGB_DEVICE}-{page}")
    cmyk_file = rasters.get(f"{CMYK_DEVICE}-{page}")
    if rgb_file is None or cmyk_file is None or not rgb_file.exists() or not cmyk_file.exists():
        raise RenderError(
            f"Ghostscript made no continuous-tone raster of page {page} of {path}"
        )
    rgb, rgb_width, rgb_height = read_contone_tiff(rgb_file)
    cmyk, cmyk_width, cmyk_height = read_contone_tiff(cmyk_file)
    if (rgb_width, rgb_height) != (width, height) or (cmyk_width, cmyk_height) != (width, height):
        raise RenderError(
            f"the continuous-tone rasters of page {page} are {rgb_width}x{rgb_height} pixels "
            f"(RGB) and {cmyk_width}x{cmyk_height} pixels (CMYK), "
            f"the separations are {width}x{height} pixels"
        )
    changed, moved = generate_black(rgb, cmyk, width, height)
    # The two rasters are not needed any more: the changed one is fed to
    # Ghostscript, and the memory of a page at 600 dpi is worth keeping free.
    del rgb, cmyk
    if not moved:
        return planes, 0
    return _separate_raster(changed, width, height, dpi, work, timeout), moved


def _separate_raster(
    raster_bytes: bytes, width: int, height: int, dpi: int, work: Path, timeout: float
) -> dict[str, Raster]:
    """Separate a continuous-tone CMYK raster into the four inks.

    A TIFF is not a PostScript input, so the raster is wrapped in a page of
    one image, which Ghostscript separates exactly as it separates a page.
    """
    out = work / "after"
    out.mkdir(exist_ok=True)
    done = _run_gs(
        [
            "-sDEVICE=tiffsep1",
            f"-r{dpi}",
            "-sCompression=none",
            "-dFIXEDMEDIA",
            f"-g{width}x{height}",
            f"-sOutputFile={out / 'base-%d.tif'}",
            "-",
        ],
        timeout,
        stdin=_image_page(width, height, dpi) + raster_bytes + b"\nshowpage\n",
    )
    found = _read_separations(out)
    if not found:
        said = _stderr(done.stderr)
        raise RenderError(
            "Ghostscript made no page out of the changed raster" + (f": {said}" if said else "")
        )
    return found[min(found)]


def _image_page(width: int, height: int, dpi: int) -> bytes:
    """The PostScript page of one image: the raster follows it on the input.

    The image matrix is `[width 0 0 -height 0 height]`: the unit square
    would draw one pixel, which is a blank page.  The page is scaled to the
    size of the raster, and the raster is read from the current file.
    """
    points = f"{width * 72 / dpi:.6f} {height * 72 / dpi:.6f}"
    return (
        "%!PS-Adobe-3.0\n"
        "/DeviceCMYK setcolorspace\n"
        f"{points} scale\n"
        f"<< /ImageType 1 /Width {width} /Height {height} /BitsPerComponent 8"
        f" /ImageMatrix [{width} 0 0 -{height} 0 {height}]"
        " /Decode [0 1 0 1 0 1 0 1] /DataSource currentfile >> image\n"
    ).encode("ascii")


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
        with path.open("rb") as handle:
            endian, tags = _read_tiff_tags(handle, path)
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

            row_bytes = (width + 7) // 8
            rows: list[bytes] = []
            for offset, count in zip(*_strips(tags, path)):
                chunk = _read_strip(handle, offset, count, path)
                if count % row_bytes:
                    raise RenderError(
                        f"{path}: the strip at {offset} holds {count} bytes, "
                        f"which is not a whole number of rows of {row_bytes} bytes"
                    )
                for start in range(0, count, row_bytes):
                    rows.append(chunk[start : start + row_bytes])
    except OSError as error:
        raise RenderError(f"{path}: {error}") from error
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


def read_contone_tiff(path: str | Path) -> tuple[bytes, int, int]:
    """Read an uncompressed TIFF of eight-bit samples.

    The samples of the raster, the width of the page and the height of the
    page are returned.  Three samples a pixel are the RGB of the page (the
    `tiff24nc` device of Ghostscript), four are the CMYK of Ghostscript's own
    conversion (the `tiff32nc` device).  Only that shape is read: eight bits
    a sample, uncompressed, the rows in strips, in either byte order.  Any
    other shape is refused, and the message names the tag that does not fit.
    """
    path = Path(path)
    try:
        with path.open("rb") as handle:
            endian, tags = _read_tiff_tags(handle, path)
            width = _tag_number(tags, 256, path)
            height = _tag_number(tags, 257, path)
            bits = tags.get(258)
            if not bits or set(bits) != {8}:
                raise RenderError(
                    f"{path}: the BitsPerSample tag (258) is {bits[0] if bits else 0}, "
                    "this reader reads eight bits a sample"
                )
            compression = _tag_number(tags, 259, path)
            if compression != 1:
                raise RenderError(
                    f"{path}: the Compression tag (259) is {compression}, "
                    "this reader reads uncompressed images only"
                )
            samples = _tag_number(tags, 277, path)
            if samples not in (3, 4):
                raise RenderError(
                    f"{path}: the SamplesPerPixel tag (277) is {samples}, "
                    "this reader reads three samples a pixel (RGB) or four (CMYK)"
                )
            photometric = _tag_number(tags, 262, path)
            wanted = {3: 2, 4: 5}[samples]  # 2 is RGB, 5 is separated CMYK
            if photometric != wanted:
                raise RenderError(
                    f"{path}: the PhotometricInterpretation tag (262) is {photometric}, "
                    f"this reader reads RGB (2) and separated CMYK (5)"
                )
            planar = _tag_number(tags, 284, path, default=1)
            if planar != 1:
                raise RenderError(
                    f"{path}: the PlanarConfiguration tag (284) is {planar}, "
                    "this reader reads contiguous planes"
                )
            row_bytes = width * samples
            body = bytearray(width * height * samples)
            position = 0
            for offset, count in zip(*_strips(tags, path)):
                chunk = _read_strip(handle, offset, count, path)
                if count % row_bytes:
                    raise RenderError(
                        f"{path}: the strip at {offset} holds {count} bytes, "
                        f"which is not a whole number of rows of {row_bytes} bytes"
                    )
                body[position : position + count] = chunk
                position += count
    except OSError as error:
        raise RenderError(f"{path}: {error}") from error
    if position != len(body):
        raise RenderError(
            f"{path}: the strips hold {position} bytes, "
            f"a page of {width}x{height} pixels with {samples} samples holds "
            f"{width * height * samples}"
        )
    return bytes(body), width, height


def _read_tiff_tags(handle, path: Path) -> tuple[str, dict[int, list[int]]]:
    """The byte order and the tags the reader uses, read from an open file."""
    handle.seek(0)
    head = handle.read(8)
    if len(head) < 8:
        raise RenderError(f"{path}: a TIFF holds at least 8 bytes, this one holds {len(head)}")
    if head[:2] == b"II":
        endian = "<"
    elif head[:2] == b"MM":
        endian = ">"
    else:
        raise RenderError(f"{path}: not a TIFF: it starts with {head[:2]!r}")
    magic, first = struct.unpack_from(endian + "HI", head, 2)
    if magic != 42:
        raise RenderError(f"{path}: not a TIFF: the magic number is {magic}")
    return endian, _read_ifd(handle, first, endian, path)


def _read_ifd(handle, offset: int, endian: str, path: Path) -> dict[int, list[int]]:
    """Read the image file directory of a TIFF.

    Only the fields the reader uses are read; the others are skipped, of any
    type: the continuous-tone rasters of Ghostscript carry an ICC profile,
    which is a field of type 7 that this reader does not use.
    """
    handle.seek(offset)
    raw = handle.read(2)
    if len(raw) < 2:
        raise RenderError(f"{path}: the directory of the TIFF lies outside the file")
    count = struct.unpack(endian + "H", raw)[0]
    entries = handle.read(count * 12)
    if len(entries) < count * 12:
        raise RenderError(f"{path}: the directory of the TIFF is cut off")
    tags: dict[int, list[int]] = {}
    for number in range(count):
        place = number * 12
        tag, kind, length = struct.unpack_from(endian + "HHI", entries, place)
        if tag not in _READ_TAGS:
            continue  # a field this reader does not use: it is skipped, of any type
        size = _TIFF_TYPE_SIZES.get(kind)
        if size is None:
            continue  # a field type this reader does not know: it is not needed
        total = size * length
        if total <= 4:
            raw = entries[place + 8 : place + 8 + total]
        else:
            where = struct.unpack_from(endian + "I", entries, place + 8)[0]
            handle.seek(where)
            raw = handle.read(total)
        if len(raw) != total:
            raise RenderError(f"{path}: the field {tag} of the TIFF lies outside the file")
        if kind == 3:
            values = list(struct.unpack(endian + f"{length}H", raw))
        elif kind == 4:
            values = list(struct.unpack(endian + f"{length}I", raw))
        else:
            values = list(raw)
        tags[tag] = values
    return tags


def _strips(tags: dict[int, list[int]], path: Path) -> tuple[list[int], list[int]]:
    """The offsets and the lengths of the strips of a TIFF."""
    offsets = tags.get(273)
    counts = tags.get(279)
    if not offsets or not counts:
        raise RenderError(
            f"{path}: the StripOffsets tag (273) or the StripByteCounts tag (279) is missing"
        )
    return offsets, counts


def _read_strip(handle, offset: int, count: int, path: Path) -> bytes:
    """The bytes of one strip of a TIFF."""
    handle.seek(offset)
    chunk = handle.read(count)
    if len(chunk) != count:
        raise RenderError(f"{path}: the strip at {offset} holds {len(chunk)} bytes, expected {count}")
    return chunk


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
