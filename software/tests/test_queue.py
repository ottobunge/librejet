"""Tests for the print queue: a directory of waiting jobs."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest
import fakeprinter
import pages
from librejet import cli
from librejet.job import build_job
from librejet.lpw1 import lpw1
from librejet.queue import Queue, QueueError
from librejet.raster import load_pbm
from librejet.transport import LinkError, MemoryLink


@pytest.fixture(scope="module")
def mono_job(mono, tmp_path_factory):
    """A job for the mono machine, as the `print` command writes it."""
    directory = tmp_path_factory.mktemp("job")
    page = pages.blank_page(directory / "page.pbm", mono.page_width_px, mono.page_height_px)
    job = build_job(mono, {"K": load_pbm(page)})
    path = directory / "job.lpw"
    path.write_bytes(job.stream())
    return path


def test_a_job_waits_in_the_queue(tmp_path, mono_job):
    queue = Queue(tmp_path / "queue")
    record = queue.add(mono_job, "librejet-a4-mono")
    assert record.state == "waiting"
    assert record.id == 1
    assert record.profile == "librejet-a4-mono"
    assert record.source == str(mono_job)
    assert queue.records() == [record]
    assert queue.next_waiting() == record


def test_the_ids_are_never_repeated(tmp_path, mono_job):
    """A queue that is opened again does not hand out an id that was used."""
    directory = tmp_path / "queue"
    first = Queue(directory).add(mono_job, "librejet-a4-mono")
    again = Queue(directory)
    second = again.add(mono_job, "librejet-a4-mono")
    assert second.id == first.id + 1
    assert len({record.id for record in again.records()}) == 2


def test_the_ids_are_never_repeated_when_the_last_id_is_gone(tmp_path, mono_job):
    """The ids of the records are enough to know which ids were used."""
    directory = tmp_path / "queue"
    first = Queue(directory).add(mono_job, "librejet-a4-mono")
    (directory / "last-id").unlink()
    second = Queue(directory).add(mono_job, "librejet-a4-mono")
    assert second.id == first.id + 1


def test_the_next_id_is_one_more_than_the_highest_one_in_use(tmp_path, mono_job):
    """A `last-id` that is behind the records does not repeat an id."""
    directory = tmp_path / "queue"
    first = Queue(directory).add(mono_job, "librejet-a4-mono")
    (directory / "last-id").write_text("1\n")
    second = Queue(directory).add(mono_job, "librejet-a4-mono")
    assert second.id == first.id + 1


def test_a_queue_that_cannot_tell_its_ids_refuses_to_add(tmp_path, mono_job):
    """A `last-id` that cannot be read is an error the operator has to see."""
    directory = tmp_path / "queue"
    queue = Queue(directory)
    queue.add(mono_job, "librejet-a4-mono")
    (directory / "last-id").write_text("not a number")
    with pytest.raises(QueueError) as failure:
        Queue(directory).add(mono_job, "librejet-a4-mono")
    assert "last-id" in str(failure.value)


def test_a_record_of_another_version_is_refused(tmp_path, mono_job):
    directory = tmp_path / "queue"
    queue = Queue(directory)
    record = queue.add(mono_job, "librejet-a4-mono")
    path = directory / f"{record.id}.json"
    data = json.loads(path.read_text())
    data["version"] = 99
    path.write_text(json.dumps(data))
    with pytest.raises(QueueError):
        queue.records()


def test_a_record_with_an_unknown_state_is_refused(tmp_path, mono_job):
    directory = tmp_path / "queue"
    queue = Queue(directory)
    record = queue.add(mono_job, "librejet-a4-mono")
    path = directory / f"{record.id}.json"
    data = json.loads(path.read_text())
    data["state"] = "queued"
    path.write_text(json.dumps(data))
    with pytest.raises(QueueError):
        queue.records()


def test_a_record_that_cannot_be_written_is_left_alone(tmp_path, mono_job, monkeypatch):
    """A write that fails leaves the record that was there before."""
    directory = tmp_path / "queue"
    queue = Queue(directory)
    record = queue.add(mono_job, "librejet-a4-mono")
    path = directory / f"{record.id}.json"
    before = path.read_text()

    def broken(*args, **kwargs):
        raise OSError("the disk is full")

    monkeypatch.setattr(Path, "write_text", broken)
    with pytest.raises(QueueError):
        queue.set_state(record.id, "sending")
    monkeypatch.undo()
    assert path.read_text() == before
    assert queue.get(record.id).state == "waiting"
    assert not list(directory.glob(".*.new"))


def test_the_job_in_the_queue_carries_the_id_the_queue_gave_it(tmp_path, mono_job):
    queue = Queue(tmp_path / "queue")
    record = queue.add(mono_job, "librejet-a4-mono")
    frames = list(lpw1.iter_frames(queue.job_path(record.id).read_bytes()))
    assert frames
    for frame in frames:
        body = lpw1.decode_body(frame.type, frame.payload)
        assert body["job_id"] == record.id


def test_the_queue_serves_the_jobs_first_in_first_out(tmp_path, mono_job):
    queue = Queue(tmp_path / "queue")
    queue.add(mono_job, "librejet-a4-mono")
    queue.add(mono_job, "librejet-a4-mono")
    records = queue.records()
    assert [record.id for record in records] == sorted(record.id for record in records)
    assert [record.state for record in records] == ["waiting", "waiting"]


def test_a_job_that_is_not_there_cannot_be_cancelled(tmp_path):
    queue = Queue(tmp_path / "queue")
    with pytest.raises(QueueError):
        queue.cancel(7)


def test_a_job_that_is_done_cannot_be_cancelled(tmp_path, mono_job):
    queue = Queue(tmp_path / "queue")
    record = queue.add(mono_job, "librejet-a4-mono")
    queue.set_state(record.id, "done")
    with pytest.raises(QueueError):
        queue.cancel(record.id)


def test_the_cancel_command_cancels_a_waiting_job(tmp_path, mono_job, capsys):
    directory = tmp_path / "queue"
    queue = Queue(directory)
    record = queue.add(mono_job, "librejet-a4-mono")
    done = cli.main(["queue", "cancel", str(record.id), "--dir", str(directory)])
    assert done == 0
    assert queue.get(record.id).state == "cancelled"
    assert queue.next_waiting() is None
    assert "cancelled" in capsys.readouterr().out


def test_the_list_command_lists_the_jobs(tmp_path, mono_job, capsys):
    directory = tmp_path / "queue"
    queue = Queue(directory)
    record = queue.add(mono_job, "librejet-a4-mono")
    done = cli.main(["queue", "list", "--dir", str(directory)])
    assert done == 0
    out = capsys.readouterr().out
    assert str(record.id) in out
    assert "waiting" in out


def test_the_run_command_serves_the_queue(tmp_path, monkeypatch, mono, mono_job):
    directory = tmp_path / "queue"
    queue = Queue(directory)
    queue.add(mono_job, "librejet-a4-mono")
    queue.add(mono_job, "librejet-a4-mono")
    printer = fakeprinter.FakePrinter(fakeprinter.capabilities_for(mono))
    link = MemoryLink()
    printer.start(link)
    monkeypatch.setattr(cli, "open_link", lambda args: link)
    try:
        done = cli.main(["queue", "run", "--dir", str(directory)])
    finally:
        printer.stop()
    assert done == 0
    assert [record.state for record in queue.records()] == ["done", "done"]
    assert printer.swaths == 48  # two jobs of 24 swaths


def test_a_job_the_printer_refuses_is_marked_failed(tmp_path, monkeypatch, mono, mono_job):
    directory = tmp_path / "queue"
    queue = Queue(directory)
    queue.add(mono_job, "librejet-a4-mono")
    capabilities = fakeprinter.capabilities_for(mono)
    capabilities["page"] = {"width_px": 100, "height_px": 100}
    printer = fakeprinter.FakePrinter(capabilities)
    link = MemoryLink()
    printer.start(link)
    monkeypatch.setattr(cli, "open_link", lambda args: link)
    try:
        done = cli.main(["queue", "run", "--dir", str(directory)])
    finally:
        printer.stop()
    assert done == 1
    assert [record.state for record in queue.records()] == ["failed"]


@pytest.mark.parametrize("code", sorted(lpw1.JOB_ABORTING_ERRORS))
def test_an_error_that_aborts_the_job_marks_it_failed(tmp_path, monkeypatch, mono, mono_job, code):
    directory = tmp_path / "queue"
    queue = Queue(directory)
    queue.add(mono_job, "librejet-a4-mono")
    printer = fakeprinter.FakePrinter(fakeprinter.capabilities_for(mono), error_code=code)
    link = MemoryLink()
    printer.start(link)
    monkeypatch.setattr(cli, "open_link", lambda args: link)
    try:
        done = cli.main(["queue", "run", "--dir", str(directory)])
    finally:
        printer.stop()
    assert done == 1
    assert [record.state for record in queue.records()] == ["failed"]


def test_a_job_that_is_being_sent_can_be_cancelled(tmp_path, mono_job):
    directory = tmp_path / "queue"
    queue = Queue(directory)
    record = queue.add(mono_job, "librejet-a4-mono")
    queue.set_state(record.id, "sending")
    assert queue.cancel(record.id).state == "cancelled"


def test_a_job_the_operator_cancelled_stays_cancelled(tmp_path, monkeypatch, mono, mono_job):
    """The record of a job the operator cancelled does not become failed."""
    directory = tmp_path / "queue"
    queue = Queue(directory)
    record = queue.add(mono_job, "librejet-a4-mono")

    printer = fakeprinter.FakePrinter(
        fakeprinter.capabilities_for(mono), stop_after="COMMIT"
    )
    link = MemoryLink()
    printer.start(link)

    def cancel_when_the_commit_is_away() -> None:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if "COMMIT" in printer.names():
                queue.cancel(record.id)
                return
            time.sleep(0.001)

    thread = threading.Thread(target=cancel_when_the_commit_is_away, daemon=True)
    thread.start()
    monkeypatch.setattr(cli, "open_link", lambda args: link)
    try:
        done = cli.main(["queue", "run", "--dir", str(directory), "--timeout", "0.5"])
    finally:
        printer.stop()
        thread.join(timeout=5.0)
    assert done == 1
    assert queue.get(record.id).state == "cancelled"


def test_a_job_is_checked_against_the_profile_of_its_record(
    tmp_path, monkeypatch, mono, mono_job
):
    """The profile in the record is used when the job is served."""
    directory = tmp_path / "queue"
    queue = Queue(directory)
    record = queue.add(mono_job, "librejet-a4-mono")
    path = directory / f"{record.id}.json"
    data = json.loads(path.read_text())
    data["profile"] = "no-such-machine"
    path.write_text(json.dumps(data))

    printer = fakeprinter.FakePrinter(fakeprinter.capabilities_for(mono))
    link = MemoryLink()
    printer.start(link)
    monkeypatch.setattr(cli, "open_link", lambda args: link)
    try:
        done = cli.main(["queue", "run", "--dir", str(directory)])
    finally:
        printer.stop()
    assert done == 1
    assert queue.get(record.id).state == "failed"
    assert printer.names() == []  # nothing went out


def test_the_queue_finds_the_printer_again_after_a_failure(
    tmp_path, monkeypatch, mono, mono_job, capsys
):
    """A printer that was unplugged is found again for the next job."""
    directory = tmp_path / "queue"
    queue = Queue(directory)
    queue.add(mono_job, "librejet-a4-mono")
    queue.add(mono_job, "librejet-a4-mono")

    class Unplugged(MemoryLink):
        """A link whose printer was unplugged."""

        def send(self, data: bytes) -> None:
            raise LinkError("the device is gone")

    printer = fakeprinter.FakePrinter(fakeprinter.capabilities_for(mono))
    link = MemoryLink()
    printer.start(link)
    links = [Unplugged(), link]
    monkeypatch.setattr(cli, "open_link", lambda args: links.pop(0))
    try:
        done = cli.main(["queue", "run", "--dir", str(directory)])
    finally:
        printer.stop()
    assert done == 1
    assert [record.state for record in queue.records()] == ["failed", "done"]
    assert printer.swaths == 24  # the second job went through
    assert "the device is gone" in capsys.readouterr().err
