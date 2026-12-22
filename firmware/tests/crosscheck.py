#!/usr/bin/env python3
"""The cross-check of the C library against the reference codec.

The program encodes random frames with protocol/lpw1.py, reads them with the
C library (through crosscheck_reader, beside it) and compares them field by
field and byte for byte.  Then it does the same with damaged streams and says
where the two readers find a different number of frames and why.

The C refuses what the reference hands out: a type it does not know, a frame
in the wrong direction, a frame of another version and a frame that can never
fit in its buffer.  Those refusals are the only places where the two readers
may differ, and the program says so when they do.

    python3 firmware/tests/crosscheck.py --reader build/fw-host/tests/crosscheck_reader
"""
from __future__ import annotations

import argparse
import random
import re
import struct
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "protocol"))

import lpw1 as p  # noqa: E402

# The refusals of the C that the reference does not make.  Each of them is a
# rule of the C, listed in firmware/README.md.
REFUSED_TYPE = "unknown type"
REFUSED_DIRECTION = "wrong direction"
REFUSED_VERSION = "bad version"
REFUSED_BUFFER = "buffer too small"


# ---- the frames the reference encodes ----------------------------------------

def random_frames(rng: random.Random, count: int) -> list:
    """A frame of every type, with a random payload and random flags."""
    types = sorted(p.KNOWN_TYPES)
    frames = []
    for _ in range(count):
        type_ = rng.choice(types)
        payload = bytes(rng.getrandbits(8) for _ in range(rng.randint(0, 40)))
        frames.append(p.Frame(type_, rng.getrandbits(16), payload))
    return frames


def valid_frames(rng: random.Random, count: int) -> list:
    """A frame of every type whose payload is a valid body of that type."""
    frames = []
    for _ in range(count):
        kind = rng.randrange(7)
        job = rng.getrandbits(32)
        if kind == 0:
            body = p.encode_body(
                p.T_PAGE, job_id=job, page_no=rng.getrandbits(32), side=rng.randrange(2),
                tray=rng.randrange(4), plane_set=rng.randrange(2), width_px=rng.randrange(1, 5000),
                height_px=rng.randrange(1, 5000), plane_count=rng.randrange(1, 5))
            frames.append(p.Frame(p.T_PAGE, 0, body))
        elif kind == 1:
            rows = rng.randrange(1, 4)
            planes = rng.randrange(1, 3)
            width = rng.randrange(8, 128)
            data = bytes(rng.getrandbits(8) for _ in range(p.swath_data_bytes(rows, planes, width)))
            body = p.encode_body(p.T_SWATH, job_id=job, page_no=rng.getrandbits(32),
                                  row=rng.getrandbits(16), rows=rows, width_px=width,
                                  plane_count=planes, data=data)
            frames.append(p.Frame(p.T_SWATH, 0, body))
        elif kind == 2:
            body = p.encode_body(
                p.T_STATE, state=rng.randrange(4), tray=rng.randrange(4), media=rng.randrange(2),
                duplex=rng.randrange(2), media_present=rng.randrange(2), cover_open=rng.randrange(2),
                committed=rng.randrange(2), job_id=job, pages_completed=rng.getrandbits(32),
                error_code=rng.getrandbits(16))
            frames.append(p.Frame(p.T_STATE, 0, body))
        elif kind == 3:
            body = p.encode_body(p.T_PROGRESS, job_id=job, page_no=rng.getrandbits(32),
                                  side=rng.randrange(2), rows_done=rng.getrandbits(32),
                                  rows_total=rng.getrandbits(32))
            frames.append(p.Frame(p.T_PROGRESS, 0, body))
        elif kind == 4:
            body = p.encode_body(p.T_ERROR, job_id=job, code=rng.randrange(18),
                                  message=f"message {rng.getrandbits(16)}")
            frames.append(p.Frame(p.T_ERROR, 0, body))
        elif kind == 5:
            body = p.encode_body(p.T_DEBUG, channel=rng.randrange(256),
                                  text=f"text {rng.getrandbits(16)}")
            frames.append(p.Frame(p.T_DEBUG, 0, body))
        else:
            body = p.encode_hello({"protocol": 1, "model": "crosscheck", "dpi": [600, 600]})
            frames.append(p.Frame(p.T_HELLO, 0, body))
    return frames


def damaged_streams(rng: random.Random) -> list:
    """The streams the two readers are compared on: whole, and damaged."""
    job = p.encode_body(p.T_JOB_START, job_id=7)
    frame = p.encode(p.T_JOB_START, job)
    printer_frame = p.encode(p.T_DATA_ACK, job)

    streams = [("a whole frame", frame), ("two frames", frame + frame)]
    for garbage in (1, 5, 18):
        streams.append((f"{garbage} bytes of garbage",
                        bytes(rng.getrandbits(8) for _ in range(garbage)) + frame))
    streams.append(("half a frame", frame[: len(frame) // 2]))
    streams.append(("a frame one byte short", frame[:-1]))

    # a header that announces more than the protocol allows
    oversize = bytearray(frame)
    struct.pack_into("<I", oversize, 8, p.MAX_PAYLOAD + 1)
    streams.append(("an oversize header", bytes(oversize)))

    # a header that announces more than the buffer of the reader
    too_big = bytearray(frame)
    struct.pack_into("<I", too_big, 8, 1 << 20)
    streams.append(("a frame that does not fit", bytes(too_big)))

    # a type the printer does not know, with a good checksum
    unknown = bytearray(frame)
    unknown[5] = 0xEE
    struct.pack_into("<I", unknown, len(unknown) - 4, p.crc32(bytes(unknown[:-4])))
    streams.append(("an unknown type", bytes(unknown)))

    # a frame of another version
    version = bytearray(frame)
    version[4] = 2
    struct.pack_into("<I", version, len(version) - 4, p.crc32(bytes(version[:-4])))
    streams.append(("another version", bytes(version)))

    # a frame in the wrong direction
    streams.append(("a frame of the printer", printer_frame))

    # a magic inside a payload
    magic = p.encode(p.T_DEBUG, b"LPW1 inside")
    streams.append(("a magic in a payload", magic))

    # every single bit of a frame, turned over
    for bit in range(len(frame) * 8):
        damaged = bytearray(frame)
        damaged[bit // 8] ^= 1 << (7 - bit % 8)
        streams.append((f"bit {bit} of the frame", bytes(damaged)))
    return streams


# ---- what the reference says --------------------------------------------------

def python_view(frame: p.Frame) -> dict:
    """The type, the flags, the length, the fields and the bytes of a frame."""
    fields = {}
    if frame.type != p.T_HELLO:
        try:
            body = p.decode_body(frame.type, frame.payload)
        except p.ProtocolError:
            body = None
        if body:
            fields = {k: v for k, v in body.items() if isinstance(v, int) and not isinstance(v, bool)}
    return {
        "type": frame.type,
        "flags": frame.flags,
        "length": len(frame.payload),
        "payload": frame.payload,
        "fields": fields,
    }


def reference_stream(raw: bytes, chunk: int) -> list:
    """The frames the reference StreamDecoder finds in a stream."""
    decoder = p.StreamDecoder()
    frames = []
    for pos in range(0, len(raw), chunk):
        frames += decoder.feed(raw[pos : pos + chunk])
    return frames


# ---- what the C says ----------------------------------------------------------

def parse_frame(line: str) -> dict:
    match = re.match(
        r"FRAME offset=(\d+) type=(\d+) flags=(\d+) length=(\d+) fields=(.*) payload=([0-9a-f]*)", line)
    if match is None:
        raise SystemExit(f"crosscheck: the reader printed a frame I cannot read: {line}")
    fields = {}
    for field in match.group(5).split():
        name, value = field.split("=", 1)
        fields[name] = int(value)
    return {
        "offset": int(match.group(1)),
        "type": int(match.group(2)),
        "flags": int(match.group(3)),
        "length": int(match.group(4)),
        "payload": bytes.fromhex(match.group(6)),
        "fields": fields,
    }


def parse_damage(line: str) -> dict:
    match = re.match(r"DAMAGE offset=(\d+) status=(.*)$", line)
    if match is None:
        raise SystemExit(f"crosscheck: the reader printed damage I cannot read: {line}")
    return {"offset": int(match.group(1)), "status": match.group(2)}


def run_reader(reader: str, path: Path, extra: list) -> list:
    """The lines the reader prints."""
    result = subprocess.run([reader] + extra + [str(path)], capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(f"crosscheck: the reader failed: {result.stderr.strip()}")
    return result.stdout.splitlines()


# ---- the comparisons ------------------------------------------------------------

def compare_frames(want: list, got: list, name: str) -> list:
    """Two lists of frames, field by field and byte for byte."""
    problems = []
    if len(want) != len(got):
        problems.append(f"{name}: the C read {len(got)} frames, the reference {len(want)}")
    for index, (w, g) in enumerate(zip(want, got)):
        if g["type"] != w["type"]:
            problems.append(f"{name}: frame {index} is type {g['type']}, the reference {w['type']}")
        if g["flags"] != w["flags"]:
            problems.append(f"{name}: frame {index} has flags {g['flags']}, the reference {w['flags']}")
        if g["length"] != w["length"]:
            problems.append(f"{name}: frame {index} is {g['length']} bytes, the reference {w['length']}")
        if g["payload"] != w["payload"]:
            problems.append(f"{name}: frame {index} has other bytes than the reference")
        if set(g["fields"]) != set(w["fields"]):
            problems.append(f"{name}: frame {index} has the fields {sorted(g['fields'])}, "
                            f"the reference {sorted(w['fields'])}")
        for field, value in w["fields"].items():
            if field in g["fields"] and g["fields"][field] != value:
                problems.append(f"{name}: frame {index} has {field}={g['fields'][field]}, "
                                f"the reference {value}")
    return problems


def reference_keeps(raw: bytes, offset: int) -> bool:
    """Does the reference keep the frame that starts at this place?

    The reference checks the checksum and nothing else: a frame with a good
    checksum is kept, whatever its version or its type, and a frame with a
    bad checksum is lost.  A frame that is not complete yet is waited for.
    """
    if offset + 12 > len(raw):
        return False
    if raw[offset : offset + 4] != p.MAGIC:
        return False
    length = struct.unpack_from("<I", raw, offset + 8)[0]
    end = offset + 12 + length
    if length > p.MAX_PAYLOAD or end + 4 > len(raw):
        return False
    return p.crc32(raw[offset:end]) == struct.unpack_from("<I", raw, end)[0]


def compare_stream(raw: bytes, want: list, events: list, name: str) -> tuple:
    """The frames of a damaged stream, and the places the two readers differ.

    The C refuses what the reference hands out, and each refusal is a report
    the reader prints.  A refusal of a type, of a direction or of a version
    is a frame the reference kept and the C did not, unless the checksum of
    that frame is bad, in which case both readers lost it.  A refusal of a
    frame that does not fit is a frame the reference is still waiting for,
    so the C may find frames after it that the reference never reaches.

    It returns the problems it found and the refusals it saw, so that the
    program can say where the two readers found a different number of frames
    and why.
    """
    problems = []
    refusals = Counter()
    index = 0
    waiting = False
    for event in events:
        if event["kind"] == "frame":
            if index < len(want) and event["frame"]["type"] == want[index]["type"] \
                    and event["frame"]["payload"] == want[index]["payload"]:
                index += 1
            elif waiting:
                continue  # a frame the reference is still waiting for
            else:
                problems.append(f"{name}: the C read a frame at {event['frame']['offset']} "
                                f"that the reference did not read")
        else:
            status = event["status"]
            if status == REFUSED_BUFFER:
                waiting = True  # the reference is still waiting for the frame
                refusals[status] += 1
            elif status in (REFUSED_TYPE, REFUSED_DIRECTION, REFUSED_VERSION):
                if reference_keeps(raw, event["offset"]):
                    index += 1  # the reference kept the frame the C refused
                    refusals[status] += 1
    if index != len(want):
        problems.append(f"{name}: the reference read {len(want)} frames, the C {index} of them")
    return problems, refusals


# ---- the program ------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reader", required=True, help="the crosscheck_reader to run")
    parser.add_argument("--frames", type=int, default=1000,
                        help="how many random frames to compare")
    parser.add_argument("--seed", type=int, default=20261222, help="the seed of the random frames")
    args = parser.parse_args()

    rng = random.Random(args.seed)
    problems = []
    refused = Counter()
    compared_frames = 0

    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "frames.bin"

        # the frames, read one by one
        frames = random_frames(rng, args.frames) + valid_frames(rng, args.frames)
        path.write_bytes(b"".join(p.encode(f.type, f.payload, f.flags) for f in frames))
        got = [parse_frame(line) for line in run_reader(args.reader, path, []) if line.startswith("FRAME ")]
        want = [python_view(f) for f in frames]
        problems += compare_frames(want, got, "the frames")
        compared_frames += len(frames)

        # the streams, damaged
        streams = damaged_streams(rng)
        records = b"".join(struct.pack("<I", len(raw)) + raw for _, raw in streams)
        path.write_bytes(records)

        for chunk in (1, 3, 7, 0):
            for direction in ("any", "host"):
                lines = run_reader(args.reader, path, ["--stream", "--direction", direction]
                                   + (["--chunk", str(chunk)] if chunk else []))
                events = []
                current = None
                for line in lines:
                    if line.startswith("STREAM "):
                        current = []
                        events.append(current)
                    elif line.startswith("FRAME "):
                        current.append({"kind": "frame", "frame": parse_frame(line)})
                    elif line.startswith("DAMAGE "):
                        current.append({"kind": "damage", **parse_damage(line)})
                for (name, raw), stream_events in zip(streams, events):
                    want_frames = [python_view(f) for f in reference_stream(raw, chunk or len(raw) or 1)]
                    found, refusals = compare_stream(
                        raw, want_frames, stream_events,
                        f"the stream {name} in chunks of {chunk or 'all'} ({direction})")
                    problems += found
                    refused.update(refusals)

    print(f"crosscheck: {compared_frames} frames and {len(streams)} streams compared")
    if refused:
        print("crosscheck: the C refused frames the reference kept: "
              + ", ".join(f"{count} of {status}" for status, count in sorted(refused.items())))
    if problems:
        for problem in problems[:40]:
            print(f"crosscheck: {problem}")
        print(f"crosscheck: {len(problems)} difference(s)")
        return 1
    print("crosscheck: the C library and the reference agree")
    return 0


if __name__ == "__main__":
    sys.exit(main())
