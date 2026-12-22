"""Tests for the session: the host side of one job."""
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
import fakeprinter
import pages
from librejet import cli
from librejet.job import build_job
from librejet.lpw1 import lpw1
from librejet.raster import load_pbm
from librejet.session import Session, SessionError
from librejet.transport import LinkError, MemoryLink


def send(job, printer, **kwargs):
    """Send a job to a fake printer and return what the session ended with."""
    link = MemoryLink()
    printer.start(link)
    try:
        session = Session(link, timeout=kwargs.pop("timeout", 2.0), **kwargs)
        return session.run(job)
    finally:
        printer.stop()


def run_within(seconds: float, function, *args, **kwargs):
    """Run something in a thread, and fail when it takes too long.

    A host that waits for ever is a failure, not a test that never ends.
    """
    outcome: dict = {}

    def target():
        try:
            outcome["value"] = function(*args, **kwargs)
        except BaseException as error:  # noqa: BLE001 - it is raised again below
            outcome["error"] = error

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(seconds)
    if thread.is_alive():
        raise AssertionError(f"the session did not stop within {seconds} s")
    if "error" in outcome:
        raise outcome["error"]
    return outcome.get("value")


def wait_for(printer, name: str, timeout: float = 5.0) -> bool:
    """Wait until the printer has received a frame of that name."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if name in printer.names():
            return True
        time.sleep(0.001)
    return False


def golden(root, name: str) -> bytes:
    """The bytes of a recorded conversation in `protocol/golden/`."""
    path = Path(root) / "protocol" / "golden" / name
    lines = path.read_text().splitlines()
    return bytes.fromhex("".join(line[10:].replace(" ", "") for line in lines if line.strip()))


def golden_job(root, name: str) -> bytes:
    """The frames the host sends in a recorded conversation.

    A recording holds both sides: the frames the host sends are the ones
    the job is made of.
    """
    out = bytearray()
    for frame in lpw1.iter_frames(golden(root, name)):
        if frame.type in (
            lpw1.T_JOB_START,
            lpw1.T_PAGE,
            lpw1.T_SWATH,
            lpw1.T_JOB_END,
            lpw1.T_COMMIT,
        ):
            out += lpw1.encode(frame.type, frame.payload)
    return bytes(out)


WINDOW_JOB = fakeprinter.a_job(rows=8, swaths=40)


def test_a_job_of_more_than_one_window_completes():
    """The window is never exceeded, and the job still goes through."""
    swaths = lpw1.WINDOW_SWATHS + 1
    printer = fakeprinter.FakePrinter()
    result = send(fakeprinter.a_job(rows=8, swaths=swaths), printer)
    assert result.state == "done"
    assert printer.swaths == swaths
    assert printer.max_outstanding <= lpw1.WINDOW_SWATHS
    assert printer.names()[-2:] == ["JOB_END", "COMMIT"]


# -- the flow control window ------------------------------------------------


def test_the_window_is_never_exceeded_when_the_printer_acknowledges_every_swath():
    """The printer acknowledges every swath: one swath is outstanding."""
    printer = fakeprinter.FakePrinter(ack="swath")
    result = send(WINDOW_JOB, printer, timeout=2.0)
    assert result.state == "done"
    assert printer.swaths == 40
    assert printer.max_outstanding == 1


def test_the_window_is_never_exceeded_when_the_printer_acknowledges_every_sixteenth():
    """The printer acknowledges every window: the window is outstanding."""
    printer = fakeprinter.FakePrinter(ack="count", ack_every=lpw1.WINDOW_SWATHS)
    result = send(WINDOW_JOB, printer, timeout=2.0)
    assert result.state == "done"
    assert printer.swaths == 40
    assert printer.max_outstanding == lpw1.WINDOW_SWATHS


def test_the_host_stops_after_the_window_when_the_printer_never_acknowledges():
    """The host sends the window and then waits, and it does wait no more."""
    printer = fakeprinter.FakePrinter(ack="never")
    with pytest.raises(SessionError) as failure:
        run_within(20.0, send, WINDOW_JOB, printer, timeout=0.5)
    assert "DATA_ACK" in str(failure.value)
    assert printer.swaths == lpw1.WINDOW_SWATHS


def test_the_host_waits_for_the_acknowledgement_while_the_printer_talks():
    """The printer keeps talking and acknowledges late: the job goes on."""
    printer = fakeprinter.FakePrinter(ack="pause", state_interval=0.05)
    result = send(WINDOW_JOB, printer, timeout=5.0)
    assert result.state == "done"
    assert printer.swaths == 40
    assert printer.max_outstanding == lpw1.WINDOW_SWATHS


def test_the_host_stops_when_the_printer_talks_and_never_acknowledges():
    """Frames that arrive while the host waits do not make it wait for ever."""
    printer = fakeprinter.FakePrinter(ack="never", state_interval=0.05)
    with pytest.raises(SessionError) as failure:
        run_within(20.0, send, WINDOW_JOB, printer, timeout=0.5)
    assert "DATA_ACK" in str(failure.value)
    assert printer.swaths == lpw1.WINDOW_SWATHS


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


def test_the_host_cancels_the_job_after_an_error_that_aborts_it():
    """The host tells the printer to stop, the way the golden vector shows."""
    printer = fakeprinter.FakePrinter(error_code=lpw1.E_JAM, error_at="JOB_START")
    link = MemoryLink()
    printer.start(link)
    try:
        session = Session(link, timeout=2.0)
        with pytest.raises(SessionError) as failure:
            session.run(fakeprinter.a_job())
        assert failure.value.code == lpw1.E_JAM
        assert wait_for(printer, "CANCEL")
    finally:
        printer.stop()


def test_the_host_cancels_the_job_when_it_gives_up_on_a_timeout():
    """A job the host gives up on is cancelled, best effort."""
    printer = fakeprinter.FakePrinter(ack="never")
    link = MemoryLink()
    printer.start(link)
    try:
        session = Session(link, timeout=0.5)
        with pytest.raises(SessionError):
            session.run(WINDOW_JOB)
        assert wait_for(printer, "CANCEL")
    finally:
        printer.stop()


def test_the_host_cancels_the_job_when_a_checksum_is_wrong():
    """A stream that cannot be trusted stops the job, and the printer too."""
    printer = fakeprinter.FakePrinter(corrupt_crc="DATA_ACK")
    link = MemoryLink()
    printer.start(link)
    try:
        session = Session(link, timeout=2.0)
        with pytest.raises(SessionError) as failure:
            session.run(WINDOW_JOB)
        assert failure.value.code == lpw1.E_CRC
        assert wait_for(printer, "CANCEL")
    finally:
        printer.stop()


def test_the_message_says_both_when_the_job_and_the_cancel_fail():
    """When the CANCEL cannot go out either, the message says both."""

    class Unplugged(MemoryLink):
        """A link whose printer was unplugged while the job was on its way."""

        def __init__(self):
            super().__init__()
            self.sends = 0

        def send(self, data: bytes) -> None:
            self.sends += 1
            if self.sends > 2:
                raise LinkError("the device is gone")
            super().send(data)

    printer = fakeprinter.FakePrinter()
    link = Unplugged()
    printer.start(link)
    try:
        session = Session(link, timeout=2.0)
        with pytest.raises(SessionError) as failure:
            session.run(fakeprinter.a_job())
        message = str(failure.value)
        assert "the device is gone" in message
        assert "CANCEL" in message
    finally:
        printer.stop()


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


def test_a_cancel_before_the_job_starts_sends_no_cancel_frame():
    """A printer that never heard of the job has nothing to cancel."""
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
    assert printer.names() == ["HELLO"]


def test_a_job_with_two_sides_of_a_page_is_sent(root, cmyk):
    """A PAGE header announces each side of a page, the document says."""
    job = golden_job(root, "job_cmyk_duplex.hex")
    printer = fakeprinter.FakePrinter(fakeprinter.capabilities_for(cmyk, duplex=True))
    result = send(job, printer, timeout=5.0)
    assert result.state == "done"
    assert printer.names().count("PAGE") == 2
    assert printer.names().count("SWATH") == 4
    assert printer.names()[-2:] == ["JOB_END", "COMMIT"]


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
    printer = fakeprinter.FakePrinter(corrupt_crc="HELLO")
    with pytest.raises(SessionError) as failure:
        send(fakeprinter.a_job(), printer)
    assert failure.value.code == lpw1.E_CRC


def test_bytes_that_were_skipped_are_a_warning_and_the_job_goes_on():
    """Bytes before the next magic are a warning, not the end of the job."""
    printer = fakeprinter.FakePrinter(noise=3)
    result = send(fakeprinter.a_job(), printer)
    assert result.state == "done"
    assert result.warnings
    assert "skipped" in result.warnings[0]


def test_the_timeout_names_the_errors_the_printer_reported():
    """An error that does not abort the job is not lost in the timeout."""
    printer = fakeprinter.FakePrinter(error_code=lpw1.E_BUSY, error_at="COMMIT")
    with pytest.raises(SessionError) as failure:
        send(fakeprinter.a_job(), printer, timeout=0.5)
    assert "BUSY" in str(failure.value)


def test_the_progress_and_the_state_of_the_printer_are_kept():
    printer = fakeprinter.FakePrinter()
    result = send(fakeprinter.a_job(rows=8, swaths=2), printer)
    assert result.progress is not None
    assert result.progress["rows_done"] == 16
    assert result.progress["rows_total"] == 16
    assert result.printer_state is not None
    assert result.printer_state["state"] == lpw1.S_IDLE


def test_the_state_the_printer_already_sent_ends_the_wait():
    """The answer to the COMMIT may be waiting before the host asks for it.

    The host takes what the printer sends while it sends the job, so the
    state that answers the COMMIT can arrive before the host waits for it.
    The job is printed then, and the host must not wait for a second answer.
    """

    class Eager(MemoryLink):
        """A link whose printer answers at once, inside the send."""

        def send(self, data: bytes) -> None:
            super().send(data)
            if data == lpw1.encode(lpw1.T_HELLO):
                self.deliver(
                    lpw1.encode(
                        lpw1.T_HELLO,
                        lpw1.encode_hello(fakeprinter.default_capabilities()),
                    )
                )
            if data == lpw1.encode(lpw1.T_COMMIT, lpw1.encode_body(lpw1.T_COMMIT, job_id=1)):
                self.deliver(
                    lpw1.encode(
                        lpw1.T_STATE,
                        lpw1.encode_body(
                            lpw1.T_STATE,
                            state=lpw1.S_IDLE,
                            tray=1,
                            committed=1,
                            job_id=1,
                            pages_completed=1,
                        ),
                    )
                )

    link = Eager()
    session = Session(link, timeout=2.0)
    result = session.run(fakeprinter.a_job(rows=8, swaths=2))
    assert result.state == "done"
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


def test_the_status_command_says_the_state_the_printer_already_sent(
    tmp_path, monkeypatch, mono, capsys
):
    """A printer that says its state before it answers the probe."""
    printer = fakeprinter.FakePrinter(fakeprinter.capabilities_for(mono), state_first=True)
    link = MemoryLink()
    printer.start(link)
    monkeypatch.setattr(cli, "open_link", lambda args: link)
    try:
        done = cli.main(["status"])
    finally:
        printer.stop()
    assert done == 0
    assert "state printing" in capsys.readouterr().out
