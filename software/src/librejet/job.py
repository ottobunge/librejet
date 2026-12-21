"""Building an LPW-1 job.

A job is the frame sequence the printer is sent: `JOB_START`, the `PAGE`
header, one `SWATH` per band of the page, `JOB_END` and `COMMIT`.  The
payloads are built by the reference codec (`protocol/lpw1.py`), so they are
exactly what the printer expects.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from .lpw1 import lpw1
from .machine import Machine
from .raster import Raster
from .swath import cut


@dataclass(frozen=True)
class Job:
    """A job, ready to be sent to the printer."""

    job_id: int
    page_no: int
    side: int
    tray: int
    plane_set: int
    width_px: int
    height_px: int
    swath_rows: int
    frames: tuple[bytes, ...]

    def stream(self) -> bytes:
        """The job as one stream of framed bytes."""
        return b"".join(self.frames)

    def describe(self) -> list[str]:
        """One line per frame, for `--dry-run`."""
        lines: list[str] = []
        for raw in self.frames:
            frame, _ = lpw1.decode(raw)
            body = lpw1.decode_body(frame.type, frame.payload)
            if frame.type == lpw1.T_SWATH:
                fields = " ".join(f"{name}={value}" for name, value in body.items() if name != "data")
                lines.append(f"SWATH {fields} bytes={len(body['data'])}")
            else:
                fields = " ".join(f"{name}={value}" for name, value in body.items())
                lines.append(f"{frame.name} {fields}")
        return lines


def build_job(
    machine: Machine,
    planes: Mapping[str, Raster],
    job_id: int = 1,
    page_no: int = 1,
    side: int = lpw1.SIDE_FRONT,
    tray: int = 1,
    swath_rows: int | None = None,
) -> Job:
    """Build the job for one page.

    `planes` holds the colour planes of the page by ink; they are packed in the
    order of the protocol's plane set.  They must be exactly the size of the
    machine's page: the host does not scale a page, and it does not place a
    smaller one either, so a page of any other size is refused here.
    """
    if not planes:
        raise ValueError("a job needs at least one plane")
    if not 0 <= job_id <= 0xFFFFFFFF:
        raise ValueError(f"the job id {job_id} is outside 0 to 4294967295")
    if tray != 0 and tray not in machine.trays:
        raise ValueError(
            f"{machine.name} takes the trays {list(machine.trays)}, and 0 to leave "
            f"the choice to the printer, not {tray}"
        )
    plane_set = machine.plane_set(planes)
    order = machine.plane_order(plane_set)
    missing = [ink for ink in order if ink not in planes]
    if missing:
        raise ValueError(f"the page has no plane for {missing}")
    ordered = [planes[ink] for ink in order]

    width_px = ordered[0].width
    height_px = ordered[0].height
    if (width_px, height_px) != (machine.page_width_px, machine.page_height_px):
        raise ValueError(
            f"the page is {width_px}x{height_px}, "
            f"{machine.name} prints {machine.page_width_px}x{machine.page_height_px}"
        )
    if swath_rows is None:
        swath_rows = machine.swath_rows
    if not 1 <= swath_rows <= machine.swath_rows:
        raise ValueError(
            f"a swath of {swath_rows} rows is not one the head prints: "
            f"it fires 1 to {machine.swath_rows} rows in a pass"
        )

    frames: list[bytes] = []
    frames.append(lpw1.encode(lpw1.T_JOB_START, lpw1.encode_body(lpw1.T_JOB_START, job_id=job_id)))
    frames.append(
        lpw1.encode(
            lpw1.T_PAGE,
            lpw1.encode_body(
                lpw1.T_PAGE,
                job_id=job_id,
                page_no=page_no,
                side=side,
                tray=tray,
                plane_set=plane_set,
                width_px=width_px,
                height_px=height_px,
                plane_count=lpw1.plane_count(plane_set),
            ),
        )
    )
    for band in cut(ordered, swath_rows):
        frames.append(
            lpw1.encode(
                lpw1.T_SWATH,
                lpw1.encode_body(
                    lpw1.T_SWATH,
                    job_id=job_id,
                    page_no=page_no,
                    row=band.row,
                    rows=band.rows,
                    width_px=width_px,
                    plane_count=len(ordered),
                    data=band.data,
                ),
            )
        )
    frames.append(lpw1.encode(lpw1.T_JOB_END, lpw1.encode_body(lpw1.T_JOB_END, job_id=job_id)))
    frames.append(lpw1.encode(lpw1.T_COMMIT, lpw1.encode_body(lpw1.T_COMMIT, job_id=job_id)))
    return Job(
        job_id=job_id,
        page_no=page_no,
        side=side,
        tray=tray,
        plane_set=plane_set,
        width_px=width_px,
        height_px=height_px,
        swath_rows=swath_rows,
        frames=tuple(frames),
    )
