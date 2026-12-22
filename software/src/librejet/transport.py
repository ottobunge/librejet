"""Links: how the host reaches a printer.

A link is an object with two methods: `send(data)` writes bytes to the
printer, and `recv(timeout)` reads the bytes the printer sends and returns
empty bytes when the timeout passes without a byte arriving.  Three links are
here:

- `SerialLink` over a serial device, opened raw.  The firmware runs on a
  Raspberry Pi Pico over USB CDC, which has no baud rate, so none is set.
- `ProcessLink` over the standard input and output of a program, which is
  how the firmware simulator is driven.
- `MemoryLink` over two in-memory byte buffers, for the tests.

Neither `send` nor `recv` waits for ever: a device or a program that does
not read, or a printer that does not answer, ends in a `LinkError`.

Standard library only.
"""
from __future__ import annotations

import os
import select
import shlex
import subprocess
import termios
import threading
import time
from typing import Any, Protocol, Sequence, runtime_checkable


class LinkError(RuntimeError):
    """A link that cannot be opened, or that fails while it is used."""


@runtime_checkable
class Link(Protocol):
    """What a transport is: bytes out, bytes in.

    `recv` returns empty bytes when the timeout passes without a byte
    arriving; it does not raise on a timeout.
    """

    def send(self, data: bytes) -> None:
        """Write the bytes to the printer."""
        ...

    def recv(self, timeout: float) -> bytes:
        """Read what the printer sent, or empty bytes on timeout."""
        ...


class _Closable:
    """The end of a link: it can be closed and used as a context manager."""

    def close(self) -> None:
        """Let go of the device, the program or the buffers."""

    def __enter__(self) -> "_Closable":
        return self

    def __exit__(self, *exc: object) -> bool:
        self.close()
        return False


def _flags(module: Any, *names: str) -> int:
    """The termios flags of the names that this system has."""
    value = 0
    for name in names:
        value |= getattr(module, name, 0)
    return value


def _raw_mode(fd: int) -> None:
    """Put a terminal in raw mode, without touching the speed.

    This is the recipe of `cfmakeraw`, written out because `termios.ttyraw`
    is gone from Python 3.14.  The speed the device already had is kept, so
    no baud rate is set.
    """
    iflag, oflag, cflag, lflag, ispeed, ospeed, cc = termios.tcgetattr(fd)
    iflag &= ~_flags(
        termios,
        "IGNBRK",
        "BRKINT",
        "PARMRK",
        "ISTRIP",
        "INLCR",
        "IGNCR",
        "ICRNL",
        "IXON",
    )
    oflag &= ~_flags(termios, "OPOST")
    lflag &= ~_flags(termios, "ECHO", "ECHONL", "ICANON", "ISIG", "IEXTEN")
    cflag &= ~_flags(termios, "CSIZE", "PARENB")
    cflag |= _flags(termios, "CS8", "CREAD", "CLOCAL")
    cc = list(cc)
    cc[termios.VMIN] = 1
    cc[termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, [iflag, oflag, cflag, lflag, ispeed, ospeed, cc])


class SerialLink(_Closable):
    """A link over a serial device.

    The device is opened raw and no baud rate is set: the firmware runs on
    a Raspberry Pi Pico over USB CDC, which has no baud rate, so the speed
    the driver chooses is the one that is used.  The raw mode keeps the
    speed the device already had and clears every other setting.
    """

    def __init__(self, device: str | os.PathLike[str], *, timeout: float = 1.0) -> None:
        self.device = str(device)
        self.timeout = timeout
        self._closed = False
        try:
            self._fd = os.open(self.device, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        except OSError as error:
            raise LinkError(f"{self.device}: {error}") from error
        try:
            _raw_mode(self._fd)  # raw; the speed is left as it is
        except Exception as error:  # termios.error is not an OSError
            os.close(self._fd)
            raise LinkError(f"{self.device}: {error}") from error

    def send(self, data: bytes) -> None:
        view = memoryview(bytes(data))
        while view:
            try:
                written = os.write(self._fd, view)
            except BlockingIOError:
                _, ready, _ = select.select([], [self._fd], [], self.timeout)
                if not ready:
                    raise LinkError(
                        f"{self.device}: the device took no bytes for {self.timeout:.1f} s"
                    )
                continue
            except OSError as error:
                raise LinkError(f"{self.device}: {error}") from error
            if written <= 0:
                raise LinkError(f"{self.device}: the device took no bytes")
            view = view[written:]

    def recv(self, timeout: float) -> bytes:
        try:
            ready, _, _ = select.select([self._fd], [], [], timeout)
        except OSError as error:
            raise LinkError(f"{self.device}: {error}") from error
        if not ready:
            return b""
        try:
            data = os.read(self._fd, 4096)
        except BlockingIOError:
            return b""
        except OSError as error:
            raise LinkError(f"{self.device}: {error}") from error
        if not data:
            raise LinkError(f"{self.device}: the device closed")
        return data

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                os.close(self._fd)
            except OSError:
                pass


class ProcessLink(_Closable):
    """A link over the standard input and output of a program.

    The program is named by the caller: the firmware simulator reads the
    framed stream on its standard input and writes its answers on its
    standard output.  A command given as one string is split the way a
    shell would split it, without a shell.
    """

    def __init__(self, command: Sequence[str] | str, *, cwd: str | None = None, timeout: float = 1.0) -> None:
        if isinstance(command, str):
            command = shlex.split(command)
        parts = [str(part) for part in command]
        if not parts:
            raise LinkError("no program to run")
        self.command = parts
        self.timeout = timeout
        self._closed = False
        try:
            self._process = subprocess.Popen(
                parts,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                cwd=cwd,
                bufsize=0,
            )
        except OSError as error:
            raise LinkError(f"{' '.join(parts)}: {error}") from error
        self.pid = self._process.pid

    def _stdin(self) -> int:
        if self._process.stdin is None:
            raise LinkError("the program has no standard input")
        return self._process.stdin.fileno()

    def _stdout(self) -> int:
        if self._process.stdout is None:
            raise LinkError("the program has no standard output")
        return self._process.stdout.fileno()

    def send(self, data: bytes) -> None:
        fd = self._stdin()
        # The write end does not block: the loop below waits for room with
        # `select`, so a program that does not read cannot hold the host
        # for ever.
        try:
            os.set_blocking(fd, False)
        except OSError as error:  # pragma: no cover - the pipe is ours
            raise LinkError(f"{' '.join(self.command)}: {error}") from error
        view = memoryview(bytes(data))
        while view:
            try:
                _, ready, _ = select.select([], [fd], [], self.timeout)
            except OSError as error:
                raise LinkError(f"{' '.join(self.command)}: {error}") from error
            if not ready:
                raise LinkError(
                    f"{' '.join(self.command)} did not read for {self.timeout:.1f} s"
                )
            try:
                written = os.write(fd, view)
            except BlockingIOError:
                continue
            except BrokenPipeError as error:
                raise LinkError(f"{' '.join(self.command)} stopped reading") from error
            except OSError as error:
                raise LinkError(f"{' '.join(self.command)}: {error}") from error
            if written <= 0:
                raise LinkError(f"{' '.join(self.command)} took no bytes")
            view = view[written:]

    def recv(self, timeout: float) -> bytes:
        fd = self._stdout()
        try:
            ready, _, _ = select.select([fd], [], [], timeout)
        except OSError as error:
            raise LinkError(f"{' '.join(self.command)}: {error}") from error
        if not ready:
            return b""
        try:
            data = os.read(fd, 4096)
        except OSError as error:
            raise LinkError(f"{' '.join(self.command)}: {error}") from error
        if not data:
            raise LinkError(f"{' '.join(self.command)} closed its output")
        return data

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for stream in (self._process.stdin, self._process.stdout):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        if self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=self.timeout)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait()  # the child is gone, not a zombie


class MemoryLink(_Closable):
    """A link over two in-memory byte buffers.

    The host writes into `to_printer` and reads from `to_host`.  The peer
    at the other end, a fake printer in the tests, takes what the host wrote
    with `take` and answers with `deliver`.  Both wait for the other side
    without polling, so a test never sleeps for a reply that is already on
    its way.
    """

    def __init__(self) -> None:
        self.to_printer = bytearray()
        self.to_host = bytearray()
        self._condition = threading.Condition()

    def send(self, data: bytes) -> None:
        with self._condition:
            self.to_printer += bytes(data)
            self._condition.notify_all()

    def recv(self, timeout: float) -> bytes:
        deadline = time.monotonic() + max(0.0, timeout)
        with self._condition:
            while not self.to_host:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return b""
                self._condition.wait(remaining)
            data = bytes(self.to_host)
            del self.to_host[:]
            return data

    def deliver(self, data: bytes) -> None:
        """The peer writes to the host."""
        with self._condition:
            self.to_host += bytes(data)
            self._condition.notify_all()

    def take(self, timeout: float) -> bytes:
        """The peer reads what the host wrote."""
        deadline = time.monotonic() + max(0.0, timeout)
        with self._condition:
            while not self.to_printer:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return b""
                self._condition.wait(remaining)
            data = bytes(self.to_printer)
            del self.to_printer[:]
            return data
