#!/usr/bin/env python3
"""Regenerate the golden vectors in protocol/golden/ from the reference codec.

Run after changing the protocol on purpose:

    python3 protocol/generate_golden.py

The committed vectors are then the authority: a codec change that alters
them fails `tests/test_lpw1.py` until the vectors are regenerated on
purpose and reviewed in the diff.
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import lpw1 as p  # noqa: E402

GOLDEN = HERE / "golden"
GOLDEN.mkdir(exist_ok=True)

W = 4961  # A4 width at 600 dpi
H = 7016  # A4 height at 600 dpi
ROWS = 50  # the printer's native swath height in the reference capabilities
SW = 2  # rows per swath in the vectors: small, so the vectors stay readable

CAPABILITIES = {
    "protocol": 1,
    "model": "librejet-ref",
    "serial": "LJ-000001",
    "firmware": {"name": "lpfw", "version": "0.1.0", "commit": "0000000"},
    "kind": "inkjet",
    "colors": [["K"], ["K", "C", "M", "Y"]],
    "duplex": {"binding": "long_edge", "back_transform": "mirror_x"},
    "planes": ["K", "C", "M", "Y"],
    "dpi": [600, 600],
    "swath": {"kind": "raster", "rows": ROWS},
    "page": {"width_px": W, "height_px": H},
    "printable": {"x0": 60, "y0": 120, "width": 4800, "height": 6600},
    "bits_per_pixel": 1,
    "planes_interleaved": True,
    "trays": [{"id": 1, "name": "tray-1"}, {"id": 2, "name": "manual"}],
}


class Conversation:
    """A little builder: every method appends one frame and returns self."""

    def __init__(self) -> None:
        self.frames: list[p.Frame] = []
        self.rng = random.Random(20261220)

    def raw(self, type_: int, payload: bytes = b"") -> "Conversation":
        self.frames.append(p.Frame(type_, 0, payload))
        return self

    def job(self, type_: int, job: int) -> "Conversation":
        return self.raw(type_, p.encode_body(type_, job_id=job))

    def hello(self, capabilities: dict | None) -> "Conversation":
        return self.raw(p.T_HELLO, b"" if capabilities is None else p.encode_hello(capabilities))

    def page(self, job: int, page: int, side: int, plane_set: int, tray: int = 1) -> "Conversation":
        planes = p.plane_count(plane_set)
        return self.raw(
            p.T_PAGE,
            p.encode_body(
                p.T_PAGE,
                job_id=job,
                page_no=page,
                side=side,
                tray=tray,
                plane_set=plane_set,
                width_px=W,
                height_px=H,
                plane_count=planes,
            ),
        )

    def swath(self, job: int, page: int, row: int, planes: int, rows: int = SW) -> "Conversation":
        data = self.rng.randbytes(p.swath_data_bytes(rows, planes, W))
        return self.raw(
            p.T_SWATH,
            p.encode_body(
                p.T_SWATH,
                job_id=job,
                page_no=page,
                row=row,
                rows=rows,
                width_px=W,
                plane_count=planes,
                data=data,
            ),
        )

    def state(self, **fields: int) -> "Conversation":
        return self.raw(p.T_STATE, p.encode_body(p.T_STATE, **fields))

    def progress(self, **fields: int) -> "Conversation":
        return self.raw(p.T_PROGRESS, p.encode_body(p.T_PROGRESS, **fields))

    def error(self, job: int, code: int, message: str) -> "Conversation":
        return self.raw(p.T_ERROR, p.encode_body(p.T_ERROR, job_id=job, code=code, message=message))

    def debug(self, channel: int, text: str) -> "Conversation":
        return self.raw(p.T_DEBUG, p.encode_body(p.T_DEBUG, channel=channel, text=text))


def describe(frame: p.Frame) -> dict:
    entry: dict = {"type": frame.name}
    if frame.type == p.T_HELLO and frame.payload:
        entry["capabilities"] = p.decode_hello(frame.payload)
    elif frame.type == p.T_SWATH:
        body = p.decode_body(p.T_SWATH, frame.payload)
        entry["body"] = {k: v for k, v in body.items() if k != "data"}
        entry["data"] = p.data_digest(body["data"])
    elif frame.type != p.T_HELLO:
        entry["body"] = p.decode_body(frame.type, frame.payload)
    return entry


def to_hex_text(raw: bytes) -> str:
    """Hex with an 8-digit byte offset per 16-byte line: readable and diffable."""
    return "".join(
        f"{offset:08x}  " + " ".join(f"{byte:02x}" for byte in raw[offset : offset + 16]) + "\n"
        for offset in range(0, len(raw), 16)
    )


def from_hex_text(text: str) -> bytes:
    out = bytearray()
    for line in text.splitlines():
        parts = line.split()
        if len(parts) > 1 and len(parts[0]) == 8 and all(c in "0123456789abcdef" for c in parts[0]):
            parts = parts[1:]
        if parts:
            out += bytes.fromhex("".join(parts))
    return bytes(out)


VECTORS: dict[str, list[p.Frame]] = {
    # the host probes, the printer answers with its capabilities document
    "hello": Conversation().hello(None).hello(CAPABILITIES).frames,
    # one mono page, two swaths, one acknowledge, the job is committed
    "job_k_simplex": Conversation()
    .job(p.T_JOB_START, 7)
    .page(7, 1, p.SIDE_FRONT, p.PLANE_SET_K)
    .swath(7, 1, 0, 1)
    .job(p.T_DATA_ACK, 7)
    .swath(7, 1, SW, 1)
    .progress(job_id=7, page_no=1, side=0, rows_done=2 * SW, rows_total=H)
    .job(p.T_JOB_END, 7)
    .job(p.T_COMMIT, 7)
    .frames,
    # a CMYK page printed on both sides, printer status frames interleaved
    "job_cmyk_duplex": Conversation()
    .job(p.T_JOB_START, 9)
    .page(9, 1, p.SIDE_FRONT, p.PLANE_SET_CMYK)
    .swath(9, 1, 0, 4)
    .state(state=p.S_PRINTING, tray=1, duplex=1, media_present=1, job_id=9)
    .swath(9, 1, SW, 4)
    .page(9, 1, p.SIDE_BACK, p.PLANE_SET_CMYK)
    .swath(9, 1, 2 * SW, 4)
    .job(p.T_DATA_ACK, 9)
    .swath(9, 1, 3 * SW, 4)
    .job(p.T_JOB_END, 9)
    .progress(job_id=9, page_no=1, side=1, rows_done=4 * SW, rows_total=H)
    .job(p.T_COMMIT, 9)
    .state(state=p.S_IDLE, tray=1, duplex=1, committed=1, job_id=9, pages_completed=1)
    .frames,
    # error reporting in ASCII and UTF-8, a cancellation, debug output
    "errors": Conversation()
    .job(p.T_JOB_START, 3)
    .error(3, p.E_NO_MEDIA, "no paper in tray 1")
    .job(p.T_CANCEL, 3)
    .error(3, p.E_JAM, "papier bloqué à l'entrée")
    .debug(1, "state=error")
    .error(3, p.E_UNSUPPORTED, "plane set 5")
    .frames,
    "empty": [],
}


def main() -> None:
    expected: dict = {}
    for name, frames in VECTORS.items():
        raw = b"".join(p.encode(f.type, f.payload, f.flags) for f in frames)
        (GOLDEN / f"{name}.hex").write_text(to_hex_text(raw), encoding="utf-8")
        expected[f"{name}.hex"] = {"frames": [describe(f) for f in frames]}
    (GOLDEN / "expected.json").write_text(json.dumps(expected, indent=1, ensure_ascii=False) + "\n")
    print(f"wrote {len(expected)} vectors to {GOLDEN}")


if __name__ == "__main__":
    main()
