"""Tests for the links: the serial device, a program and the memory buffers."""
from __future__ import annotations

import os
import select
import sys
import threading
import time
from pathlib import Path

import pytest
from librejet.transport import LinkError, MemoryLink, ProcessLink, SerialLink


def test_the_memory_link_carries_bytes_in_both_directions():
    link = MemoryLink()
    link.send(b"to the printer")
    assert link.take(0.5) == b"to the printer"
    link.deliver(b"from the printer")
    assert link.recv(0.5) == b"from the printer"


def test_the_memory_link_says_nothing_when_the_printer_is_silent():
    link = MemoryLink()
    assert link.recv(0.01) == b""
    assert link.take(0.01) == b""


def test_the_memory_link_waits_for_the_printer():
    """A reply that is on its way is not waited for twice."""
    link = MemoryLink()

    def answer():
        link.deliver(b"hello")

    thread = threading.Thread(target=answer)
    thread.start()
    assert link.recv(5.0) == b"hello"
    thread.join()


def read_exactly(fd: int, count: int, timeout: float = 5.0) -> bytes:
    """Read exactly `count` bytes from a file descriptor."""
    out = b""
    deadline = time.monotonic() + timeout
    while len(out) < count and time.monotonic() < deadline:
        ready, _, _ = select.select([fd], [], [], 0.1)
        if not ready:
            continue
        chunk = os.read(fd, 4096)
        if not chunk:
            break
        out += chunk
    return out


def test_the_serial_link_reads_and_writes():
    """The link is opened on a serial device; a pty stands in for one."""
    master, slave = os.openpty()
    try:
        link = SerialLink(os.ttyname(slave))
        try:
            os.write(master, b"from the printer")
            assert link.recv(5.0) == b"from the printer"
            link.send(b"to the printer")
            assert read_exactly(master, 13) == b"to the printer"
        finally:
            link.close()
    finally:
        os.close(master)
        os.close(slave)


def test_the_serial_link_says_nothing_when_the_printer_is_silent():
    master, slave = os.openpty()
    try:
        link = SerialLink(os.ttyname(slave))
        try:
            assert link.recv(0.01) == b""
        finally:
            link.close()
    finally:
        os.close(master)
        os.close(slave)


def test_the_serial_link_refuses_a_device_that_is_not_there():
    with pytest.raises(LinkError):
        SerialLink("/dev/no-such-printer")


def test_the_serial_link_gives_up_when_the_printer_does_not_read():
    """A printer that stops reading cannot hold the host for ever."""
    master, slave = os.openpty()
    try:
        link = SerialLink(os.ttyname(slave), timeout=0.2)
        try:
            with pytest.raises(LinkError):
                link.send(b"x" * (1 << 20))
        finally:
            link.close()
    finally:
        os.close(master)
        os.close(slave)


def test_the_process_link_carries_bytes_in_both_directions():
    """The link is the standard input and output of a program."""
    program = "import sys; sys.stdout.buffer.write(sys.stdin.buffer.readline())"
    with ProcessLink([sys.executable, "-c", program]) as link:
        link.send(b"hello\n")
        assert link.recv(5.0) == b"hello\n"


def test_the_process_link_says_nothing_when_the_program_is_silent():
    program = "import time; time.sleep(30)"
    with ProcessLink([sys.executable, "-c", program]) as link:
        assert link.recv(0.05) == b""


def test_the_process_link_gives_up_when_the_program_does_not_read():
    """A program that does not read cannot hold the host for ever."""
    program = "import time; time.sleep(30)"
    with ProcessLink([sys.executable, "-c", program], timeout=0.2) as link:
        with pytest.raises(LinkError):
            link.send(b"x" * 100000)


def test_the_process_link_leaves_no_zombie_behind():
    """The child of the link is gone, not a zombie."""
    program = "import time; time.sleep(30)"
    link = ProcessLink([sys.executable, "-c", program])
    pid = link.pid
    link.close()
    stat = Path(f"/proc/{pid}/stat")
    if stat.exists():
        state = stat.read_text().rsplit(")", 1)[1].split()[0]
        assert state != "Z"


def test_the_process_link_refuses_a_program_that_is_not_there():
    with pytest.raises(LinkError):
        ProcessLink(["/no/such/program"])
