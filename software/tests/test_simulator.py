"""The firmware simulator, driven with the reference codec.

`lpw1-sim` is the printer's end of the LPW-1 wire: it is fed the frames of a
host and it answers like a printer.  The tests here feed it the golden
vectors of `protocol/golden/` and check what the document and the codec say
the printer must do:

- the answer to the probe of the host is the capabilities document;
- the pages of a job are written on the commit, and they are the pages the
  golden vector was generated from, bit for bit;
- every frame the printer sends is one the decoder of the reference codec
  accepts and one the protocol lets a printer send;
- a frame with a broken checksum, a truncated frame and a frame of a type the
  protocol does not define each get the error the document asks for;
- a cancelled job writes no page.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import simulator
from librejet.lpw1 import lpw1
from librejet.repo import repo_root

GOLDEN = repo_root() / "protocol" / "golden"

# The plane names of the protocol, in the order of the plane sets.
PLANE_NAMES = ("K", "C", "M", "Y")


# ---- the golden vectors -------------------------------------------------------


def golden_frames(name: str) -> list[Any]:
    """The frames of a golden vector, in the order they were recorded."""
    text = (GOLDEN / f"{name}.hex").read_text(encoding="utf-8")
    raw = bytearray()
    for line in text.splitlines():
        parts = line.split()
        if parts and len(parts[0]) == 8 and all(c in "0123456789abcdef" for c in parts[0]):
            parts = parts[1:]  # the offset of the line
        if parts:
            raw += bytes.fromhex("".join(parts))
    return list(lpw1.iter_frames(bytes(raw)))


def host_frames(frames: list[Any]) -> list[Any]:
    """The frames of a recording the host sends.

    A golden vector is a recording of a whole conversation, so it holds the
    frames of the printer as well.  Only the frames the host sends are part of
    the job.
    """
    return [frame for frame in frames if frame.type in lpw1.HOST_TO_PRINTER]


def capabilities() -> dict:
    """The capabilities of the reference printer, from the golden probe."""
    return lpw1.decode_hello(golden_frames("hello")[1].payload)


def expected_pages(frames: list[Any]) -> list[dict]:
    """The pages of a job, from the frames of a recording."""
    pages: list[dict] = []
    current: dict | None = None
    for frame in frames:
        if frame.type == lpw1.T_PAGE:
            header = lpw1.decode_body(lpw1.T_PAGE, frame.payload)
            current = {
                "page_no": header["page_no"],
                "side": header["side"],
                "plane_count": header["plane_count"],
                "width_px": header["width_px"],
                "row_bytes": lpw1.row_bytes(header["width_px"]),
                "swaths": [],
            }
            pages.append(current)
        elif frame.type == lpw1.T_SWATH and current is not None:
            current["swaths"].append(lpw1.decode_body(lpw1.T_SWATH, frame.payload))
    return pages


def plane_bytes(page: dict) -> list[bytes]:
    """The bytes of every plane of a page, from the swaths of the recording.

    The planes of a swath are interleaved row by row, which is what the
    capabilities of the reference printer say (`planes_interleaved`).
    """
    planes = [bytearray() for _ in range(page["plane_count"])]
    for swath in page["swaths"]:
        for index in range(swath["rows"]):
            for plane in range(page["plane_count"]):
                offset = (index * page["plane_count"] + plane) * page["row_bytes"]
                planes[plane] += swath["data"][offset : offset + page["row_bytes"]]
    return [bytes(plane) for plane in planes]


def pbm(width: int, raster: bytes) -> bytes:
    """The binary PBM (P4) of a plane."""
    rows = len(raster) // lpw1.row_bytes(width)
    return f"P4\n{width} {rows}\n".encode("ascii") + raster


def error_codes(replies: list[Any]) -> list[int]:
    """The codes of the ERROR frames the printer sent."""
    return [
        lpw1.decode_body(lpw1.T_ERROR, reply.payload)["code"]
        for reply in replies
        if reply.type == lpw1.T_ERROR
    ]


# ---- the simulator ------------------------------------------------------------


@pytest.fixture(scope="module")
def binary() -> Path:
    """The firmware simulator, built once for the tests of this module."""
    reason = simulator.unavailable_reason()
    if reason is not None:
        pytest.skip(reason)
    return simulator.build_simulator()


def run_job(binary: Path, out_dir: Path, frames: list[Any]) -> list[Any]:
    """Feed the frames of a job to the simulator, one frame at a time.

    A frame of the reference codec and a string of bytes are both accepted.
    """
    with simulator.Simulator(capabilities(), out_dir, binary=binary) as sim:
        for frame in frames:
            if isinstance(frame, bytes):
                sim.send(frame)
            else:
                sim.send(lpw1.encode(frame.type, frame.payload, frame.flags))
        return sim.finish()


# ---- the tests ----------------------------------------------------------------


def test_the_printer_answers_the_probe_with_its_capabilities(binary, tmp_path):
    """The host probes with an empty HELLO; the printer answers with its
    capabilities document (docs/PROTOCOL.md, HELLO)."""
    with simulator.Simulator(capabilities(), tmp_path / "pages", binary=binary) as sim:
        sim.send_frame(lpw1.T_HELLO)
        replies = sim.finish()

    assert len(replies) == 1
    assert replies[0].type == lpw1.T_HELLO
    assert replies[0].payload == lpw1.encode_hello(capabilities())


def test_the_printer_answers_before_the_host_sends_the_next_frame(binary, tmp_path):
    """The printer answers a frame while the job is going on: it does not
    wait for the end of the stream."""
    with simulator.Simulator(capabilities(), tmp_path / "pages", binary=binary) as sim:
        sim.send_frame(lpw1.T_HELLO)
        replies = sim.drain(2.0)
        assert [reply.type for reply in replies] == [lpw1.T_HELLO]


def test_the_pages_of_the_golden_job_are_written_bit_for_bit(binary, tmp_path):
    """The pages the printer wrote are the pages the golden file was
    generated from."""
    frames = golden_frames("job_k_simplex")
    out = tmp_path / "pages"
    with simulator.Simulator(capabilities(), out, binary=binary) as sim:
        for frame in host_frames(frames):
            sim.send(lpw1.encode(frame.type, frame.payload, frame.flags))
        sim.finish()
        assert sim.stderr_text() == ""

    pages = expected_pages(frames)
    assert len(pages) == 1
    page = pages[0]
    names = list(PLANE_NAMES[: page["plane_count"]])
    rasters = plane_bytes(page)

    written = sorted(path.name for path in out.glob("*.pbm"))
    assert written == sorted(
        f"page-{page['page_no']:04d}-side-{page['side']}-{name}.pbm" for name in names
    )
    for name, raster in zip(names, rasters):
        path = out / f"page-{page['page_no']:04d}-side-{page['side']}-{name}.pbm"
        assert path.read_bytes() == pbm(page["width_px"], raster)

    document = json.loads((out / "pages.json").read_text(encoding="utf-8"))
    assert document["job_id"] == 7
    assert len(document["pages"]) == 1
    entry = document["pages"][0]
    assert entry["page_no"] == page["page_no"]
    assert entry["side"] == page["side"]
    assert entry["width_px"] == page["width_px"]
    assert [plane["plane"] for plane in entry["planes"]] == names
    for plane, raster in zip(entry["planes"], rasters):
        assert plane["digest"] == lpw1.data_digest(raster)
    assert entry["digest"] == lpw1.data_digest(b"".join(rasters))
    assert document["digest"] == lpw1.data_digest(b"".join(rasters))


def test_the_digest_of_the_swaths_is_the_digest_of_the_golden_file(binary, tmp_path):
    """The digest of the data of a swath is the one the golden file records:
    the printer received the bytes of the vector, bit for bit."""
    frames = golden_frames("job_k_simplex")
    out = tmp_path / "pages"
    run_job(binary, out, host_frames(frames))

    expected = json.loads((GOLDEN / "expected.json").read_text(encoding="utf-8"))
    wanted = [frame["data"] for frame in expected["job_k_simplex.hex"]["frames"] if "data" in frame]
    assert wanted, "the golden file holds no digest"

    document = json.loads((out / "pages.json").read_text(encoding="utf-8"))
    swaths = document["pages"][0]["swaths"]
    assert [swath["digest"] for swath in swaths] == wanted


def test_the_pages_of_the_golden_cmyk_job_are_written_bit_for_bit(binary, tmp_path):
    """The four planes of a page, and the two sides of it, are written too."""
    frames = golden_frames("job_cmyk_duplex")
    out = tmp_path / "pages"
    run_job(binary, out, host_frames(frames))

    pages = expected_pages(frames)
    assert [page["side"] for page in pages] == [0, 1]
    for page in pages:
        names = list(PLANE_NAMES[: page["plane_count"]])
        rasters = plane_bytes(page)
        for name, raster in zip(names, rasters):
            path = out / f"page-{page['page_no']:04d}-side-{page['side']}-{name}.pbm"
            assert path.read_bytes() == pbm(page["width_px"], raster)

    document = json.loads((out / "pages.json").read_text(encoding="utf-8"))
    assert len(document["pages"]) == 2
    assert document["digest"] == lpw1.data_digest(
        b"".join(b"".join(plane_bytes(page)) for page in pages)
    )


@pytest.mark.parametrize("vector", ["job_k_simplex", "job_cmyk_duplex", "hello"])
def test_every_reply_is_a_frame_a_printer_may_send(binary, tmp_path, vector):
    """Every frame the printer sends is one the reference decoder accepts and
    one the protocol lets a printer send."""
    frames = golden_frames(vector)
    replies = run_job(binary, tmp_path / "pages", host_frames(frames))

    assert replies
    for reply in replies:
        assert reply.type in lpw1.PRINTER_TO_HOST
        if reply.type == lpw1.T_HELLO:
            lpw1.decode_hello(reply.payload)
        else:
            lpw1.decode_body(reply.type, reply.payload)


def test_the_printer_is_idle_again_after_the_commit(binary, tmp_path):
    """The COMMIT is answered with a state that says the printer is idle and
    that the job is committed (docs/PROTOCOL.md, job_cmyk_duplex.hex)."""
    frames = golden_frames("job_k_simplex")
    replies = run_job(binary, tmp_path / "pages", host_frames(frames))

    states = [
        lpw1.decode_body(lpw1.T_STATE, reply.payload)
        for reply in replies
        if reply.type == lpw1.T_STATE
    ]
    assert states, "the printer did not say what state it is in"
    assert states[-1]["state"] == lpw1.S_IDLE
    assert states[-1]["committed"] == 1
    assert states[-1]["job_id"] == 7
    assert states[-1]["pages_completed"] == 1
    assert states[0]["state"] == lpw1.S_PRINTING


def test_a_frame_with_a_broken_checksum_is_answered_with_the_error_of_the_document(
    binary, tmp_path
):
    """A frame whose checksum does not match is reported with E_CRC
    (docs/PROTOCOL.md, Checksum)."""
    frame = bytearray(lpw1.encode(lpw1.T_JOB_START, lpw1.encode_body(lpw1.T_JOB_START, job_id=7)))
    frame[-1] ^= 0xFF

    with simulator.Simulator(capabilities(), tmp_path / "pages", binary=binary) as sim:
        sim.send(bytes(frame))
        replies = sim.finish()

    assert lpw1.E_CRC in error_codes(replies)


def test_a_truncated_frame_is_answered_with_the_error_of_the_document(binary, tmp_path):
    """A frame the stream ends in the middle of is reported with E_PROTOCOL
    (docs/PROTOCOL.md, Decoding: `truncated frame`)."""
    frame = lpw1.encode(lpw1.T_JOB_START, lpw1.encode_body(lpw1.T_JOB_START, job_id=7))

    with simulator.Simulator(capabilities(), tmp_path / "pages", binary=binary) as sim:
        sim.send(frame[:10])
        replies = sim.finish()

    assert lpw1.E_PROTOCOL in error_codes(replies)


def test_a_frame_of_an_unknown_type_is_answered_with_the_error_of_the_document(
    binary, tmp_path
):
    """A frame of a type the protocol does not define is reported with
    E_UNSUPPORTED (docs/DECISIONS.md, D5)."""
    with simulator.Simulator(capabilities(), tmp_path / "pages", binary=binary) as sim:
        sim.send(lpw1.encode(0x7E, b"what is this"))
        replies = sim.finish()

    assert lpw1.E_UNSUPPORTED in error_codes(replies)


def test_a_frame_that_announces_more_than_the_limit_is_refused(binary, tmp_path):
    """A frame that announces a payload above the limit of the protocol is
    refused with E_OVERFLOW (docs/PROTOCOL.md, Frame format)."""
    frame = bytearray(lpw1.encode(lpw1.T_JOB_START, lpw1.encode_body(lpw1.T_JOB_START, job_id=7)))
    frame[8:12] = (lpw1.MAX_PAYLOAD + 1).to_bytes(4, "little")

    with simulator.Simulator(capabilities(), tmp_path / "pages", binary=binary) as sim:
        sim.send(bytes(frame))
        replies = sim.finish()

    assert lpw1.E_OVERFLOW in error_codes(replies)


def test_a_page_the_printer_cannot_print_is_refused(binary, tmp_path):
    """A page of a plane set the printer does not have is refused with
    E_UNSUPPORTED (docs/PROTOCOL.md, PAGE)."""
    page = lpw1.encode_body(
        lpw1.T_PAGE,
        job_id=7,
        page_no=1,
        side=lpw1.SIDE_FRONT,
        tray=1,
        plane_set=5,
        width_px=4961,
        height_px=7016,
        plane_count=1,
    )
    with simulator.Simulator(capabilities(), tmp_path / "pages", binary=binary) as sim:
        sim.send(lpw1.encode(lpw1.T_JOB_START, lpw1.encode_body(lpw1.T_JOB_START, job_id=7)))
        sim.send(lpw1.encode(lpw1.T_PAGE, page))
        replies = sim.finish()

    assert lpw1.E_UNSUPPORTED in error_codes(replies)


def test_a_cancelled_job_writes_no_page(binary, tmp_path):
    """A job the host cancels is not printed and writes nothing
    (docs/DECISIONS.md, D1)."""
    frames = golden_frames("job_k_simplex")
    out = tmp_path / "pages"
    with simulator.Simulator(capabilities(), out, binary=binary) as sim:
        for frame in host_frames(frames):
            if frame.type == lpw1.T_COMMIT:
                continue
            sim.send(lpw1.encode(frame.type, frame.payload, frame.flags))
        sim.send(lpw1.encode(lpw1.T_CANCEL, lpw1.encode_body(lpw1.T_CANCEL, job_id=7)))
        sim.send(lpw1.encode(lpw1.T_COMMIT, lpw1.encode_body(lpw1.T_COMMIT, job_id=7)))
        replies = sim.finish()

    assert list(out.glob("*.pbm")) == []
    assert not (out / "pages.json").exists()
    states = [
        lpw1.decode_body(lpw1.T_STATE, reply.payload)
        for reply in replies
        if reply.type == lpw1.T_STATE
    ]
    assert states[-1]["state"] == lpw1.S_IDLE
    assert states[-1]["committed"] == 0


def test_the_printer_acknowledges_the_swaths_of_a_full_window(binary, tmp_path):
    """The printer answers with a DATA_ACK when the window of the protocol is
    full (docs/PROTOCOL.md, Flow control)."""
    frames = [
        lpw1.encode(lpw1.T_JOB_START, lpw1.encode_body(lpw1.T_JOB_START, job_id=3)),
        lpw1.encode(
            lpw1.T_PAGE,
            lpw1.encode_body(
                lpw1.T_PAGE,
                job_id=3,
                page_no=1,
                side=lpw1.SIDE_FRONT,
                tray=1,
                plane_set=lpw1.PLANE_SET_K,
                width_px=64,
                height_px=64,
                plane_count=1,
            ),
        ),
    ]
    for row in range(lpw1.WINDOW_SWATHS):
        frames.append(
            lpw1.encode(
                lpw1.T_SWATH,
                lpw1.encode_body(
                    lpw1.T_SWATH,
                    job_id=3,
                    page_no=1,
                    row=row,
                    rows=1,
                    width_px=64,
                    plane_count=1,
                    data=bytes(lpw1.row_bytes(64)),
                ),
            )
        )

    replies = run_job(binary, tmp_path / "pages", frames)
    acks = [reply for reply in replies if reply.type == lpw1.T_DATA_ACK]
    assert len(acks) == 1
    assert lpw1.decode_body(lpw1.T_DATA_ACK, acks[0].payload)["job_id"] == 3
