"""PDF pages for the tests.

The tests write the PDFs they need themselves, so no binary fixture is kept in
the repository: every page a test checks is readable in the test source.

The files are plain PDF 1.4 with one page each, a media box, a content stream
of filled rectangles and a little text.
"""
from __future__ import annotations

from pathlib import Path

# The page sizes in PostScript points (1/72 inch).  A4 is the ISO 216 size of
# 210 x 297 mm and a point is 25.4/72 mm, so A4 is 595.276 x 841.890 points.
# US Letter is 8.5 x 11 inches.
A4_PT = (210 * 72 / 25.4, 297 * 72 / 25.4)
LETTER_PT = (612.0, 792.0)

# The colours the tests need, as the fractions of the ink they hold.  They
# are the pure inks of the process colour space: a cyan rectangle is the
# cyan of the ink, not the pale cyan a screen shows.
BLACK = (0.0, 0.0, 0.0)
CYAN = (0.0, 1.0, 1.0)
MAGENTA = (1.0, 0.0, 1.0)
YELLOW = (1.0, 1.0, 0.0)
GREY = (0.5, 0.5, 0.5)


def rectangle(x: float, y: float, width: float, height: float, colour=BLACK) -> str:
    """A filled rectangle, in PDF units: points, origin at the bottom left."""
    r, g, b = colour
    return f"{r:g} {g:g} {b:g} rg {x:g} {y:g} {width:g} {height:g} re f\n"


def text(x: float, y: float, size: float, string: str) -> str:
    """A short line of text, in PDF units."""
    return f"BT /F1 {size:g} Tf {x:g} {y:g} Td ({string}) Tj ET\n"


def write_pdf(path: Path, pages) -> Path:
    """Write a PDF with the given pages.

    Every page is a pair `(size, content)`: the size in points and the content
    stream as a string, built with `rectangle` and `text`.  A page may also be
    a dictionary with the keys `size` and `content`.
    """
    path = Path(path)
    normal = []
    for page in pages:
        if isinstance(page, dict):
            normal.append((tuple(page["size"]), page.get("content", "")))
        else:
            normal.append((tuple(page[0]), page[1] if len(page) > 1 else ""))

    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog = add(b"")  # 1, filled in below
    pages_obj = add(b"")  # 2, filled in below
    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    kids: list[int] = []
    for size, content in normal:
        stream = content.encode("ascii")
        content_obj = add(
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )
        width, height = size
        page_obj = add(
            b"<< /Type /Page /Parent "
            + str(pages_obj).encode()
            + b" 0 R /MediaBox [0 0 "
            + f"{width:g} {height:g}".encode()
            + b"] /Resources << /Font << /F1 "
            + str(font).encode()
            + b" 0 R >> >> /Contents "
            + str(content_obj).encode()
            + b" 0 R >>"
        )
        kids.append(page_obj)

    objects[catalog - 1] = b"<< /Type /Catalog /Pages " + str(pages_obj).encode() + b" 0 R >>"
    objects[pages_obj - 1] = (
        b"<< /Type /Pages /Kids ["
        + b" ".join(str(kid).encode() + b" 0 R" for kid in kids)
        + b"] /Count "
        + str(len(kids)).encode()
        + b" >>"
    )

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += str(number).encode() + b" 0 obj\n" + body + b"\nendobj\n"

    start = len(out)
    out += b"xref\n0 " + str(len(objects) + 1).encode() + b"\n"
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        b"trailer\n<< /Size "
        + str(len(objects) + 1).encode()
        + b" /Root "
        + str(catalog).encode()
        + b" 0 R >>\nstartxref\n"
        + str(start).encode()
        + b"\n%%EOF\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(out))
    return path
