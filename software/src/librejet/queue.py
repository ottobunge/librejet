"""A print queue: a directory of waiting jobs.

Every job in the queue has a record `<id>.json` and its framed stream
`<id>.lpw` in the queue's directory.  The record is small: the version of
the record, the id of the job, the profile it was built for, the file it
came from, the time it was added and its state.

The jobs are served first in first out, one printer at a time.  The ids are
never repeated: the last id that was handed out is kept in `last-id` in the
queue's directory, and the next id is one more than the highest id in use,
so a queue that is opened again does not give a job an id that was used
before.  A record is written in one step, so that a reader never sees half
of it.

The states are `waiting`, `sending`, `done`, `failed` and `cancelled`.

Standard library only.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .session import read_job, rewrite_job_id

__all__ = ["JobRecord", "Queue", "QueueError", "STATES"]

STATES = ("waiting", "sending", "done", "failed", "cancelled")
RECORD_VERSION = 1


class QueueError(RuntimeError):
    """A queue that cannot be used, or a job the queue does not hold."""


@dataclass(frozen=True)
class JobRecord:
    """What the queue knows about one job."""

    id: int
    profile: str
    source: str
    time: str
    state: str

    def as_dict(self) -> dict:
        return {
            "version": RECORD_VERSION,
            "id": self.id,
            "profile": self.profile,
            "source": self.source,
            "time": self.time,
            "state": self.state,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "JobRecord":
        if not isinstance(data, dict):
            raise QueueError("the job record is not a JSON object")
        version = data.get("version")
        if version != RECORD_VERSION:
            raise QueueError(f"the job record has the version {version!r}, not {RECORD_VERSION}")
        try:
            record = cls(
                id=int(data["id"]),
                profile=str(data["profile"]),
                source=str(data["source"]),
                time=str(data["time"]),
                state=str(data["state"]),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise QueueError(f"the job record is not readable: {error}") from error
        if record.state not in STATES:
            raise QueueError(f"the job {record.id} is {record.state!r}, which is not a state")
        return record

    def describe(self) -> str:
        return (
            f"{self.id:>6}  {self.state:<9}  {self.time}  {self.profile}  {self.source}"
        )


def _now() -> str:
    """The time of a job, in UTC, to the second."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class Queue:
    """A directory of waiting jobs."""

    def __init__(self, directory: str | os.PathLike[str]) -> None:
        self.directory = Path(directory)

    # -- the files ------------------------------------------------------------

    def _ensure(self) -> None:
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise QueueError(f"{self.directory}: {error}") from error

    def record_path(self, job_id: int) -> Path:
        return self.directory / f"{job_id}.json"

    def job_path(self, job_id: int) -> Path:
        return self.directory / f"{job_id}.lpw"

    @property
    def _last_id_path(self) -> Path:
        return self.directory / "last-id"

    # -- the ids --------------------------------------------------------------

    def last_id(self) -> int:
        """The last id the queue handed out, 0 when it never did.

        The file holds one number.  When it is there and cannot be read,
        that is an error the operator has to see: a queue that cannot tell
        which ids it gave out must not hand the same id out twice.
        """
        path = self._last_id_path
        try:
            text = path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return 0
        except OSError as error:
            raise QueueError(f"{path}: {error}") from error
        try:
            return int(text)
        except ValueError as error:
            raise QueueError(f"{path}: {text!r} is not a job id") from error

    def _write_last_id(self, job_id: int) -> None:
        self._write_file(self._last_id_path, f"{job_id}\n")

    def _next_id(self) -> int:
        """The id of the next job: one more than the highest one in use."""
        highest = self.last_id()
        for record in self.records():
            highest = max(highest, record.id)
        return highest + 1

    # -- the jobs -------------------------------------------------------------

    def add(self, job: str | os.PathLike[str], profile: str) -> JobRecord:
        """Put a job in the queue and give it an id of its own.

        The job is copied into the queue's directory, so the queue does not
        depend on the file it came from, and every frame of the copy carries
        the id the queue gave it.
        """
        self._ensure()
        source = Path(job)
        try:
            data = source.read_bytes()
        except OSError as error:
            raise QueueError(f"{source}: {error}") from error
        plan = read_job(data)
        job_id = self._next_id()
        try:
            self.job_path(job_id).write_bytes(rewrite_job_id(plan, job_id))
        except OSError as error:
            raise QueueError(f"{self.job_path(job_id)}: {error}") from error
        record = JobRecord(
            id=job_id,
            profile=str(profile),
            source=str(source),
            time=_now(),
            state="waiting",
        )
        self._write(record)
        self._write_last_id(job_id)
        return record

    def records(self) -> list[JobRecord]:
        """Every job of the queue, first in first out."""
        if not self.directory.is_dir():
            return []
        out: list[JobRecord] = []
        for path in sorted(self.directory.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except OSError as error:
                raise QueueError(f"{path}: {error}") from error
            except ValueError as error:
                raise QueueError(f"{path}: the job record is not JSON: {error}") from error
            out.append(JobRecord.from_dict(data))
        out.sort(key=lambda record: (record.time, record.id))
        return out

    def get(self, job_id: int) -> JobRecord:
        """The record of one job."""
        path = self.record_path(job_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as error:
            raise QueueError(f"the queue holds no job {job_id}") from error
        except OSError as error:
            raise QueueError(f"{path}: {error}") from error
        except ValueError as error:
            raise QueueError(f"{path}: the job record is not JSON: {error}") from error
        return JobRecord.from_dict(data)

    def next_waiting(self) -> JobRecord | None:
        """The job that is served next, when there is one."""
        for record in self.records():
            if record.state == "waiting":
                return record
        return None

    def set_state(self, job_id: int, state: str) -> JobRecord:
        """Move a job to another state."""
        if state not in STATES:
            raise QueueError(f"a job cannot be {state}")
        record = self.get(job_id)
        record = JobRecord(
            id=record.id,
            profile=record.profile,
            source=record.source,
            time=record.time,
            state=state,
        )
        self._write(record)
        return record

    def cancel(self, job_id: int) -> JobRecord:
        """Cancel a job that is waiting or being sent."""
        record = self.get(job_id)
        if record.state in ("done", "failed", "cancelled"):
            raise QueueError(f"the job {job_id} is {record.state} and cannot be cancelled")
        return self.set_state(job_id, "cancelled")

    def _write(self, record: JobRecord) -> None:
        path = self.record_path(record.id)
        self._write_file(path, json.dumps(record.as_dict(), indent=2) + "\n")

    def _write_file(self, path: Path, text: str) -> None:
        """Write a file in one step, so that a reader never sees half of it.

        The text goes to a file beside the one it replaces and that file
        takes its place with `os.replace`, which is atomic on a POSIX file
        system.
        """
        temporary = path.with_name(f".{path.name}.new")
        try:
            temporary.write_text(text, encoding="utf-8")
            os.replace(temporary, path)
        except OSError as error:
            try:
                temporary.unlink()
            except OSError:
                pass
            raise QueueError(f"{path}: {error}") from error
