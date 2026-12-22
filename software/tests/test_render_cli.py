"""Tests for the `render` and `render-print` commands.

The tests that need Ghostscript are skipped when it is not installed; the
reason is printed with the skip.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import pdfpages
from librejet import render_cli
from librejet.lpw1 import lpw1
from librejet.render import separate_page, shift

GS = shutil.which("gs")
needs_gs = pytest.mark.skipif(GS is None, reason="ghostscript not available")

# The rectangle of the test pages: one inch from the top left corner.
RECT = (72.0, 72.0, 100.0, 100.0)


def a4(content: str, path: Path) -> Path:
    """A PDF with one A4 page."""
    return pdfpages.write_pdf(path, [(pdfpages.A4_PT, content)])


def planes_of(job: bytes, width: int, plane_count: int) -> list[list[bytes]]:
    """The planes of a job, as the packed rows of every plane.

    The frames are decoded with the reference codec of `protocol/lpw1.py`,
    so the host and the printer cannot drift apart.
    """
    rows: list[list[bytes]] = [[] for _ in range(plane_count)]
    row_bytes = lpw1.row_bytes(width)
    for frame in lpw1.iter_frames(job):
        if frame.type != lpw1.T_SWATH:
            continue
        body = lpw1.decode_body(frame.type, frame.payload)
        data = body["data"]
        for index in range(body["rows"]):
            base = index * plane_count * row_bytes
            for plane in range(plane_count):
                rows[plane].append(
                    data[base + plane * row_bytes : base + (plane + 1) * row_bytes]
                )
    return rows


@needs_gs
def test_render_writes_the_pages(tmp_path, capsys):
    """`render` writes one file per page."""
    path = a4(pdfpages.rectangle(*RECT), tmp_path / "a4.pdf")
    status = render_cli.main(["render", str(path), "--out-dir", str(tmp_path / "out")])
    assert status == 0
    assert sorted(file.name for file in (tmp_path / "out").iterdir()) == ["page-001.pbm"]


@needs_gs
def test_render_cmyk_writes_the_four_planes(tmp_path, capsys):
    """`render --cmyk` writes the four colour planes of every page."""
    path = a4(pdfpages.rectangle(*RECT, pdfpages.CYAN), tmp_path / "a4.pdf")
    status = render_cli.main(
        [
            "render",
            str(path),
            "--out-dir",
            str(tmp_path / "out"),
            "--cmyk",
            "--no-black-generation",
        ]
    )
    assert status == 0
    assert sorted(file.name for file in (tmp_path / "out").iterdir()) == [
        "page-001-C.pbm",
        "page-001-K.pbm",
        "page-001-M.pbm",
        "page-001-Y.pbm",
    ]


@needs_gs
def test_render_print_writes_the_job_of_the_page(tmp_path, capsys):
    """`render-print` writes a job that the reference decoder reads back."""
    path = a4(pdfpages.rectangle(*RECT), tmp_path / "a4.pdf")
    job = tmp_path / "job.lpw"
    status = render_cli.main(
        [
            "render-print",
            str(path),
            "--profile",
            "librejet-a4-mono",
            "--out",
            str(job),
        ]
    )
    assert status == 0
    frames = list(lpw1.iter_frames(job.read_bytes()))
    names = [frame.name for frame in frames]
    assert names[0] == "JOB_START"
    assert names[1] == "PAGE"
    assert names[-2:] == ["JOB_END", "COMMIT"]


@needs_gs
def test_the_job_holds_the_shifted_planes_bit_for_bit(tmp_path, capsys):
    """The job decodes to the planes, shifted as the registration says.

    This is the round trip of the lane: a page is rendered, separated,
    shifted into registration and framed, and the frames hold exactly the
    planes that went in.
    """
    path = a4(
        pdfpages.rectangle(*RECT, pdfpages.CYAN)
        + pdfpages.rectangle(300, 72, 100, 100, pdfpages.MAGENTA)
        + pdfpages.rectangle(72, 300, 100, 100, pdfpages.BLACK),
        tmp_path / "a4.pdf",
    )
    shifts = {"C": (2, 0), "M": (-1, 0), "Y": (0, 0), "K": (0, 1)}
    registration = ",".join(f"{ink}={dx} {dy}" for ink, (dx, dy) in shifts.items())
    job = tmp_path / "job.lpw"
    status = render_cli.main(
        [
            "render-print",
            str(path),
            "--profile",
            "librejet-a4-cmyk",
            "--out",
            str(job),
            "--registration",
            registration,
            "--no-black-generation",
        ]
    )
    assert status == 0

    expected = separate_page(path, 600, 1, black_generation=False)
    order = lpw1.PLANE_SETS[lpw1.PLANE_SET_CMYK]
    rows = planes_of(job.read_bytes(), 4961, len(order))
    for index, ink in enumerate(order):
        want = list(shift(expected[ink], *shifts[ink]).rows)
        assert rows[index] == want, f"the {ink} plane is not the shifted plane"


@needs_gs
def test_a_file_with_two_pages_gives_two_jobs(tmp_path, capsys):
    """Every page of the file gets its own job, and they are in order."""
    path = pdfpages.write_pdf(
        tmp_path / "two.pdf",
        [
            (pdfpages.A4_PT, pdfpages.rectangle(*RECT)),
            (pdfpages.A4_PT, pdfpages.rectangle(72, 600, 100, 100)),
        ],
    )
    job = tmp_path / "job.lpw"
    status = render_cli.main(
        [
            "render-print",
            str(path),
            "--profile",
            "librejet-a4-mono",
            "--out",
            str(job),
        ]
    )
    assert status == 0
    frames = list(lpw1.iter_frames(job.read_bytes()))
    pages = [
        lpw1.decode_body(frame.type, frame.payload)
        for frame in frames
        if frame.type == lpw1.T_PAGE
    ]
    assert [page["page_no"] for page in pages] == [1, 2]


@needs_gs
def test_the_registration_is_zero_without_the_option(tmp_path, capsys):
    """Without a registration no plane is shifted, and the command says so."""
    path = a4(pdfpages.rectangle(*RECT), tmp_path / "a4.pdf")
    status = render_cli.main(
        [
            "render-print",
            str(path),
            "--profile",
            "librejet-a4-mono",
            "--dry-run",
        ]
    )
    assert status == 0
    said = capsys.readouterr().out
    assert "registration:" in said
    assert "C=0,0 M=0,0 Y=0,0 K=0,0" in said


@needs_gs
def test_the_registration_is_said_when_it_is_given(tmp_path, capsys):
    """The command line says how every plane is shifted."""
    path = a4(pdfpages.rectangle(*RECT), tmp_path / "a4.pdf")
    status = render_cli.main(
        [
            "render-print",
            str(path),
            "--profile",
            "librejet-a4-cmyk",
            "--dry-run",
            "--registration",
            "C=+2,M=-1,Y=0,K=0",
            "--no-black-generation",
        ]
    )
    assert status == 0
    said = capsys.readouterr().out
    assert "C=2,0 M=-1,0 Y=0,0 K=0,0" in said


@needs_gs
def test_a_letter_file_is_refused_for_an_a4_profile(tmp_path, capsys):
    """A page of another size is refused, and the message names both sizes."""
    path = pdfpages.write_pdf(
        tmp_path / "letter.pdf", [(pdfpages.LETTER_PT, pdfpages.rectangle(*RECT))]
    )
    status = render_cli.main(
        [
            "render-print",
            str(path),
            "--profile",
            "librejet-a4-mono",
            "--dry-run",
        ]
    )
    assert status == 1
    said = capsys.readouterr().err
    assert "5100x6600" in said
    assert "4961x7016" in said


@needs_gs
def test_a_broken_file_is_refused(tmp_path, capsys):
    """A file that cannot be rendered is an error, not a crash."""
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"this is not a PDF at all\n")
    status = render_cli.main(["render", str(path), "--out-dir", str(tmp_path / "out")])
    assert status == 1
    assert "librejet:" in capsys.readouterr().err


# ---- the black generation ----------------------------------------------------


@needs_gs
def test_the_command_says_how_the_page_was_separated(tmp_path, capsys):
    """The command says which way the page was separated."""
    path = a4(pdfpages.rectangle(72, 600, 100, 100, pdfpages.BLACK), tmp_path / "a4.pdf")
    status = render_cli.main(
        ["render", str(path), "--out-dir", str(tmp_path / "out"), "--cmyk", "--dpi", "100"]
    )
    assert status == 0
    assert "black generation: on" in capsys.readouterr().out


@needs_gs
def test_the_command_says_when_the_black_generation_is_off(tmp_path, capsys):
    """The command says so when the black generation is turned off."""
    path = a4(pdfpages.rectangle(72, 600, 100, 100, pdfpages.BLACK), tmp_path / "a4.pdf")
    status = render_cli.main(
        [
            "render",
            str(path),
            "--out-dir",
            str(tmp_path / "out"),
            "--cmyk",
            "--dpi",
            "100",
            "--no-black-generation",
        ]
    )
    assert status == 0
    assert "black generation: off" in capsys.readouterr().out


@needs_gs
def test_render_print_says_how_the_page_was_separated(tmp_path, capsys):
    """The `render-print` command says so as well."""
    path = a4(pdfpages.rectangle(72, 600, 100, 100, pdfpages.BLACK), tmp_path / "a4.pdf")
    status = render_cli.main(
        [
            "render-print",
            str(path),
            "--profile",
            "librejet-a4-cmyk",
            "--dry-run",
            "--no-black-generation",
        ]
    )
    assert status == 0
    assert "black generation: off" in capsys.readouterr().out


@needs_gs
def test_the_black_generation_is_on_by_default(tmp_path):
    """The option is on by default, and `--no-black-generation` turns it off.

    The black of an RGB page is the black ink alone with the rule, and a
    rich black without it.
    """
    path = a4(pdfpages.rectangle(72, 600, 100, 100, pdfpages.BLACK), tmp_path / "a4.pdf")
    render_cli.main(
        ["render", str(path), "--out-dir", str(tmp_path / "on"), "--cmyk", "--dpi", "100"]
    )
    render_cli.main(
        [
            "render",
            str(path),
            "--out-dir",
            str(tmp_path / "off"),
            "--cmyk",
            "--dpi",
            "100",
            "--no-black-generation",
        ]
    )
    on = (tmp_path / "on" / "page-001-C.pbm").read_bytes()
    off = (tmp_path / "off" / "page-001-C.pbm").read_bytes()
    # with the rule the black of the page is in the black plane alone, so the
    # cyan plane holds no ink at all; without it the black is a rich black.
    assert on.split(b"\n", 2)[2] == bytes(len(on.split(b"\n", 2)[2]))
    assert off.split(b"\n", 2)[2] != bytes(len(off.split(b"\n", 2)[2]))


def test_a_registration_of_an_unknown_ink_is_refused():
    """A registration names the inks of the machine."""
    with pytest.raises(SystemExit):
        render_cli.main(["render-print", "a.pdf", "--registration", "X=+2"])


def test_a_registration_without_a_shift_is_refused():
    """A registration is an ink and a shift."""
    with pytest.raises(SystemExit):
        render_cli.main(["render-print", "a.pdf", "--registration", "C"])


def test_a_registration_holds_the_shifts():
    """A registration is read into the shift of every ink."""
    shifts = render_cli._registration("C=+2,M=-1,Y=0,K=0")
    assert shifts == {"C": (2, 0), "M": (-1, 0), "Y": (0, 0), "K": (0, 0)}
    assert render_cli._registration("C=+2 -1") == {"C": (2, -1)}
