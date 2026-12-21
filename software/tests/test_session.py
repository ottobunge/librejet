"""Tests for the session: the host side of one job."""
from __future__ import annotations

import time

import pytest
import fakeprinter
import pages
from librejet import cli
from librejet.job import build_job
from librejet.lpw1 import lpw1
from librejet.raster import load_pbm
from librejet.session import Session, SessionError
from librejet.transport import MemoryLink


def send(job, printer, **kwargs):
    """Send a job to a fake printer and return what the session ended with."""
    link = MemoryLink()
    printer.start(link)
    try:
        session = Session(link, timeout=kwargs.pop("timeout", 2.0), **kwargs)
        return session.run(job)
    finally:
        printer.stop()


def test_a_job_of_more_than_one_window_completes():
    """The window is never exceeded, and the job still goes through."""
    swaths = lpw1.WINDOW_SWATHS + 1
    printer = fakeprinter.FakePrinter()
    result = send(fakeprinter.a_job(rows=8, swaths=swaths), printer)
    assert result.state == "done"
    assert printer.swaths == swaths
    assert printer.max_outstanding <= lpw1.WINDOW_SWATHS
    assert printer.names()[-2:] == ["JOB_END", "COMMIT"]


def test_the_job_is_sent_in_the_order_the_frames_are_in():
    printer = fakeprinter.FakePrinter()
    send(fakeprinter.a_job(rows=8, swaths=3), printer)
    assert printer.names() == [
        "HELLO",
        "JOB_START",
        "PAGE",
        "SWATH",
        "SWATH",
        "SWATH",
        "JOB_END",
        "COMMIT",
    ]


def test_the_printer_is_asked_what_it_is_before_the_job_starts():
    printer = fakeprinter.FakePrinter()
    send(fakeprinter.a_job(), printer)
    assert printer.names()[0] == "HELLO"


def test_a_printer_that_cannot_print_the_job_is_refused_before_the_first_job_frame():
    """A page the printer does not have is refused before anything is sent."""
    capabilities = fakeprinter.default_capabilities()
    capabilities["page"] = {"width_px": 32, "height_px": 256}
    printer = fakeprinter.FakePrinter(capabilities)
    with pytest.raises(SessionError) as failure:
        send(fakeprinter.a_job(width=64, rows=8, swaths=2), printer)
    assert failure.value.frame == "PAGE"
    assert printer.names() == ["HELLO"]


def test_a_swath_the_printer_cannot_print_is_refused_before_the_first_job_frame():
    """A swath taller than the printer's pass is refused before anything is sent."""
    capabilities = fakeprinter.default_capabilities()
    capabilities["swath"] = {"kind": "raster", "rows": 4}
    printer = fakeprinter.FakePrinter(capabilities)
    with pytest.raises(SessionError) as failure:
        send(fakeprinter.a_job(width=64, rows=8, swaths=2), printer)
    assert "swath" in str(failure.value)
    assert printer.names() == ["HELLO"]


@pytest.mark.parametrize("code", sorted(lpw1.JOB_ABORTING_ERRORS))
def test_an_error_that_aborts_the_job_stops_the_session(code):
    printer = fakeprinter.FakePrinter(error_code=code, error_at="JOB_START")
    with pytest.raises(SessionError) as failure:
        send(fakeprinter.a_job(), printer)
    assert failure.value.code == code
    assert lpw1.ERROR_NAMES[code] in str(failure.value)


def test_an_error_that_does_not_abort_the_job_is_kept():
    printer = fakeprinter.FakePrinter(error_code=lpw1.E_BUSY, error_at="JOB_START")
    result = send(fakeprinter.a_job(), printer)
    assert result.state == "done"
    assert [error["code"] for error in result.errors] == [lpw1.E_BUSY]


def test_a_cancel_stops_the_job():
    """The session stops as soon as it is asked to, and tells the printer."""
    printer = fakeprinter.FakePrinter()
    link = MemoryLink()
    printer.start(link)
    try:
        session = Session(link, timeout=2.0)

        def cancel_check() -> bool:
            if session.frames_sent < 3:
                return False  # no swath has gone out yet
            deadline = time.monotonic() + 2.0
            while printer.swaths < 1 and time.monotonic() < deadline:
                time.sleep(0.001)
            return printer.swaths >= 1

        session.cancel_check = cancel_check
        result = session.run(fakeprinter.a_job(rows=8, swaths=4))
    finally:
        printer.stop()
    assert result.state == "cancelled"
    assert printer.names().count("SWATH") == 1
    assert "CANCEL" in printer.names()
    assert "COMMIT" not in printer.names()


def test_a_cancel_before_the_job_starts_sends_the_cancel_frame():
    printer = fakeprinter.FakePrinter()
    link = MemoryLink()
    printer.start(link)
    try:
        session = Session(link, timeout=2.0)
        session.cancel()
        result = session.run(fakeprinter.a_job())
    finally:
        printer.stop()
    assert result.state == "cancelled"
    assert printer.names() == ["HELLO", "CANCEL"]


def test_a_printer_that_says_nothing_times_out():
    printer = fakeprinter.FakePrinter(silent=True)
    with pytest.raises(SessionError) as failure:
        send(fakeprinter.a_job(), printer, timeout=0.2)
    assert "HELLO" in str(failure.value)


def test_a_printer_that_stops_in_the_middle_times_out():
    """The printer answers the probe and then falls silent."""
    printer = fakeprinter.FakePrinter(stop_after="JOB_START")
    with pytest.raises(SessionError) as failure:
        send(fakeprinter.a_job(), printer, timeout=0.2)
    assert "STATE" in str(failure.value)


def test_a_frame_with_a_wrong_checksum_stops_the_session():
    printer = fakeprinter.FakePrinter(corrupt_crc=True)
    with pytest.raises(SessionError) as failure:
        send(fakeprinter.a_job(), printer)
    assert failure.value.code == lpw1.E_CRC


def test_the_progress_and_the_state_of_the_printer_are_kept():
    printer = fakeprinter.FakePrinter()
    result = send(fakeprinter.a_job(rows=8, swaths=2), printer)
    assert result.progress is not None
    assert result.progress["rows_done"] == 16
    assert result.progress["rows_total"] == 16
    assert result.printer_state is not None
    assert result.printer_state["state"] == lpw1.S_IDLE


# -- the command line --------------------------------------------------------


@pytest.fixture(scope="module")
def mono_job(mono, tmp_path_factory):
    """A job for the mono machine, as the `print` command writes it."""
    directory = tmp_path_factory.mktemp("job")
    page = pages.blank_page(
        directory / "page.pbm", mono.page_width_px, mono.page_height_px, ink_rows=(5,)
    )
    job = build_job(mono, {"K": load_pbm(page)})
    path = directory / "job.lpw"
    path.write_bytes(job.stream())
    return path


def test_the_send_command_sends_the_job(tmp_path, monkeypatch, mono, mono_job, capsys):
    printer = fakeprinter.FakePrinter(fakeprinter.capabilities_for(mono))
    link = MemoryLink()
    printer.start(link)
    monkeypatch.setattr(cli, "open_link", lambda args: link)
    try:
        done = cli.main(["send", str(mono_job), "--profile", "librejet-a4-mono"])
    finally:
        printer.stop()
    assert done == 0
    assert printer.names()[:3] == ["HELLO", "JOB_START", "PAGE"]
    assert printer.names()[-2:] == ["JOB_END", "COMMIT"]
    assert printer.swaths == 24
    assert "done" in capsys.readouterr().out


def test_the_send_command_says_so_when_the_printer_refuses_the_job(
    tmp_path, monkeypatch, mono, mono_job, capsys
):
    capabilities = fakeprinter.capabilities_for(mono)
    capabilities["page"] = {"width_px": 100, "height_px": 100}
    printer = fakeprinter.FakePrinter(capabilities)
    link = MemoryLink()
    printer.start(link)
    monkeypatch.setattr(cli, "open_link", lambda args: link)
    try:
        done = cli.main(["send", str(mono_job), "--profile", "librejet-a4-mono"])
    finally:
        printer.stop()
    assert done == 1
    assert "librejet: " in capsys.readouterr().err
    assert printer.names() == ["HELLO"]


def test_the_status_command_says_what_the_printer_is(tmp_path, monkeypatch, mono, capsys):
    printer = fakeprinter.FakePrinter(fakeprinter.capabilities_for(mono))
    link = MemoryLink()
    printer.start(link)
    monkeypatch.setattr(cli, "open_link", lambda args: link)
    try:
        done = cli.main(["status"])
    finally:
        printer.stop()
    assert done == 0
    out = capsys.readouterr().out
    assert "librejet-a4-mono" in out
    assert "4961x7016" in out
