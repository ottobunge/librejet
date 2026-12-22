"""An in-process fake printer, for the host software's tests.

It speaks LPW-1: it decodes what the host sends with the reference codec
(`protocol/lpw1.py`) and answers with the frames of the golden vectors.  Its
rules are the ones `docs/PROTOCOL.md` states and nothing more:

- an empty HELLO is answered with a HELLO that carries the capabilities;
- a PAGE header is checked against the capabilities;
- a SWATH is checked against the PAGE header it belongs to;
- a DATA_ACK is sent when a window's worth of swaths has arrived;
- the end of a job is answered with a PROGRESS, and the COMMIT with a STATE
  that says the printer is idle again.

The printer can also misbehave on purpose: it can stay silent, it can report
an error, and it can send a frame with a wrong checksum.
"""
from __future__ import annotations

import threading
import time
from typing import Any

from librejet.lpw1 import lpw1
from librejet.transport import MemoryLink


def default_capabilities() -> dict:
    """A capabilities document, small enough for a test to use."""
    return {
        "protocol": 1,
        "model": "librejet-fake",
        "serial": "LJ-000001",
        "firmware": {"name": "lpfw", "version": "0.1.0"},
        "kind": "inkjet",
        "colors": [["K"]],
        "planes": ["K"],
        "dpi": [600, 600],
        "swath": {"kind": "raster", "rows": 8},
        "page": {"width_px": 64, "height_px": 1024},
        "printable": {"x0": 0, "y0": 0, "width": 64, "height": 1024},
        "bits_per_pixel": 1,
        "planes_interleaved": True,
        "trays": [{"id": 1, "name": "tray-1"}],
        "duplex": False,
    }


def capabilities_for(machine: Any, duplex: bool = False) -> dict:
    """The capabilities of one machine profile."""
    return {
        "protocol": 1,
        "model": machine.name,
        "serial": "LJ-000001",
        "firmware": {"name": "lpfw", "version": "0.1.0"},
        "kind": machine.kind,
        "colors": [list(colours) for colours in machine.colour_sets],
        "planes": list(machine.inks),
        "dpi": list(machine.dpi),
        "swath": {"kind": "raster", "rows": machine.swath_rows},
        "page": {"width_px": machine.page_width_px, "height_px": machine.page_height_px},
        "printable": {
            "x0": 0,
            "y0": 0,
            "width": machine.page_width_px,
            "height": machine.page_height_px,
        },
        "bits_per_pixel": 1,
        "planes_interleaved": True,
        "trays": [{"id": tray} for tray in machine.trays],
        "duplex": (
            {"binding": "long_edge", "back_transform": "mirror_x"} if duplex else False
        ),
    }


def a_job(
    job_id: int = 1,
    *,
    width: int = 64,
    rows: int = 8,
    swaths: int = 2,
) -> bytes:
    """A small framed job: one page and a few swaths of it.

    The page is as tall as the swaths need, so a job of any number of
    swaths fits on it.
    """
    height = rows * swaths
    out = bytearray()
    out += lpw1.encode(lpw1.T_JOB_START, lpw1.encode_body(lpw1.T_JOB_START, job_id=job_id))
    out += lpw1.encode(
        lpw1.T_PAGE,
        lpw1.encode_body(
            lpw1.T_PAGE,
            job_id=job_id,
            page_no=1,
            side=lpw1.SIDE_FRONT,
            tray=1,
            plane_set=lpw1.PLANE_SET_K,
            width_px=width,
            height_px=height,
            plane_count=1,
        ),
    )
    for index in range(swaths):
        out += lpw1.encode(
            lpw1.T_SWATH,
            lpw1.encode_body(
                lpw1.T_SWATH,
                job_id=job_id,
                page_no=1,
                row=index * rows,
                rows=rows,
                width_px=width,
                plane_count=1,
                data=bytes(rows * lpw1.row_bytes(width)),
            ),
        )
    out += lpw1.encode(lpw1.T_JOB_END, lpw1.encode_body(lpw1.T_JOB_END, job_id=job_id))
    out += lpw1.encode(lpw1.T_COMMIT, lpw1.encode_body(lpw1.T_COMMIT, job_id=job_id))
    return bytes(out)


class FakePrinter:
    """A printer that answers the host, in the thread of the test.

    `ack` says when the printer acknowledges the swaths it has received:

    - `"pause"`: when the host stops sending and waits for the
      acknowledgement.  This is the default: it is what the flow control of
      LPW-1 asks for, and it is the only policy that measures what the host
      does rather than what the printer does.
    - `"swath"`: after every swath.
    - `"count"`: after every `ack_every` swaths.
    - `"never"`: not at all.

    `state_every` makes the printer send a STATE frame every so many swaths,
    so that a host that waits for an acknowledgement sees that the printer is
    still there.

    The printer counts two things.  `max_outstanding` is the largest number
    of swaths that were not acknowledged yet, and `max_burst` is the largest
    number of swaths that arrived between two pauses of the host: that is
    the number of swaths the host sent without waiting for anything.
    """

    def __init__(
        self,
        capabilities: dict | None = None,
        *,
        ack: str = "pause",
        ack_every: int | None = None,
        state_every: int | None = None,
        state_interval: float | None = None,
        state_first: bool = False,
        error_code: int | None = None,
        error_at: str = "JOB_START",
        silent: bool = False,
        stop_after: str | None = None,
        corrupt_crc: str | None = None,
        noise: int = 0,
    ) -> None:
        self.capabilities = dict(capabilities if capabilities is not None else default_capabilities())
        self.ack = ack
        self.ack_every = ack_every if ack_every is not None else lpw1.WINDOW_SWATHS
        self.state_every = state_every
        self.state_interval = state_interval
        self.state_first = state_first
        self.error_code = error_code
        self.error_at = error_at
        self.silent = silent
        self.stop_after = stop_after
        self.corrupt_crc = corrupt_crc
        self.noise = noise

        self.received: list[Any] = []
        self.job_id: int | None = None
        self.page: dict | None = None
        self.swaths = 0
        self.rows = 0
        self.outstanding = 0
        self.max_outstanding = 0
        self.burst = 0
        self.max_burst = 0
        self.state = "idle"

        self._link: MemoryLink | None = None
        self._decoder = lpw1.StreamDecoder()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_state = time.monotonic()
        self._corrupt_next = corrupt_crc

    # -- the printer's side ---------------------------------------------------

    def names(self) -> list[str]:
        """The names of the frames the host sent."""
        return [frame.name for frame in self.received]

    def bodies(self, type_: int) -> list[dict]:
        """The payloads of the frames of one type the host sent."""
        return [
            lpw1.decode_body(type_, frame.payload)
            for frame in self.received
            if frame.type == type_
        ]

    def start(self, link: MemoryLink) -> "FakePrinter":
        """Answer the host until it stops."""
        self._link = link
        self._thread = threading.Thread(target=self._serve, name="fake-printer", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        """Stop answering."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def __enter__(self) -> "FakePrinter":
        return self

    def __exit__(self, *exc: object) -> bool:
        self.stop()
        return False

    def _serve(self) -> None:
        assert self._link is not None
        while not self._stop.is_set():
            data = self._link.take(0.02)
            if not data:
                self._pause()
                self._maybe_state()
                continue
            for frame in self._decoder.feed(data):
                self._handle(frame)
                if self._stop.is_set():
                    break

    def _maybe_state(self) -> None:
        """A printer that keeps saying that it is still there."""
        if not self.state_interval:
            return
        now = time.monotonic()
        if now - self._last_state < self.state_interval:
            return
        self._last_state = now
        self._send_state(committed=0, state=lpw1.S_PRINTING)

    def _pause(self) -> None:
        """The host has stopped sending: a burst of swaths is over."""
        self.max_burst = max(self.max_burst, self.burst)
        self.burst = 0
        if self.ack == "pause" and self.outstanding:
            self._acknowledge()

    def _acknowledge(self) -> None:
        """Tell the host that the swaths it sent are acknowledged."""
        self._send(lpw1.T_DATA_ACK, lpw1.encode_body(lpw1.T_DATA_ACK, job_id=self.job_id))
        self.outstanding = 0

    def _send(self, type_: int, payload: bytes = b"") -> None:
        if self.silent or self._link is None:
            return
        raw = lpw1.encode(type_, payload)
        if self.corrupt_crc is not None and lpw1.TYPE_NAMES.get(type_) == self.corrupt_crc:
            self.corrupt_crc = None
            raw = raw[:-1] + bytes([raw[-1] ^ 0xFF])
        if self.noise:
            raw = b"\x00" * self.noise + raw
            self.noise = 0
        self._link.deliver(raw)

    def _handle(self, frame: Any) -> None:
        self.received.append(frame)
        if self.stop_after is not None and frame.name == self.stop_after:
            self._stop.set()  # the printer falls silent from here on
            return
        if frame.type == lpw1.T_HELLO:
            if self.state_first:
                # The printer says what it is before it answers the probe.
                self._send_state(committed=0, state=lpw1.S_PRINTING)
            self._send(lpw1.T_HELLO, lpw1.encode_hello(self.capabilities))
        elif frame.type == lpw1.T_JOB_START:
            self.job_id = lpw1.decode_body(lpw1.T_JOB_START, frame.payload)["job_id"]
            self.state = "printing"
            self._maybe_error("JOB_START")
        elif frame.type == lpw1.T_PAGE:
            body = lpw1.decode_body(lpw1.T_PAGE, frame.payload)
            self.page = body
            try:
                lpw1.validate_page(body, self.capabilities)
            except lpw1.ProtocolError as error:
                self._send_error(error.code, str(error))
                return
            self._maybe_error("PAGE")
        elif frame.type == lpw1.T_SWATH:
            body = lpw1.decode_body(lpw1.T_SWATH, frame.payload)
            if self.page is None:
                self._send_error(lpw1.E_PROTOCOL, "a swath without a page")
                return
            try:
                lpw1.validate_swath(body, self.page)
            except lpw1.ProtocolError as error:
                self._send_error(error.code, str(error))
                return
            self.swaths += 1
            self.rows += body["rows"]
            self.outstanding += 1
            self.burst += 1
            self.max_outstanding = max(self.max_outstanding, self.outstanding)
            if self.ack == "swath":
                self._acknowledge()
            elif self.ack == "count" and self.outstanding >= self.ack_every:
                self._acknowledge()
            if self.state_every and self.swaths % self.state_every == 0:
                self._send_state(committed=0, state=lpw1.S_PRINTING)
            self._maybe_error("SWATH")
        elif frame.type == lpw1.T_JOB_END:
            self._send_progress()
        elif frame.type == lpw1.T_COMMIT:
            self.state = "idle"
            code = self.error_code
            if self._error_due("COMMIT"):
                name = lpw1.ERROR_NAMES.get(code, str(code))
                self._send_error(code, f"the fake printer reports {name}")
                return
            self._send_state(committed=1)
        elif frame.type == lpw1.T_CANCEL:
            self.state = "idle"
            self._send_state(committed=0)
        # A DEBUG frame and a frame of a type this printer does not know are
        # left alone: `docs/PROTOCOL.md` says nothing about them.

    # -- the answers ----------------------------------------------------------

    def _send_progress(self) -> None:
        page = self.page or {}
        self._send(
            lpw1.T_PROGRESS,
            lpw1.encode_body(
                lpw1.T_PROGRESS,
                job_id=self.job_id or 0,
                page_no=page.get("page_no", 1),
                side=page.get("side", lpw1.SIDE_FRONT),
                rows_done=self.rows,
                rows_total=page.get("height_px", self.rows),
            ),
        )

    def _send_state(self, committed: int, state: int = lpw1.S_IDLE) -> None:
        page = self.page or {}
        self._send(
            lpw1.T_STATE,
            lpw1.encode_body(
                lpw1.T_STATE,
                state=state,
                tray=page.get("tray", 1),
                media=0,
                duplex=0,
                media_present=0,
                cover_open=0,
                committed=committed,
                job_id=self.job_id or 0,
                pages_completed=1 if committed else 0,
                error_code=0,
            ),
        )

    def _send_error(self, code: int, message: str) -> None:
        self._send(
            lpw1.T_ERROR,
            lpw1.encode_body(lpw1.T_ERROR, job_id=self.job_id or 0, code=code, message=message),
        )

    def _maybe_error(self, where: str) -> None:
        code = self.error_code
        if not self._error_due(where):
            return
        name = lpw1.ERROR_NAMES.get(code, str(code))
        self._send_error(code, f"the fake printer reports {name}")

    def _error_due(self, where: str) -> bool:
        """True when an error is to be reported at this point of the job."""
        if self.error_code is None or self.error_at != where:
            return False
        self.error_code = None
        return True
