"""The host side of one print job.

One session drives one job over one link.  It reads what the printer says
about itself, refuses a printer that cannot print the job before anything of
the job is sent, sends the job's frames without ever exceeding the
outstanding window (`WINDOW_SWATHS`), follows the printer's progress and
state, stops on an error that aborts the job, cancels on request, closes the
job the way `docs/PROTOCOL.md` describes and waits for the printer to be
idle again.

When the session gives up on a job that is still open, it tells the printer
to stop with a `CANCEL` before it raises, once and best effort: the golden
vector `errors.hex` shows the host cancelling after an error that aborts a
job.  The `CANCEL` goes out only after the `JOB_START` did: a printer that
never heard of the job has nothing to cancel.

Every timeout and every error becomes one exception, `SessionError`, and its
message names the frame or the condition that caused it.  Where
`docs/PROTOCOL.md` leaves a rule open, the reading that sends less is used;
the choices are listed in the section on the transport in `software/README.md`.

Standard library only.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .lpw1 import lpw1
from .transport import Link, LinkError

__all__ = [
    "JobFrame",
    "JobPlan",
    "Session",
    "SessionError",
    "SessionResult",
    "read_job",
    "rewrite_job_id",
]


class SessionError(RuntimeError):
    """Anything that stops a session.

    A timeout, a damaged frame, an aborting error from the printer, a link
    that fails and a job the printer cannot print all become this one
    exception.  `code` holds the LPW-1 error code when there is one, and
    `frame` names the frame the trouble came from.
    """

    def __init__(
        self, message: str, *, code: int | None = None, frame: str | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.frame = frame


@dataclass(frozen=True)
class JobFrame:
    """One frame of a job."""

    type: int
    payload: bytes
    raw: bytes

    @property
    def name(self) -> str:
        return lpw1.TYPE_NAMES.get(self.type, f"0x{self.type:02x}")


@dataclass(frozen=True)
class Side:
    """One side of a page: the PAGE header and the swaths that follow it."""

    page: dict
    swaths: tuple[dict, ...]


@dataclass(frozen=True)
class JobPlan:
    """The frames of a job, read and checked."""

    job_id: int
    sides: tuple[Side, ...]
    frames: tuple[JobFrame, ...]

    @property
    def page(self) -> dict:
        """The first page of the job."""
        return self.sides[0].page

    @property
    def pages(self) -> tuple[dict, ...]:
        """The PAGE header of every side of the job."""
        return tuple(side.page for side in self.sides)

    @property
    def swaths(self) -> tuple[dict, ...]:
        """Every swath of the job, of every side."""
        return tuple(swath for side in self.sides for swath in side.swaths)


@dataclass(frozen=True)
class SessionResult:
    """What a session ended with."""

    job_id: int
    state: str  # "done" or "cancelled"
    progress: dict | None = None
    printer_state: dict | None = None
    errors: tuple[dict, ...] = field(default_factory=tuple)
    warnings: tuple[str, ...] = field(default_factory=tuple)


def _decode(type_: int, payload: bytes, what: str) -> dict:
    try:
        return lpw1.decode_body(type_, payload)
    except lpw1.ProtocolError as error:
        raise SessionError(f"the {what} is not a valid payload: {error}", code=error.code) from error


def read_job(job: Any) -> JobPlan:
    """Read the frames of a job and check that they are a job.

    `job` is the framed stream of the job, the `Job` of `librejet.job`, or a
    `JobPlan` that was read before.  The frames have to be `JOB_START`, then
    a `PAGE` header with the swaths of that side of the page -- a second
    `PAGE` header starts the other side, the way `docs/PROTOCOL.md` says and
    the way the golden vector `job_cmyk_duplex.hex` shows -- and then
    `JOB_END` and `COMMIT`, all of one job id: anything else is refused
    here, before a printer is touched.
    """
    if isinstance(job, JobPlan):
        return job
    if isinstance(job, (bytes, bytearray, memoryview)):
        data = bytes(job)
    else:
        stream = getattr(job, "stream", None)
        if callable(stream):
            data = bytes(stream())
        else:
            frames = getattr(job, "frames", None)
            if frames is None:
                raise SessionError("a job is a framed stream of LPW-1 bytes")
            data = b"".join(frames)
    raw: list[tuple[bytes, Any]] = []
    position = 0
    try:
        while position < len(data):
            start = position
            frame, position = lpw1.decode(data, position)
            raw.append((data[start:position], frame))
    except lpw1.ProtocolError as error:
        raise SessionError(f"the job is not a framed LPW-1 stream: {error}", code=error.code) from error

    names = [frame.name for _, frame in raw]
    if len(raw) < 4:
        raise SessionError(f"the job holds {len(raw)} frames, a job needs at least four")
    if names[0] != "JOB_START":
        raise SessionError(f"the job starts with {names[0]}, not JOB_START")
    if names[-2:] != ["JOB_END", "COMMIT"]:
        raise SessionError(f"the job ends with {names[-2]} and {names[-1]}, not JOB_END and COMMIT")

    job_id = _decode(lpw1.T_JOB_START, raw[0][1].payload, "JOB_START")["job_id"]
    frames = []
    for encoded, frame in raw:
        body = _decode(frame.type, frame.payload, frame.name)
        if "job_id" in body and body["job_id"] != job_id:
            raise SessionError(
                f"the {frame.name} frame carries the job id {body['job_id']}, the job is {job_id}"
            )
        frames.append(JobFrame(frame.type, frame.payload, encoded))

    pages: list[dict] = []
    swaths: list[list[dict]] = []
    for _, frame in raw[1:-2]:
        body = _decode(frame.type, frame.payload, frame.name)
        if frame.type == lpw1.T_PAGE:
            pages.append(body)
            swaths.append([])
        elif frame.type == lpw1.T_SWATH:
            if not pages:
                raise SessionError("the job has a SWATH frame before its PAGE header")
            swaths[-1].append(body)
        else:
            raise SessionError(f"the job holds a {frame.name} frame where a PAGE or a SWATH belongs")
    if not pages:
        raise SessionError("the job has no PAGE header")
    sides = tuple(
        Side(page=page, swaths=tuple(swath))
        for page, swath in zip(pages, swaths)
    )
    return JobPlan(job_id=job_id, sides=sides, frames=tuple(frames))


def rewrite_job_id(plan: JobPlan, job_id: int) -> bytes:
    """The frames of a job with every job id replaced by `job_id`."""
    out = bytearray()
    for frame in plan.frames:
        payload = frame.payload
        body = _decode(frame.type, payload, frame.name)
        if "job_id" in body:
            body["job_id"] = job_id
            payload = lpw1.encode_body(frame.type, **body)
        out += lpw1.encode(frame.type, payload)
    return bytes(out)


class Session:
    """One job over one link."""

    def __init__(
        self,
        link: Link,
        *,
        timeout: float = 10.0,
        cancel_check: Callable[[], bool] | None = None,
    ) -> None:
        self.link = link
        self.timeout = timeout
        self.cancel_check = cancel_check
        self.capabilities: dict | None = None
        self.last_state: dict | None = None
        self.last_progress: dict | None = None
        self.errors: list[dict] = []
        self.warnings: list[str] = []
        self.frames_sent = 0  # the frames of the job that have gone out
        self._decoder = lpw1.StreamDecoder(on_error=self._on_damage)
        self._pending: list[Any] = []
        self._outstanding = 0
        self._cancelled = False
        self._was_cancelled = False
        self._cancel_sent = False
        self._job_started = False
        self._job_closed = False
        self._job_id: int | None = None

    # -- the printer's side --------------------------------------------------

    def handshake(self) -> dict:
        """Ask the printer what it is, and return its capabilities.

        The host probes with an empty HELLO frame, the way the golden vector
        `hello.hex` shows, and the printer answers with a HELLO frame that
        carries its capabilities document.
        """
        self._send(lpw1.encode(lpw1.T_HELLO))
        deadline = time.monotonic() + self.timeout
        while True:
            frame = self._next_frame(deadline, what="HELLO")
            if frame.type != lpw1.T_HELLO:
                continue
            try:
                capabilities = lpw1.decode_hello(frame.payload)
                lpw1.validate_capabilities(capabilities)
            except lpw1.ProtocolError as error:
                raise SessionError(
                    f"the printer's capabilities are not acceptable: {error}",
                    code=error.code,
                    frame="HELLO",
                ) from error
            except (ValueError, TypeError, AttributeError) as error:
                raise SessionError(
                    f"the printer's capabilities document is damaged: {error}", frame="HELLO"
                ) from error
            self.capabilities = capabilities
            return capabilities

    def cancel(self) -> None:
        """Ask for the job to stop.

        The CANCEL frame is sent as soon as the session notices, which is
        before the next frame of the job goes out -- but only when the
        JOB_START went out before it: a printer that never heard of the job
        has nothing to cancel.
        """
        self._cancelled = True

    def read_state(self, timeout: float) -> dict | None:
        """The state the printer has, when it has one.

        The state is the one the printer sent last: `last_state` holds it
        since the frame that carried it was read, which may have been before
        the probe.  A printer that says nothing about its state has none,
        and that is not an error: the caller asked what the printer had to
        say.
        """
        deadline = time.monotonic() + timeout
        while True:
            if self.last_state is not None:
                return self.last_state
            frame = self._next_frame(deadline, what="STATE", optional=True)
            if frame is None:
                return None
            if frame.type == lpw1.T_STATE:
                return self.last_state

    # -- the job -------------------------------------------------------------

    def run(self, job: Any) -> SessionResult:
        """Send one job and follow the printer until it is idle again."""
        plan = read_job(job)
        capabilities = self.handshake()
        self._check(plan, capabilities)
        self._job_id = plan.job_id
        try:
            self._send_frames(plan)
            if self._was_cancelled:
                return self._result("cancelled")
            self._await_idle()
        except SessionError as error:
            self._cancel_after_failure(error)
            raise
        return self._result("done")

    def _send_frames(self, plan: JobPlan) -> None:
        """Send the frames of the job, and follow the printer on the way."""
        for frame in plan.frames:
            if self._cancel_now():
                self._send_cancel()
                self._job_closed = True
                self._was_cancelled = True
                return
            if frame.type == lpw1.T_SWATH:
                if self._outstanding >= lpw1.WINDOW_SWATHS:
                    # The window is full: wait for the printer to
                    # acknowledge.  The deadline is set once, so that frames
                    # that arrive in the meantime do not make the host wait
                    # for ever.
                    deadline = time.monotonic() + self.timeout
                    while self._outstanding >= lpw1.WINDOW_SWATHS:
                        self._next_frame(deadline, what="DATA_ACK")
            if frame.type == lpw1.T_COMMIT:
                # Only a state the printer sends after the COMMIT answers the
                # COMMIT.  A state from before is not the answer, so it is
                # forgotten here.
                self.last_state = None
            self._send(frame.raw)
            self.frames_sent += 1
            if frame.type == lpw1.T_JOB_START:
                self._job_started = True
            if frame.type == lpw1.T_SWATH:
                self._outstanding += 1
            if frame.type == lpw1.T_COMMIT:
                self._job_closed = True
            self._poll()

    def _check(self, plan: JobPlan, capabilities: dict) -> None:
        """Refuse a job the printer cannot print, before anything is sent.

        Every side of the page is checked against the capabilities of the
        printer, and every swath against the PAGE header of its own side.
        """
        rows = _swath_rows(capabilities)
        for side in plan.sides:
            try:
                lpw1.validate_page(side.page, capabilities)
            except lpw1.ProtocolError as error:
                raise SessionError(
                    f"the printer cannot print this page: {error}", code=error.code, frame="PAGE"
                ) from error
            for swath in side.swaths:
                try:
                    lpw1.validate_swath(swath, side.page)
                except lpw1.ProtocolError as error:
                    raise SessionError(
                        f"the printer cannot print this swath: {error}",
                        code=error.code,
                        frame="SWATH",
                    ) from error
                if rows is not None and swath["rows"] > rows:
                    raise SessionError(
                        f"the printer prints {rows} rows in a swath and the job has "
                        f"{swath['rows']}",
                        frame="SWATH",
                    )

    def _await_idle(self) -> None:
        """Wait for the printer to say that it is idle again.

        The state the printer sends after the COMMIT may already be in hand:
        the host takes what the printer sends while it is sending the job, so
        the answer to the COMMIT can arrive before the host waits for it.  A
        state that is already there ends the wait.
        """
        deadline = time.monotonic() + self.timeout
        while True:
            state = self.last_state or {}
            if state.get("state") == lpw1.S_IDLE:
                return
            if state.get("state") == lpw1.S_ERROR:
                raise SessionError("the printer is in the error state", frame="STATE")
            if state.get("state") == lpw1.S_OFFLINE:
                raise SessionError("the printer went offline", frame="STATE")
            frame = self._next_frame(deadline, what="STATE")
            if frame.type != lpw1.T_STATE:
                continue

    # -- the link ------------------------------------------------------------

    def _send(self, data: bytes) -> None:
        try:
            self.link.send(data)
        except LinkError as error:
            raise SessionError(f"the link failed: {error}") from error

    def _send_cancel(self) -> None:
        """Tell the printer to stop the job, when it holds the job.

        The CANCEL goes out only after the JOB_START did: a printer that
        never heard of the job has nothing to cancel, and the golden vector
        `errors.hex` shows the CANCEL after a job that had started.
        """
        if self._job_id is None or not self._job_started:
            return
        self._send(lpw1.encode(lpw1.T_CANCEL, lpw1.encode_body(lpw1.T_CANCEL, job_id=self._job_id)))

    def _cancel_after_failure(self, error: SessionError) -> None:
        """Tell the printer to stop, best effort, when the host gives up.

        The printer is told once, before the error is raised, and the link's
        own timeout bounds the wait: the golden vector `errors.hex` shows the
        host cancelling after an error that aborts the job, and a job the
        host has given up on should not keep the printer busy.  When the
        CANCEL cannot go out either, the message says both.
        """
        if self._job_id is None or self._job_closed or self._cancel_sent:
            return
        try:
            self._send_cancel()
            self._cancel_sent = True
        except SessionError as cancel_error:
            raise SessionError(
                f"{error}; and the CANCEL could not be sent: {cancel_error}",
                code=error.code,
                frame=error.frame,
            ) from error

    def _next_frame(self, deadline: float, what: str = "frame", optional: bool = False) -> Any:
        """The next frame the printer sends.

        Frames that are not the one waited for are handled on the way: a
        DATA_ACK frees the window, a STATE and a PROGRESS are kept, and an
        error that aborts the job stops the session.  With `optional` the
        wait gives up quietly and returns nothing.
        """
        while True:
            if self._pending:
                frame = self._pending.pop(0)
                self._handle(frame)
                return frame
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if optional:
                    return None
                raise SessionError(f"no {what} within {self.timeout:.1f} s{self._note()}")
            try:
                data = self.link.recv(remaining)
            except LinkError as error:
                raise SessionError(f"the link failed while waiting for a {what}: {error}") from error
            if not data:
                continue
            self._pending.extend(self._decoder.feed(data))

    def _poll(self) -> None:
        """Take what the printer has already sent, without waiting for it."""
        try:
            data = self.link.recv(0.0)
        except LinkError as error:
            raise SessionError(f"the link failed: {error}") from error
        if not data:
            return
        self._pending.extend(self._decoder.feed(data))
        while self._pending:
            self._handle(self._pending.pop(0))

    def _handle(self, frame: Any) -> None:
        """Do what a frame from the printer means."""
        if frame.type == lpw1.T_DATA_ACK:
            self._outstanding = 0
            return
        if frame.type == lpw1.T_STATE:
            self.last_state = _decode(lpw1.T_STATE, frame.payload, "STATE frame")
            return
        if frame.type == lpw1.T_PROGRESS:
            self.last_progress = _decode(lpw1.T_PROGRESS, frame.payload, "PROGRESS frame")
            return
        if frame.type == lpw1.T_ERROR:
            body = _decode(lpw1.T_ERROR, frame.payload, "ERROR frame")
            if body["code"] in lpw1.JOB_ABORTING_ERRORS:
                name = lpw1.ERROR_NAMES.get(body["code"], str(body["code"]))
                message = f"the printer reported {name} ({body['code']}): {body['message']}"
                # The job has aborted: the host tells the printer to stop,
                # the way the golden vector `errors.hex` shows.
                try:
                    self._send_cancel()
                    self._cancel_sent = True
                except SessionError as cancel_error:
                    message += f"; and the CANCEL could not be sent: {cancel_error}"
                raise SessionError(message, code=body["code"], frame="ERROR")
            self.errors.append(body)
            return
        # A DEBUG frame and a frame of a type this host does not know are
        # left alone: `docs/PROTOCOL.md` says nothing about them.

    def _on_damage(self, code: int, message: str) -> None:
        """What the decoder has to say about the stream.

        Bytes that were skipped before the next magic are a warning: the
        stream is still readable and the job goes on.  A frame with a wrong
        checksum is not: the stream cannot be trusted after that, so the
        session stops and the printer is told to stop as well.
        """
        if message.startswith("skipped "):
            self.warnings.append(message)
            return
        raise SessionError(f"the printer sent a damaged frame: {message}", code=code)

    def _note(self) -> str:
        """What the printer said while the host was waiting."""
        if not self.errors:
            return ""
        said = "; ".join(
            f"{lpw1.ERROR_NAMES.get(error['code'], error['code'])} ({error['code']}): "
            f"{error['message']}"
            for error in self.errors
        )
        return f", after the printer reported {said}"

    # -- cancelling ----------------------------------------------------------

    def _cancel_now(self) -> bool:
        if self._cancelled:
            return True
        if self.cancel_check is None:
            return False
        try:
            return bool(self.cancel_check())
        except OSError:
            return False

    def _result(self, state: str) -> SessionResult:
        return SessionResult(
            job_id=self._job_id or 0,
            state=state,
            progress=self.last_progress,
            printer_state=self.last_state,
            errors=tuple(self.errors),
            warnings=tuple(self.warnings),
        )


def _swath_rows(capabilities: dict) -> int | None:
    """The rows the printer prints in one swath, when it says."""
    swath = capabilities.get("swath")
    if not isinstance(swath, dict):
        return None
    rows = swath.get("rows")
    if isinstance(rows, bool) or not isinstance(rows, int) or rows <= 0:
        return None
    return rows
