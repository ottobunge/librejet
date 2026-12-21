"""Tests for protocol/lpw1.py, the LPW-1 reference codec.  Run: task test"""
from __future__ import annotations

import json
import random
import struct
import sys
import zlib
from pathlib import Path
from typing import Callable

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import lpw1 as p  # noqa: E402

GOLDEN = HERE.parent / "golden"


def caps(**over):
    cap = {
        "protocol": 1,
        "model": "test-printer",
        "serial": "T-1",
        "firmware": {"name": "fw", "version": "0"},
        "kind": "inkjet",
        "colors": [["K"], ["K", "C", "M", "Y"]],
        "planes": ["K", "C", "M", "Y"],
        "dpi": [600, 600],
        "swath": {"kind": "raster", "rows": 50},
        "page": {"width_px": 4961, "height_px": 7016},
        "printable": {"x0": 60, "y0": 120, "width": 4800, "height": 6600},
        "bits_per_pixel": 1,
        "planes_interleaved": True,
        "trays": [{"id": 1, "name": "tray-1"}],
        "duplex": {"binding": "long_edge", "back_transform": "mirror_y"},
    }
    cap.update(over)
    return cap


# ---- framing ---------------------------------------------------------------
def test_crc_reference_vector():
    # The standard check value of CRC-32.
    assert p.crc32(b"123456789") == 0xCBF43926


def test_frame_layout_byte_for_byte():
    raw = p.encode(p.T_JOB_START, b"\x2a\x00\x00\x00")
    assert raw == b"LPW1" + bytes([1, p.T_JOB_START, 0, 0]) + struct.pack("<I", 4) + b"\x2a\x00\x00\x00" + struct.pack(
        "<I", zlib.crc32(raw[:16])
    )
    assert len(raw) == 20


def test_flags_are_little_endian_and_round_trip():
    raw = p.encode(p.T_DEBUG, b"x", flags=0x0102)
    assert raw[6:8] == b"\x02\x01"
    frame, end = p.decode(raw)
    assert (frame.type, frame.flags, frame.payload, end) == (p.T_DEBUG, 0x0102, b"x", len(raw))


@pytest.mark.parametrize("typ", sorted(p.KNOWN_TYPES))
def test_round_trip_every_type(typ):
    raw = p.encode(typ, b"\x00\x01\xff")
    frame, end = p.decode(raw)
    assert frame.type == typ and frame.payload == b"\x00\x01\xff" and end == len(raw)
    assert frame.name == p.TYPE_NAMES[typ]


def test_crc_mismatch_is_reported_as_crc():
    raw = bytearray(p.encode(p.T_COMMIT, b"\x01\x00\x00\x00"))
    raw[13] ^= 0x40
    with pytest.raises(p.ProtocolError) as info:
        p.decode(bytes(raw))
    assert info.value.code == p.E_CRC and not info.value.truncated


def test_bad_magic_and_version():
    raw = bytearray(p.encode(p.T_COMMIT, b"\x00\x00\x00\x00"))
    raw[0] = 0x58
    with pytest.raises(p.ProtocolError):
        p.decode(bytes(raw))
    raw = bytearray(p.encode(p.T_COMMIT, b"\x00\x00\x00\x00"))
    raw[4] = 2
    with pytest.raises(p.ProtocolError):
        p.decode(bytes(raw))


def test_truncated_frame_is_flagged():
    raw = p.encode(p.T_PAGE, b"\x00" * 20)
    for cut in range(1, len(raw)):
        with pytest.raises(p.ProtocolError) as info:
            p.decode(raw[:-cut])
        assert info.value.truncated


def test_empty_payload_frame_is_legal():
    raw = p.encode(p.T_HELLO)
    assert len(raw) == 16
    assert p.decode(raw)[0].payload == b""


def test_payload_limit_is_enforced():
    with pytest.raises(ValueError):
        p.encode(p.T_SWATH, b"\x00" * (p.MAX_PAYLOAD + 1))


def test_iter_frames_stops_at_damage():
    good = p.encode(p.T_COMMIT, b"\x01\x00\x00\x00")
    bad = bytearray(good)
    bad[-1] ^= 0xFF
    stream = bytes(bad) + good
    with pytest.raises(p.ProtocolError):
        list(p.iter_frames(stream))
    assert len(list(p.iter_frames(good + good + good))) == 3


def _collect(errors: list) -> "Callable[[int, str], None]":
    return lambda code, message: errors.append((code, message))


def test_stream_decoder_splits_and_resyncs():
    errors = []
    dec = p.StreamDecoder(_collect(errors))
    a = p.encode(p.T_JOB_START, b"\x07\x00\x00\x00")
    b = p.encode(p.T_DATA_ACK, b"\x07\x00\x00\x00")
    garbage = b"\x00\x11LPW"  # a false start that must not be taken for a header
    out: list[p.Frame] = []
    stream = garbage + a + b
    for i in range(0, len(stream), 3):
        out += dec.feed(stream[i : i + 3])
    assert [f.type for f in out] == [p.T_JOB_START, p.T_DATA_ACK]
    assert errors and errors[0][0] == p.E_PROTOCOL and dec.buffered == 0


def test_stream_decoder_skips_a_damaged_frame():
    errors = []
    dec = p.StreamDecoder(_collect(errors))
    a = bytearray(p.encode(p.T_JOB_START, b"\x07\x00\x00\x00"))
    a[14] ^= 0x01  # damage the payload after the crc was computed
    b = p.encode(p.T_JOB_END, b"\x07\x00\x00\x00")
    out = dec.feed(bytes(a) + b)
    assert [f.type for f in out] == [p.T_JOB_END]
    assert errors[0][0] == p.E_CRC  # then the wreck is skipped and the next frame decodes


# ---- payloads --------------------------------------------------------------
def test_page_layout_is_twenty_bytes_little_endian():
    body = p.encode_body(
        p.T_PAGE, job_id=7, page_no=2, side=1, tray=1, plane_set=1, width_px=4961, height_px=7016, plane_count=4
    )
    assert len(body) == 20
    assert body[0:4] == b"\x07\x00\x00\x00"
    assert body[8:12] == bytes([1, 1, 1, 0])
    assert body[12:14] == struct.pack("<H", 4961)
    assert body[14:16] == struct.pack("<H", 7016)
    assert body[16:18] == struct.pack("<H", 4)
    assert body[18:20] == b"\x00\x00"
    back = p.decode_body(p.T_PAGE, body)
    assert back["job_id"] == 7 and back["side"] == 1 and back["plane_count"] == 4 and back["reserved"] == 0


def test_swath_header_and_data_round_trip():
    data = bytes(range(256)) * 4
    body = p.encode_body(p.T_SWATH, job_id=1, page_no=1, row=100, rows=4, width_px=512, plane_count=4, data=data)
    assert body[:20] == struct.pack("<IIIHHHH", 1, 1, 100, 4, 512, 4, 64)
    assert len(body) == p.SWATH_HEADER_SIZE + len(data) == 20 + 1024
    back = p.decode_body(p.T_SWATH, body)
    assert back["data"] == data and back["row_bytes"] == 64 and back["row"] == 100


def test_swath_data_length_is_checked():
    body = p.encode_body(p.T_SWATH, job_id=1, page_no=1, row=0, rows=2, width_px=8, plane_count=1, data=b"\xa5" * 3)
    with pytest.raises(p.ProtocolError):
        p.decode_body(p.T_SWATH, body)


def test_job_frames_are_four_bytes():
    for typ in (p.T_JOB_START, p.T_JOB_END, p.T_COMMIT, p.T_CANCEL, p.T_DATA_ACK):
        body = p.encode_body(typ, job_id=0xDEADBEEF)
        assert len(body) == 4 and p.decode_body(typ, body) == {"job_id": 0xDEADBEEF}


def test_state_layout():
    body = p.encode_body(
        p.T_STATE, state=p.S_PRINTING, tray=1, duplex=1, committed=1, job_id=9, pages_completed=2, error_code=0
    )
    assert len(body) == 20
    back = p.decode_body(p.T_STATE, body)
    assert back["state"] == 1 and back["tray"] == 1 and back["duplex"] == 1 and back["committed"] == 1
    assert back["job_id"] == 9 and back["pages_completed"] == 2 and back["error_code"] == 0 and back["media"] == 0


def test_progress_layout():
    body = p.encode_body(p.T_PROGRESS, job_id=5, page_no=1, side=0, rows_done=150, rows_total=7016)
    assert len(body) == 20
    assert p.decode_body(p.T_PROGRESS, body)["rows_done"] == 150


def test_error_message_is_utf8_with_length():
    body = p.encode_body(p.T_ERROR, job_id=3, code=p.E_JAM, message="papier bloqué à l'entrée")
    back = p.decode_body(p.T_ERROR, body)
    assert back["code"] == p.E_JAM and back["message"] == "papier bloqué à l'entrée" and back["job_id"] == 3
    with pytest.raises(p.ProtocolError):
        p.decode_body(p.T_ERROR, body[:-1])


def test_debug_channel_and_text():
    body = p.encode_body(p.T_DEBUG, channel=3, text="hello")
    assert p.decode_body(p.T_DEBUG, body) == {"channel": 3, "text": "hello"}


def test_wrong_payload_size_is_rejected():
    with pytest.raises(p.ProtocolError):
        p.decode_body(p.T_STATE, b"\x00" * 19)
    with pytest.raises(p.ProtocolError):
        p.decode_body(p.T_PAGE, b"\x00" * 21)


# ---- bit packing -----------------------------------------------------------
def test_pack_row_is_msb_first_with_zero_padding():
    assert p.pack_row([1, 0, 0, 0, 0, 0, 0, 0, 0, 1]) == b"\x80\x40"
    assert p.unpack_row(b"\x80\x40", 10) == [1, 0, 0, 0, 0, 0, 0, 0, 0, 1]
    assert p.pack_row([0] * 9) == b"\x00\x00"
    assert p.unpack_row(p.pack_row([i % 2 for i in range(37)]), 37) == [i % 2 for i in range(37)]


def test_row_bytes_formula():
    assert p.row_bytes(8) == 1 and p.row_bytes(9) == 2 and p.row_bytes(4961) == 621 and p.row_bytes(4800) == 600
    assert p.swath_data_bytes(50, 4, 4961) == 50 * 4 * 621


# ---- capabilities ----------------------------------------------------------
def test_hello_round_trip_keeps_json():
    cap = caps()
    raw = p.encode(p.T_HELLO, p.encode_hello(cap))
    frame, _ = p.decode(raw)
    assert p.decode_hello(frame.payload) == cap


def test_capabilities_validation_rejects_missing_and_wrong():
    p.validate_capabilities(caps())  # accepts a complete document
    p.validate_capabilities(caps(duplex=False))  # simplex is legal
    bad = caps()
    del bad["dpi"]
    with pytest.raises(p.ProtocolError):
        p.validate_capabilities(bad)
    with pytest.raises(p.ProtocolError):
        p.validate_capabilities(caps(protocol=2))
    with pytest.raises(p.ProtocolError):
        p.validate_capabilities(caps(bits_per_pixel=8))
    with pytest.raises(p.ProtocolError):
        p.validate_capabilities(caps(planes=["K", "K"]))
    with pytest.raises(p.ProtocolError):
        p.validate_capabilities(caps(duplex={"binding": "spiral"}))
    with pytest.raises(p.ProtocolError):
        p.decode_hello(b"\x10\x00\x00\x00{}")


# ---- page / swath rules ----------------------------------------------------
def test_page_rules():
    good = {"side": 0, "tray": 1, "plane_set": 1, "plane_count": 4, "width_px": 4961, "height_px": 7016}
    p.validate_page(good, caps())
    p.validate_page({**good, "tray": 0}, caps())  # 0 = printer default tray
    cases = {
        "side": ({"side": 2}, p.E_PROTOCOL),
        "plane_set": ({"plane_set": 5}, p.E_UNSUPPORTED),
        "plane_count": ({"plane_count": 1}, p.E_PROTOCOL),
        "width": ({"width_px": 0}, p.E_UNSUPPORTED),
        "width2": ({"width_px": 4962}, p.E_UNSUPPORTED),
        "height": ({"height_px": 7017}, p.E_UNSUPPORTED),
        "tray": ({"tray": 9}, p.E_UNSUPPORTED),
    }
    for name, (patch, code) in cases.items():
        with pytest.raises(p.ProtocolError) as info:
            p.validate_page({**good, **patch}, caps())
        assert info.value.code == code, name
    with pytest.raises(p.ProtocolError) as info:
        p.validate_page({**good, "side": 1}, caps(duplex=False))
    assert info.value.code == p.E_UNSUPPORTED
    with pytest.raises(p.ProtocolError) as info:
        p.validate_page(good, caps(planes=["K"]))
    assert info.value.code == p.E_UNSUPPORTED


def test_swath_rules():
    page = {"job_id": 1, "page_no": 1, "width_px": 4961, "plane_count": 4, "height_px": 7016}
    good = {"job_id": 1, "page_no": 1, "row": 0, "rows": 50, "width_px": 4961, "plane_count": 4, "row_bytes": 621}
    p.validate_swath(good, page)
    for patch in (
        {"job_id": 2},
        {"page_no": 2},
        {"width_px": 4800, "row_bytes": 600},
        {"plane_count": 1},
        {"rows": 0},
        {"row": 7000},
        {"row_bytes": 620},
    ):
        with pytest.raises(p.ProtocolError):
            p.validate_swath({**good, **patch}, page)
    p.validate_swath({**good, "row": 6966}, page)  # exactly reaches the last row


# ---- golden vectors --------------------------------------------------------
# The vectors are hex text (offset, then 16 bytes per line) so that a change
# to the protocol shows up in a diff and can be reviewed.
import generate_golden as g  # noqa: E402

def golden_files():
    return sorted(GOLDEN.glob("*.hex"))


def load_golden(name: str) -> bytes:
    return g.from_hex_text((GOLDEN / name).read_text(encoding="utf-8"))


def test_hex_text_round_trip():
    raw = bytes(range(256)) + b"LPW1\x01"
    text = g.to_hex_text(raw)
    assert text.startswith("00000000  00 01 02 03 04 05 06 07 08 09 0a 0b 0c 0d 0e 0f\n")
    assert g.from_hex_text(text) == raw
    assert g.from_hex_text(g.to_hex_text(b"")) == b""


def test_golden_vectors_exist_and_decode():
    files = golden_files()
    assert files, "protocol/golden is empty: run python3 protocol/generate_golden.py"
    expected = json.loads((GOLDEN / "expected.json").read_text())
    for path in files:
        raw = load_golden(path.name)
        frames = list(p.iter_frames(raw))
        spec = expected[path.name]
        assert len(frames) == len(spec["frames"]), path.name
        # re-encoding the decoded frames reproduces the file byte for byte
        rebuilt = b"".join(p.encode(f.type, f.payload) for f in frames)
        assert rebuilt == raw, path.name
        for frame, want in zip(frames, spec["frames"]):
            assert frame.name == want["type"], (path.name, frame.name, want["type"])
            if frame.type == p.T_HELLO and frame.payload:
                assert p.decode_hello(frame.payload) == want["capabilities"]
            elif frame.type == p.T_SWATH:
                body = p.decode_body(p.T_SWATH, frame.payload)
                assert {k: v for k, v in body.items() if k != "data"} == want["body"]
                assert p.data_digest(body["data"]) == want["data"]
            elif frame.type != p.T_HELLO:  # the host's probe is an empty HELLO
                assert p.decode_body(frame.type, frame.payload) == want["body"], (path.name, frame.name)


def golden_capabilities() -> dict:
    """The printer's capabilities document, from the hello vector."""
    (probe, answer) = list(p.iter_frames(load_golden("hello.hex")))
    assert probe.type == p.T_HELLO and probe.payload == b""
    assert answer.type == p.T_HELLO
    return p.decode_hello(answer.payload)


def test_golden_job_is_a_valid_conversation():
    """The golden job respects every rule the printer enforces."""
    raw = load_golden("job_cmyk_duplex.hex")
    frames = list(p.iter_frames(raw))
    hello = golden_capabilities()
    p.validate_capabilities(hello)
    pages = []
    swaths = 0
    current = None
    for frame in frames[1:]:
        body = p.decode_body(frame.type, frame.payload)
        if frame.type == p.T_PAGE:
            p.validate_page(body, hello)
            current = body
            pages.append(body)
        elif frame.type == p.T_SWATH:
            assert current is not None
            p.validate_swath(body, current)
            swaths += 1
    assert len(pages) == 2 and swaths == 4
