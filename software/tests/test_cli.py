"""Tests for the command line, end to end."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pdfpages
import pages
import pytest
from librejet.lpw1 import lpw1

SRC = Path(__file__).resolve().parent.parent / "src"

needs_gs = pytest.mark.skipif(shutil.which("gs") is None, reason="ghostscript not available")

# The rectangle of the test pages: one inch from the top left corner.
RECT = (72.0, 72.0, 100.0, 100.0)


def run(*args: str) -> subprocess.CompletedProcess:
    """Run `python3 -m librejet` in this checkout."""
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    return subprocess.run(
        [sys.executable, "-m", "librejet", *args], capture_output=True, text=True, env=env
    )


def test_the_command_line_writes_a_job(tmp_path):
    page = pages.blank_page(tmp_path / "page.pbm", 4961, 7016, ink_rows=(5,))
    out = tmp_path / "job.lpw"
    done = run("print", str(page), "--profile", "librejet-a4-mono", "--out", str(out))
    assert done.returncode == 0, done.stderr
    frames = list(lpw1.iter_frames(out.read_bytes()))
    names = [frame.name for frame in frames]
    assert names[0] == "JOB_START" and names[1] == "PAGE"
    assert names[-2:] == ["JOB_END", "COMMIT"]
    assert names.count("SWATH") == 24
    body = lpw1.decode_body(lpw1.T_PAGE, frames[1].payload)
    assert (body["width_px"], body["height_px"]) == (4961, 7016)
    assert body["plane_count"] == 1


def test_the_dry_run_prints_the_frames_and_writes_nothing(tmp_path):
    page = pages.blank_page(tmp_path / "page.pbm", 4961, 7016)
    out = tmp_path / "job.lpw"
    done = run("print", str(page), "--profile", "librejet-a4-mono", "--out", str(out), "--dry-run")
    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    assert lines[0].startswith("JOB_START ")
    assert lines[1].startswith("PAGE ")
    assert lines[-2].startswith("JOB_END ")
    assert lines[-1].startswith("COMMIT ")
    assert sum(1 for line in lines if line.startswith("SWATH ")) == 24
    assert not out.exists()


def test_the_command_line_writes_a_cmyk_job(tmp_path):
    paths = [pages.blank_page(tmp_path / f"{ink}.pbm", 4961, 7016) for ink in ("C", "M", "Y", "K")]
    out = tmp_path / "job.lpw"
    done = run(
        "print",
        str(paths[0]),
        "--cmyk",
        *(str(path) for path in paths),
        "--profile",
        "librejet-a4-cmyk",
        "--out",
        str(out),
    )
    assert done.returncode == 0, done.stderr
    frames = list(lpw1.iter_frames(out.read_bytes()))
    body = lpw1.decode_body(lpw1.T_PAGE, frames[1].payload)
    assert body["plane_set"] == lpw1.PLANE_SET_CMYK
    assert body["plane_count"] == 4


def test_the_command_line_writes_a_cmyk_job_without_a_positional_page(tmp_path):
    """The colour form of the brief: `--cmyk C M Y K` alone names the four planes."""
    paths = [pages.blank_page(tmp_path / f"{ink}.pbm", 4961, 7016) for ink in ("C", "M", "Y", "K")]
    out = tmp_path / "job.lpw"
    done = run(
        "print",
        "--cmyk",
        *(str(path) for path in paths),
        "--profile",
        "librejet-a4-cmyk",
        "--out",
        str(out),
    )
    assert done.returncode == 0, done.stderr
    frames = list(lpw1.iter_frames(out.read_bytes()))
    body = lpw1.decode_body(lpw1.T_PAGE, frames[1].payload)
    assert body["plane_set"] == lpw1.PLANE_SET_CMYK
    assert body["plane_count"] == 4


def test_the_command_line_reads_a_pgm_page(tmp_path):
    """The page may be a binary PGM (P5) as well as a binary PBM (P4)."""
    path = tmp_path / "page.pgm"
    path.write_bytes(b"P5\n4961 7016\n255\n" + b"\x00" * (4961 * 7016))
    out = tmp_path / "job.lpw"
    done = run("print", str(path), "--profile", "librejet-a4-mono", "--out", str(out))
    assert done.returncode == 0, done.stderr
    frames = list(lpw1.iter_frames(out.read_bytes()))
    body = lpw1.decode_body(lpw1.T_PAGE, frames[1].payload)
    assert (body["width_px"], body["height_px"]) == (4961, 7016)


def test_the_command_line_needs_a_page_or_the_four_planes(tmp_path):
    done = run("print", "--profile", "librejet-a4-mono", "--dry-run")
    assert done.returncode != 0
    assert "page" in done.stderr


def test_the_command_line_says_so_when_it_cannot_write_the_job(tmp_path):
    page = pages.blank_page(tmp_path / "page.pbm", 4961, 7016)
    done = run(
        "print",
        str(page),
        "--profile",
        "librejet-a4-mono",
        "--out",
        str(tmp_path / "no-such-dir" / "job.lpw"),
    )
    assert done.returncode == 1
    assert done.stderr.startswith("librejet: ")
    assert "Traceback" not in done.stderr


def test_the_command_line_refuses_a_page_of_the_wrong_size(tmp_path):
    page = pages.blank_page(tmp_path / "page.pbm", 100, 100)
    done = run("print", str(page), "--profile", "librejet-a4-mono", "--dry-run")
    assert done.returncode == 1
    assert "4961x7016" in done.stderr


def test_the_command_line_refuses_a_file_that_is_not_a_raster(tmp_path):
    path = tmp_path / "page.pbm"
    path.write_bytes(b"not a raster at all")
    done = run("print", str(path), "--profile", "librejet-a4-mono", "--dry-run")
    assert done.returncode == 1
    assert "P4" in done.stderr


def test_the_command_line_refuses_a_tray_the_machine_has_not(tmp_path):
    page = pages.blank_page(tmp_path / "page.pbm", 4961, 7016)
    done = run("print", str(page), "--profile", "librejet-a4-mono", "--tray", "5", "--dry-run")
    assert done.returncode == 1
    assert done.stderr.startswith("librejet: ")
    assert "Traceback" not in done.stderr


def test_the_command_line_refuses_a_job_id_outside_the_protocol_range(tmp_path):
    page = pages.blank_page(tmp_path / "page.pbm", 4961, 7016)
    done = run("print", str(page), "--profile", "librejet-a4-mono", "--job-id", "-1", "--dry-run")
    assert done.returncode == 1
    assert done.stderr.startswith("librejet: ")
    assert "Traceback" not in done.stderr


def test_the_render_commands_are_on_the_command_line():
    """`librejet --help` names `render` and `render-print`, and each has its own help."""
    done = run("--help")
    assert done.returncode == 0, done.stderr
    assert "render-print" in done.stdout and "write the pages of a PDF" in done.stdout
    done = run("render", "--help")
    assert done.returncode == 0, done.stderr
    assert "--out-dir" in done.stdout and "--cmyk" in done.stdout
    done = run("render-print", "--help")
    assert done.returncode == 0, done.stderr
    assert "--registration" in done.stdout


@needs_gs
def test_render_print_runs_from_the_command_line(tmp_path):
    """A PDF goes in and a job the reference codec reads comes out, all through `librejet`."""
    path = pdfpages.write_pdf(
        tmp_path / "a4.pdf", [(pdfpages.A4_PT, pdfpages.rectangle(*RECT))]
    )
    out = tmp_path / "job.lpw"
    done = run("render-print", str(path), "--profile", "librejet-a4-mono", "--out", str(out))
    assert done.returncode == 0, done.stderr
    names = [frame.name for frame in lpw1.iter_frames(out.read_bytes())]
    assert names[0] == "JOB_START" and names[-2:] == ["JOB_END", "COMMIT"]
    assert "Traceback" not in done.stderr
