"""LPW-1 wire protocol: reference encoder and decoder.

Standard library only.  docs/PROTOCOL.md is the normative text; this module
is the reference implementation that the host software and the firmware
simulator are tested against (protocol/golden/).
"""
from __future__ import annotations

import hashlib
import json
import struct
import zlib
from typing import Any, Callable, Iterable, NamedTuple

MAGIC = b"LPW1"
VERSION = 1
HEADER = struct.Struct("<4sBBHI")  # magic, version, type, flags, length
CRC32 = struct.Struct("<I")
HEADER_SIZE = HEADER.size  # 12
FRAME_OVERHEAD = HEADER_SIZE + CRC32.size  # 16
MAX_PAYLOAD = 1 << 24  # frames with a larger payload are refused

# ---- frame types -----------------------------------------------------------
T_HELLO = 0x01
T_PAGE = 0x02
T_SWATH = 0x04
T_JOB_START = 0x06
T_JOB_END = 0x08
T_COMMIT = 0x0A
T_CANCEL = 0x0C
T_STATE = 0x10
T_PROGRESS = 0x12
T_ERROR = 0x14
T_DATA_ACK = 0x16
T_DEBUG = 0x18

TYPE_NAMES = {
    T_HELLO: "HELLO",
    T_PAGE: "PAGE",
    T_SWATH: "SWATH",
    T_JOB_START: "JOB_START",
    T_JOB_END: "JOB_END",
    T_COMMIT: "COMMIT",
    T_CANCEL: "CANCEL",
    T_STATE: "STATE",
    T_PROGRESS: "PROGRESS",
    T_ERROR: "ERROR",
    T_DATA_ACK: "DATA_ACK",
    T_DEBUG: "DEBUG",
}
KNOWN_TYPES = frozenset(TYPE_NAMES)
HOST_TO_PRINTER = frozenset(
    {T_HELLO, T_PAGE, T_SWATH, T_JOB_START, T_JOB_END, T_COMMIT, T_CANCEL, T_DEBUG}
)
PRINTER_TO_HOST = frozenset({T_HELLO, T_STATE, T_PROGRESS, T_ERROR, T_DATA_ACK, T_DEBUG})

# ---- error codes -----------------------------------------------------------
E_CRC = 1
E_PROTOCOL = 2
E_BUSY = 3
E_NO_MEDIA = 4
E_JAM = 5
E_COVER_OPEN = 6
E_UNSUPPORTED = 7
E_OVERFLOW = 8
E_TRANSPORT = 9
E_SENSOR = 10
E_HEAD = 11
E_MOTOR = 12
E_TEMP = 13
E_HW = 14
E_MEMORY = 15
E_FUSER = 16
E_IO = 17

ERROR_NAMES = {
    E_CRC: "CRC",
    E_PROTOCOL: "PROTOCOL",
    E_BUSY: "BUSY",
    E_NO_MEDIA: "NO_MEDIA",
    E_JAM: "JAM",
    E_COVER_OPEN: "COVER_OPEN",
    E_UNSUPPORTED: "UNSUPPORTED",
    E_OVERFLOW: "OVERFLOW",
    E_TRANSPORT: "TRANSPORT",
    E_SENSOR: "SENSOR",
    E_HEAD: "HEAD",
    E_MOTOR: "MOTOR",
    E_TEMP: "TEMP",
    E_HW: "HW",
    E_MEMORY: "MEMORY",
    E_FUSER: "FUSER",
    E_IO: "IO",
}
JOB_ABORTING_ERRORS = frozenset({E_NO_MEDIA, E_JAM, E_COVER_OPEN, E_SENSOR, E_HEAD, E_MOTOR, E_TEMP, E_MEMORY, E_FUSER, E_IO})

# ---- states ----------------------------------------------------------------
S_IDLE = 0
S_PRINTING = 1
S_OFFLINE = 2
S_ERROR = 3
STATE_NAMES = {S_IDLE: "idle", S_PRINTING: "printing", S_OFFLINE: "offline", S_ERROR: "error"}

# ---- page / swath constants ------------------------------------------------
PLANE_SET_K = 0
PLANE_SET_CMYK = 1
PLANE_SETS = {PLANE_SET_K: ("K",), PLANE_SET_CMYK: ("K", "C", "M", "Y")}
SIDE_FRONT = 0
SIDE_BACK = 1
WINDOW_SWATHS = 16  # swaths the host may have outstanding before a DATA_ACK
BITS_PER_PIXEL = 1

# ---- payload layouts (little-endian) --------------------------------------
JOB_FIELDS = (("job_id", "I"),)
PAGE_FIELDS = (
    ("job_id", "I"),
    ("page_no", "I"),
    ("side", "B"),
    ("tray", "B"),
    ("plane_set", "B"),
    ("reserved", "B"),
    ("width_px", "H"),
    ("height_px", "H"),
    ("plane_count", "H"),
    ("reserved2", "H"),
)
SWATH_FIELDS = (
    ("job_id", "I"),
    ("page_no", "I"),
    ("row", "I"),
    ("rows", "H"),
    ("width_px", "H"),
    ("plane_count", "H"),
    ("row_bytes", "H"),
)
STATE_FIELDS = (
    ("state", "B"),
    ("tray", "B"),
    ("media", "B"),
    ("duplex", "B"),
    ("media_present", "B"),
    ("cover_open", "B"),
    ("committed", "B"),
    ("reserved", "B"),
    ("job_id", "I"),
    ("pages_completed", "I"),
    ("error_code", "I"),
)
PROGRESS_FIELDS = (("job_id", "I"), ("page_no", "I"), ("side", "I"), ("rows_done", "I"), ("rows_total", "I"))
ERROR_FIELDS = (("job_id", "I"), ("code", "H"), ("msg_len", "H"))
DEBUG_FIELDS = (("channel", "B"),)

_VARIABLE = object()


class ProtocolError(ValueError):
    """A frame or payload that violates the protocol.  `code` is an LPW-1 error code."""

    def __init__(self, message: str, code: int = E_PROTOCOL, truncated: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.truncated = truncated


class Frame(NamedTuple):
    type: int
    flags: int
    payload: bytes

    @property
    def name(self) -> str:
        return TYPE_NAMES.get(self.type, f"0x{self.type:02x}")


def crc32(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def encode(type_: int, payload: bytes = b"", flags: int = 0) -> bytes:
    if not 0 <= type_ <= 0xFF:
        raise ValueError(f"frame type out of range: {type_}")
    if not 0 <= flags <= 0xFFFF:
        raise ValueError(f"flags out of range: {flags}")
    if len(payload) > MAX_PAYLOAD:
        raise ValueError(f"payload too large: {len(payload)}")
    header = HEADER.pack(MAGIC, VERSION, type_, flags, len(payload))
    return header + payload + CRC32.pack(crc32(header + payload))


def decode(buf: Any, offset: int = 0) -> tuple[Frame, int]:
    """Decode one frame from `buf` starting at `offset`.

    Returns (frame, offset just past the frame).  Raises ProtocolError: with
    `truncated=True` when the buffer holds only part of a frame, E_CRC for a
    checksum mismatch, E_PROTOCOL for a bad magic, version or size.
    """
    end = len(buf)
    if offset < 0 or offset > end:
        raise ProtocolError(f"offset out of range: {offset}")
    if offset + HEADER_SIZE > end:
        raise ProtocolError("truncated header", truncated=True)
    magic, version, type_, flags, length = HEADER.unpack_from(buf, offset)
    if magic != MAGIC:
        raise ProtocolError(f"bad magic {bytes(magic)!r} at offset {offset}")
    if version != VERSION:
        raise ProtocolError(f"unsupported version {version}")
    body_end = offset + HEADER_SIZE + length
    frame_end = body_end + CRC32.size
    if frame_end > end:
        raise ProtocolError("truncated frame", truncated=True)
    body = bytes(buf[offset:body_end])
    (crc,) = CRC32.unpack_from(buf, body_end)
    if crc != crc32(body):
        raise ProtocolError(f"crc mismatch at offset {offset}", E_CRC)
    return Frame(type_, flags, bytes(buf[offset + HEADER_SIZE:body_end])), frame_end


def iter_frames(buf: Any) -> Iterator[Frame]:
    """Yield every frame in `buf`; stop at the first damaged or truncated frame."""
    pos = 0
    while pos < len(buf):
        frame, pos = decode(buf, pos)
        yield frame


class StreamDecoder:
    """Incremental frame reader for a byte stream (serial, socket).

    `feed` returns the complete frames received so far.  Damaged input is
    reported through `on_error(code, message)` and skipped, re-synchronising
    on the next magic, so a transport glitch never wedges the reader.
    """

    def __init__(self, on_error: Callable[[int, str], None] | None = None) -> None:
        self._buf = bytearray()
        self._on_error = on_error

    @property
    def buffered(self) -> int:
        return len(self._buf)

    def _report(self, code: int, message: str) -> None:
        if self._on_error is not None:
            self._on_error(code, message)

    def feed(self, data: bytes) -> list[Frame]:
        self._buf += data
        frames: list[Frame] = []
        pos = 0
        size = len(self._buf)
        while True:
            if size - pos < HEADER_SIZE:
                break
            idx = self._buf.find(MAGIC, pos)
            if idx < 0:
                pos = max(pos, size - (len(MAGIC) - 1))
                break
            if idx > pos:
                self._report(E_PROTOCOL, f"skipped {idx - pos} byte(s) before magic")
                pos = idx
            if size - pos < HEADER_SIZE:
                break  # the header has not arrived yet
            _, _, type_, _, length = HEADER.unpack_from(self._buf, pos)
            frame_end = pos + HEADER_SIZE + length + CRC32.size
            if length > MAX_PAYLOAD:
                self._report(E_PROTOCOL, f"oversized frame ({length} bytes) dropped")
                pos += HEADER_SIZE
                continue
            if frame_end > size:
                break
            (crc,) = CRC32.unpack_from(self._buf, frame_end - CRC32.size)
            if crc != crc32(self._buf[pos:frame_end - CRC32.size]):
                self._report(E_CRC, f"crc mismatch at stream offset {pos}")
                pos += 1
                continue
            payload = bytes(self._buf[pos + HEADER_SIZE:frame_end - CRC32.size])
            frames.append(Frame(type_, 0, payload))
            pos = frame_end
        del self._buf[:pos]
        return frames


# ---- fixed payloads --------------------------------------------------------
def _pack(fields: tuple, values: dict) -> bytes:
    """Pack a fixed payload; fields the caller omits are sent as zero."""
    return struct.pack("<" + "".join(fmt for _, fmt in fields), *(values.get(n, 0) for n, _ in fields))


def _unpack(fields: tuple, data: Any) -> dict:
    size = struct.calcsize("<" + "".join(fmt for _, fmt in fields))
    if len(data) != size:
        raise ProtocolError(f"payload is {len(data)} bytes, expected {size}")
    return dict(zip((n for n, _ in fields), struct.unpack("<" + "".join(fmt for _, fmt in fields), data)))


def encode_body(type_: int, **fields: Any) -> bytes:
    """Encode the fixed part of a payload (SWATH data goes in `data`)."""
    if type_ == T_PAGE:
        return _pack(PAGE_FIELDS, fields)
    if type_ == T_SWATH:
        fields = {**fields, "row_bytes": fields.get("row_bytes", row_bytes(fields["width_px"]))}
        return _pack(SWATH_FIELDS, fields) + bytes(fields.get("data", b""))
    if type_ in (T_JOB_START, T_JOB_END, T_COMMIT, T_CANCEL, T_DATA_ACK):
        return _pack(JOB_FIELDS, fields)
    if type_ == T_STATE:
        return _pack(STATE_FIELDS, fields)
    if type_ == T_PROGRESS:
        return _pack(PROGRESS_FIELDS, fields)
    if type_ == T_ERROR:
        msg = str(fields.get("message", "")).encode("utf-8")
        return _pack(ERROR_FIELDS, {**fields, "msg_len": len(msg)}) + msg
    if type_ == T_DEBUG:
        return _pack(DEBUG_FIELDS, fields) + str(fields.get("text", "")).encode("utf-8")
    raise ProtocolError(f"no fixed layout for type 0x{type_:02x}")


SWATH_HEADER_SIZE = struct.calcsize("<IIIHHHH")  # 20: job_id, page_no, row, rows, width_px, plane_count, row_bytes
JOB_PAYLOAD_SIZE = struct.calcsize("<I")  # 4


def decode_body(type_: int, payload: Any) -> dict:
    """Decode a payload into a dict.  SWATH data is returned under `data`."""
    payload = bytes(payload)
    if type_ == T_PAGE:
        return _unpack(PAGE_FIELDS, payload)
    if type_ == T_SWATH:
        head = _unpack(SWATH_FIELDS, payload[:SWATH_HEADER_SIZE])
        data = payload[SWATH_HEADER_SIZE:]
        expected = head["rows"] * head["plane_count"] * head["row_bytes"]
        if len(data) != expected:
            raise ProtocolError(f"swath carries {len(data)} data bytes, header says {expected}")
        return {**head, "data": data}
    if type_ in (T_JOB_START, T_JOB_END, T_COMMIT, T_CANCEL, T_DATA_ACK):
        return _unpack(JOB_FIELDS, payload)
    if type_ == T_STATE:
        return _unpack(STATE_FIELDS, payload)
    if type_ == T_PROGRESS:
        return _unpack(PROGRESS_FIELDS, payload)
    if type_ == T_ERROR:
        head = _unpack(ERROR_FIELDS, payload[: struct.calcsize("<IHH")])
        msg = payload[struct.calcsize("<IHH"):]
        if len(msg) != head["msg_len"]:
            raise ProtocolError("error message length mismatch")
        return {"job_id": head["job_id"], "code": head["code"], "message": msg.decode("utf-8", "replace")}
    if type_ == T_DEBUG:
        if len(payload) < 1:
            raise ProtocolError("debug payload empty")
        return {"channel": payload[0], "text": payload[1:].decode("utf-8", "replace")}
    raise ProtocolError(f"no fixed layout for type 0x{type_:02x}")


def row_bytes(width_px: int, bits: int = BITS_PER_PIXEL) -> int:
    """Bytes occupied by one row of one plane."""
    return (width_px * bits + 7) // 8


def swath_data_bytes(rows: int, plane_count: int, width_px: int) -> int:
    return rows * plane_count * row_bytes(width_px)


def pack_row(bits: Iterable[int]) -> bytes:
    """Pack 0/1 values MSB first (bit 7 of byte 0 is pixel 0); padding bits are 0."""
    vals = bytes(1 if b else 0 for b in bits)
    out = bytearray((len(vals) + 7) // 8)
    for i, v in enumerate(vals):
        if v:
            out[i >> 3] |= 0x80 >> (i & 7)
    return bytes(out)


def unpack_row(data: Any, count: int) -> list[int]:
    data = bytes(data)
    return [(data[i >> 3] >> (7 - (i & 7))) & 1 for i in range(count)]


# ---- HELLO / capabilities --------------------------------------------------
def encode_hello(capabilities: dict) -> bytes:
    doc = json.dumps(capabilities, separators=(",", ":"), sort_keys=False, ensure_ascii=False)
    raw = doc.encode("utf-8")
    if len(raw) > 0xFFFFFFFF:
        raise ValueError("capabilities document too large")
    return struct.pack("<I", len(raw)) + raw


def decode_hello(payload: Any) -> dict:
    payload = bytes(payload)
    if len(payload) < 4:
        raise ProtocolError("hello payload too short")
    (n,) = struct.unpack_from("<I", payload)
    if len(payload) != 4 + n:
        raise ProtocolError("hello length mismatch")
    return json.loads(payload[4:].decode("utf-8"))


REQUIRED_CAPABILITIES = (
    "protocol",
    "model",
    "serial",
    "firmware",
    "kind",
    "colors",
    "planes",
    "dpi",
    "swath",
    "page",
    "printable",
    "bits_per_pixel",
    "planes_interleaved",
    "trays",
    "duplex",
)


def validate_capabilities(cap: dict) -> None:
    for key in REQUIRED_CAPABILITIES:
        if key not in cap:
            raise ProtocolError(f"capabilities: missing {key!r}")
    if cap["protocol"] != VERSION:
        raise ProtocolError(f"capabilities: protocol {cap['protocol']} != {VERSION}")
    if cap["kind"] not in ("inkjet", "laser"):
        raise ProtocolError(f"capabilities: unknown kind {cap['kind']!r}")
    planes = cap["planes"]
    if not planes or len(set(planes)) != len(planes) or any(p not in ("K", "C", "M", "Y") for p in planes):
        raise ProtocolError(f"capabilities: bad planes {planes!r}")
    if not cap["colors"]:
        raise ProtocolError("capabilities: colors must not be empty")
    dpi = cap["dpi"]
    if not (isinstance(dpi, list) and len(dpi) == 2 and all(isinstance(v, int) and v > 0 for v in dpi)):
        raise ProtocolError("capabilities: dpi must be [xdpi, ydpi]")
    page = cap["page"]
    for key in ("width_px", "height_px"):
        if not isinstance(page.get(key), int) or page[key] <= 0:
            raise ProtocolError(f"capabilities: page.{key} must be a positive integer")
    if cap["bits_per_pixel"] != BITS_PER_PIXEL:
        raise ProtocolError("capabilities: only 1 bit per pixel is defined")
    if not cap["trays"] or any(not isinstance(t.get("id"), int) or t["id"] <= 0 for t in cap["trays"]):
        raise ProtocolError("capabilities: trays must be non-empty with positive integer ids")
    if cap["duplex"] is not False:
        if not isinstance(cap["duplex"], dict) or cap["duplex"].get("binding") not in ("long_edge", "short_edge"):
            raise ProtocolError("capabilities: duplex must be false or {binding, back_transform}")


# ---- page / swath rules ----------------------------------------------------
def plane_count(plane_set: int) -> int:
    try:
        return len(PLANE_SETS[plane_set])
    except KeyError:
        raise ProtocolError(f"unknown plane set {plane_set}", E_UNSUPPORTED) from None


def validate_page(hdr: dict, cap: dict) -> None:
    """Raise ProtocolError (E_PROTOCOL or E_UNSUPPORTED) when a PAGE header is not acceptable."""
    if hdr.get("side") not in (SIDE_FRONT, SIDE_BACK):
        raise ProtocolError(f"bad side {hdr.get('side')!r}")
    if hdr.get("plane_set") not in PLANE_SETS:
        raise ProtocolError(f"unsupported plane set {hdr.get('plane_set')}", E_UNSUPPORTED)
    if hdr.get("plane_count") != plane_count(hdr["plane_set"]):
        raise ProtocolError("plane_count does not match plane_set")
    if not any(set(PLANE_SETS[hdr["plane_set"]]) <= set(c) for c in cap["colors"]):
        raise ProtocolError("plane set is not among the printer's colour sets", E_UNSUPPORTED)
    if not set(PLANE_SETS[hdr["plane_set"]]) <= set(cap["planes"]):
        raise ProtocolError("a plane of the page is not installed", E_UNSUPPORTED)
    page = cap["page"]
    if not 0 < hdr.get("width_px", 0) <= page["width_px"]:
        raise ProtocolError(f"width_px out of range", E_UNSUPPORTED)
    if not 0 < hdr.get("height_px", 0) <= page["height_px"]:
        raise ProtocolError(f"height_px out of range", E_UNSUPPORTED)
    if hdr.get("tray") not in {t["id"] for t in cap["trays"]}:  # tray 0 = printer default
        if hdr.get("tray") != 0:
            raise ProtocolError(f"unknown tray {hdr.get('tray')}", E_UNSUPPORTED)
    if hdr["side"] == SIDE_BACK and not cap["duplex"]:
        raise ProtocolError("back side on a printer without duplex", E_UNSUPPORTED)


def validate_swath(hdr: dict, page: dict) -> None:
    """Raise ProtocolError when a SWATH header does not match its PAGE."""
    for key in ("job_id", "page_no", "width_px", "plane_count"):
        if hdr[key] != page[key]:
            raise ProtocolError(f"swath {key} differs from its page")
    if not 1 <= hdr["rows"] <= 0xFFFF:
        raise ProtocolError("swath rows out of range")
    if hdr["row"] + hdr["rows"] > page["height_px"]:
        raise ProtocolError("swath reaches past the page")
    if hdr["row_bytes"] != row_bytes(hdr["width_px"]):
        raise ProtocolError("swath row_bytes does not follow from width_px")


def data_digest(data: bytes) -> dict:
    """Short identity of a swath's data for golden vectors and logs."""
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
