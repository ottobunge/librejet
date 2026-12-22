"""docs/PROTOCOL.md must agree with protocol/lpw1.py, in both directions.

lpw1.py calls docs/PROTOCOL.md the normative text and itself the reference
implementation.  This module reads the document back and compares it with
lpw1 and with the golden vectors, so that neither can drift from the other
silently:

* every frame type and error code named anywhere in the document must exist
  in lpw1, and every frame type, error code and state of lpw1 must appear;
* every table and hex example that follows a ``<!-- doc-check: ... -->``
  comment is parsed and checked against lpw1: frame types, error codes,
  states, constants, the frame header, payload layouts, byte-by-byte frame
  annotations and the golden conversations;
* the capabilities document the document quotes must be the one the hello
  vector carries;
* ``## Open questions`` must be the last section of the document.

A statement that no marker covers is not checked: the markers are the
document's own list of what it claims to share with lpw1.  The guard tests
at the end damage a copy of the document on purpose and must see the
corresponding check complain.

Run: task test
"""
from __future__ import annotations

import functools
import json
import re
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import generate_golden  # noqa: E402
import lpw1 as p  # noqa: E402

DOC = HERE.parent.parent / "docs" / "PROTOCOL.md"
GOLDEN = HERE.parent / "golden"

MARKER = re.compile(r"<!--\s*doc-check:\s*(.*?)\s*-->")
QUOTED = re.compile(r"`([^`]*)`")
JSON_BLOCK = re.compile(r"```json\n(.*?)```", re.S)
CAPITALS = re.compile(r"(?<![A-Za-z0-9_])[A-Z][A-Z0-9_]*[A-Z0-9](?![A-Za-z0-9_])")
PAIR = re.compile(r"(\w+)=(\d+)")
SEPARATOR = re.compile(r"-+:?")
FORMATS = {"B": "u8", "H": "u16", "I": "u32"}
ALL_LAYOUTS = (
    p.JOB_FIELDS,
    p.PAGE_FIELDS,
    p.SWATH_FIELDS,
    p.STATE_FIELDS,
    p.PROGRESS_FIELDS,
    p.ERROR_FIELDS,
    p.DEBUG_FIELDS,
)
# one distinct value per field name, so that the layout lpw1 uses shows in its output
PROBE = {name: index + 1 for index, name in enumerate(dict.fromkeys(name for layout in ALL_LAYOUTS for name, _ in layout))}
DIRECTIONS = {
    "host to printer": p.HOST_TO_PRINTER - p.PRINTER_TO_HOST,
    "printer to host": p.PRINTER_TO_HOST - p.HOST_TO_PRINTER,
    "both directions": p.HOST_TO_PRINTER & p.PRINTER_TO_HOST,
}
# words of the prose that are written in capitals without naming anything of lpw1
ALLOWED_WORDS = {"A4", "CMYK", "DPI", "HDLC", "ID", "IEEE", "ISO", "JSON", "LPW", "LPW1", "LSB", "MSB", "PNG", "SHA", "USB", "UTF", "ZIP"}
HEADER_FIELDS = ("magic", "version", "type", "flags", "length")
HEADER_TYPES = {"4s": "4 bytes", "B": "u8", "H": "u16", "I": "u32"}
# the fields whose table cells name the number they show
FIELD_NAMES = {
    "type": p.TYPE_NAMES,
    "side": {p.SIDE_FRONT: "front", p.SIDE_BACK: "back"},
    "plane_set": {p.PLANE_SET_K: "PLANE_SET_K", p.PLANE_SET_CMYK: "PLANE_SET_CMYK"},
    "state": p.STATE_NAMES,
    "code": p.ERROR_NAMES,
}
VARYING = {"job_id", "page_no", "row"}  # the fields by which a frame may differ from one that has a table
BULK = {"data", "message", "text"}  # the fields whose bytes a table shows only in part
CHECKS = (
    "section",
    "names",
    "vocabulary",
    "frame-types",
    "error-codes",
    "states",
    "constants",
    "header",
    "layouts",
    "hex",
    "coverage",
    "annotations",
    "conversations",
    "capabilities",
)


# ---- reading the document --------------------------------------------------
def document() -> str:
    return DOC.read_text(encoding="utf-8")


def to_int(text: str) -> int:
    return int(text, 16) if text.lower().startswith("0x") else int(text)


def value_text(cell: str) -> str:
    """The comparable part of a cell: its backtick-quoted text, else the whole cell."""
    found = QUOTED.search(cell)
    return found.group(1) if found else cell.strip()


def parse_int(cell: str, what: str, where: str, out: list[str]) -> int | None:
    try:
        return to_int(value_text(cell))
    except ValueError:
        out.append(f"{where}: {what} is not an integer: {cell!r}")
        return None


def split_row(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def is_separator(line: str) -> bool:
    cells = split_row(line)
    return bool(cells) and all(SEPARATOR.fullmatch(cell) for cell in cells)


def marker_of(comment: str) -> dict[str, str]:
    """`decode golden=errors.hex offset=20` -> {"decode": "decode", "golden": "errors.hex", "offset": "20"}."""
    return {word.partition("=")[0]: word.partition("=")[2] or word for word in comment.split()}


def marked_blocks(text: str) -> list[tuple[dict[str, str], str, object]]:
    """Every table and fenced block that directly follows a doc-check marker.

    Returns (marker, kind, content): kind is "table" with the rows as lists of
    cells, or "code" with the text between the fences.
    """
    blocks: list[tuple[dict[str, str], str, object]] = []
    marker: dict[str, str] | None = None
    lines = text.splitlines()
    number = 0
    while number < len(lines):
        line = lines[number]
        found = MARKER.search(line)
        if found:
            marker = marker_of(found.group(1))
        elif line.startswith("```"):
            close = next(j for j in range(number + 1, len(lines)) if lines[j].startswith("```"))
            if marker is not None:
                blocks.append((marker, "code", "\n".join(lines[number + 1 : close])))
            marker = None
            number = close
        elif line.startswith("|"):
            end = number
            while end < len(lines) and lines[end].startswith("|"):
                end += 1
            if marker is not None:
                rows = [split_row(item) for item in lines[number:end] if not is_separator(item)]
                blocks.append((marker, "table", rows))
            marker = None
            number = end - 1
        elif line.strip():
            marker = None
        number += 1
    return blocks


def prose_lines(text: str):
    """(line number, line) for every line outside fenced code blocks."""
    fenced = False
    for number, line in enumerate(text.splitlines(), start=1):
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced:
            yield number, line


def one_table(blocks: list, key: str, out: list[str]) -> list[list[str]] | None:
    """The rows of the one table introduced by the bare marker `key`."""
    found = [rows for marker, kind, rows in blocks if marker.get(key) == key and kind == "table"]
    if len(found) != 1:
        out.append(f"expected exactly one {key} table, found {len(found)}")
        return None
    return found[0]


def needed_columns(header: list[str], names: tuple[str, ...], where: str, out: list[str]) -> tuple[int, ...] | None:
    try:
        return tuple(header.index(name) for name in names)
    except ValueError:
        out.append(f"{where} lacks a column among {names}; its columns are {header}")
        return None


def same_width(rows: list[list[str]], where: str, out: list[str]) -> list[list[str]]:
    """The data rows, dropping those that do not have as many cells as the header."""
    kept = []
    for row in rows[1:]:
        if len(row) == len(rows[0]):
            kept.append(row)
        else:
            out.append(f"{where} has a row with {len(row)} cells instead of {len(rows[0])}: {row}")
    return kept


# ---- what lpw1 and the golden vectors say ----------------------------------
def packed(layout: tuple) -> bytes:
    values = {**PROBE, "msg_len": 0}  # lpw1 derives msg_len from the message, which is empty here
    return struct.pack("<" + "".join(fmt for _, fmt in layout), *(values[name] for name, _ in layout))


@functools.lru_cache(maxsize=None)
def layout_of(type_: int) -> tuple | None:
    """The field table encode_body and decode_body use for `type_`, recognised from lpw1's own output.

    HELLO has none: its payload is a length-prefixed document (encode_hello, decode_hello).
    """
    try:
        body = p.encode_body(type_, **PROBE)
    except p.ProtocolError:
        return None
    matches = [layout for layout in ALL_LAYOUTS if body[: len(packed(layout))] == packed(layout)]
    longest = max(len(packed(layout)) for layout in matches)
    (found,) = [layout for layout in matches if len(packed(layout)) == longest]
    return found


@functools.lru_cache(maxsize=None)
def vector(name: str) -> bytes:
    return generate_golden.from_hex_text((GOLDEN / name).read_text(encoding="utf-8"))


@functools.lru_cache(maxsize=None)
def frames_of(name: str) -> tuple[tuple[int, p.Frame, int], ...]:
    """(offset, frame, end) for every frame of one golden vector, in order."""
    raw = vector(name)
    out = []
    pos = 0
    while pos < len(raw):
        frame, end = p.decode(raw, pos)
        out.append((pos, frame, end))
        pos = end
    return tuple(out)


def code_of(name: str) -> int | None:
    for code, known in p.TYPE_NAMES.items():
        if known == name:
            return code
    return None


def header_fields() -> tuple[tuple[str, int, int, str], ...]:
    """(field, offset, size, type) for every field of the frame header, read from lpw1's struct format."""
    tokens = re.findall(r"\d*[sBHI]", p.HEADER.format)
    if p.HEADER.format[:1] != "<" or len(tokens) != len(HEADER_FIELDS):
        raise AssertionError(f"the header format {p.HEADER.format!r} is not little-endian, one token per field")
    out = []
    offset = 0
    for field, token in zip(HEADER_FIELDS, tokens):
        out.append((field, offset, struct.calcsize("<" + token), HEADER_TYPES[token]))
        offset += struct.calcsize("<" + token)
    return tuple(out)


def crc32_bit_by_bit(data: bytes) -> int:
    """CRC-32 as the document describes it, without zlib: polynomial 0x04C11DB7 in its reflected
    form 0xEDB88320, initial value 0xFFFFFFFF, result XORed with 0xFFFFFFFF."""
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xEDB88320 if crc & 1 else 0)
    return crc ^ 0xFFFFFFFF


# ---- the checks ------------------------------------------------------------
def check_last_section(text: str, out: list[str]) -> None:
    headings = [line.strip() for _, line in prose_lines(text) if line.startswith("## ")]
    if not headings or headings[-1] != "## Open questions":
        out.append(f"the last `## ` section must be `## Open questions`, found {headings[-1] if headings else None!r}")


def check_names(text: str, out: list[str]) -> None:
    for kind, names in (("frame type", p.TYPE_NAMES), ("error code", p.ERROR_NAMES)):
        for name in names.values():
            if not re.search(rf"(?<![A-Za-z0-9_]){name}(?![A-Za-z0-9_])", text):
                out.append(f"the document never names the {kind} {name}")
    for name in p.STATE_NAMES.values():
        constant = f"S_{name.upper()}"
        if not re.search(rf"(?<![A-Za-z0-9_]){constant}(?![A-Za-z0-9_])", text):
            out.append(f"the document never names the state {name} ({constant})")


def check_vocabulary(text: str, out: list[str]) -> None:
    known = set(p.TYPE_NAMES.values()) | set(p.ERROR_NAMES.values())
    # Every name lpw1 defines, not only its integer constants: the layout markers must name its field tables.
    constants = {name for name in vars(p) if name.isupper()}
    for number, line in prose_lines(text):
        for token in CAPITALS.findall(line):
            if token not in known and token not in constants and token not in ALLOWED_WORDS:
                out.append(f"line {number}: {token} is neither a frame type, an error code nor a name defined in lpw1")


def constants_in_tables(blocks: list) -> set[str]:
    found: set[str] = set()
    for _, kind, rows in blocks:
        if kind == "table" and rows and "Constant" in rows[0]:
            found.update(row[rows[0].index("Constant")] for row in rows[1:])
    return found


def check_frame_types(blocks: list, out: list[str]) -> None:
    rows = one_table(blocks, "frame-types", out)
    if rows is None:
        return
    where = "frame-types table"
    columns = needed_columns(rows[0], ("Type", "Name", "Constant", "Direction"), where, out)
    if columns is None:
        return
    col_type, col_name, col_const, col_dir = columns
    listed = set()
    for row in same_width(rows, where, out):
        place = f"frame-types row {row}"
        code = parse_int(row[col_type], "type", place, out)
        if code is None:
            continue
        if code not in p.TYPE_NAMES:
            out.append(f"{place}: lpw1 has no frame type 0x{code:02x}")
            continue
        listed.add(code)
        name = p.TYPE_NAMES[code]
        if row[col_name] != name:
            out.append(f"{place}: lpw1 calls type 0x{code:02x} {name}")
        if row[col_const] != f"T_{name}" or getattr(p, row[col_const], None) != code:
            out.append(f"{place}: the constant of {name} is T_{name}")
        if row[col_dir] not in DIRECTIONS:
            out.append(f"{place}: direction must be one of {sorted(DIRECTIONS)}")
        elif code not in DIRECTIONS[row[col_dir]]:
            out.append(f"{place}: {name} does not travel {row[col_dir]}")
    for code in sorted(set(p.TYPE_NAMES) - listed):
        out.append(f"frame type 0x{code:02x} ({p.TYPE_NAMES[code]}) is not in the frame-types table")


def check_error_codes(blocks: list, out: list[str]) -> None:
    rows = one_table(blocks, "error-codes", out)
    if rows is None:
        return
    where = "error-codes table"
    columns = needed_columns(rows[0], ("Code", "Name", "Constant", "Aborts the job"), where, out)
    if columns is None:
        return
    col_code, col_name, col_const, col_abort = columns
    listed = set()
    for row in same_width(rows, where, out):
        place = f"error-codes row {row}"
        code = parse_int(row[col_code], "code", place, out)
        if code is None:
            continue
        if code not in p.ERROR_NAMES:
            out.append(f"{place}: lpw1 has no error code {code}")
            continue
        listed.add(code)
        name = p.ERROR_NAMES[code]
        if row[col_name] != name:
            out.append(f"{place}: lpw1 calls error code {code} {name}")
        if row[col_const] != f"E_{name}" or getattr(p, row[col_const], None) != code:
            out.append(f"{place}: the constant of {name} is E_{name}")
        if row[col_abort] not in ("yes", "no"):
            out.append(f"{place}: `Aborts the job` must be yes or no")
        elif (row[col_abort] == "yes") != (code in p.JOB_ABORTING_ERRORS):
            out.append(f"{place}: {name} {'aborts' if code in p.JOB_ABORTING_ERRORS else 'does not abort'} the job")
    for code in sorted(set(p.ERROR_NAMES) - listed):
        out.append(f"error code {code} ({p.ERROR_NAMES[code]}) is not in the error-codes table")


def check_states(blocks: list, out: list[str]) -> None:
    rows = one_table(blocks, "states", out)
    if rows is None:
        return
    where = "states table"
    columns = needed_columns(rows[0], ("Code", "Name", "Constant"), where, out)
    if columns is None:
        return
    col_code, col_name, col_const = columns
    listed = set()
    for row in same_width(rows, where, out):
        place = f"states row {row}"
        code = parse_int(row[col_code], "code", place, out)
        if code is None:
            continue
        if code not in p.STATE_NAMES:
            out.append(f"{place}: lpw1 has no state {code}")
            continue
        listed.add(code)
        name = p.STATE_NAMES[code]
        if row[col_name] != name:
            out.append(f"{place}: lpw1 calls state {code} {name}")
        if row[col_const] != f"S_{name.upper()}" or getattr(p, row[col_const], None) != code:
            out.append(f"{place}: the constant of {name} is S_{name.upper()}")
    for code in sorted(set(p.STATE_NAMES) - listed):
        out.append(f"state {code} ({p.STATE_NAMES[code]}) is not in the states table")


def check_constants(blocks: list, out: list[str]) -> None:
    rows = one_table(blocks, "constants", out)
    if rows is None:
        return
    where = "constants table"
    columns = needed_columns(rows[0], ("Name", "Value"), where, out)
    if columns is None:
        return
    col_name, col_value = columns
    listed = set()
    for row in same_width(rows, where, out):
        place = f"constants row {row}"
        listed.add(row[col_name])
        actual = getattr(p, row[col_name], None)
        if not isinstance(actual, int):
            out.append(f"{place}: lpw1 defines no integer constant {row[col_name]}")
            continue
        value = parse_int(row[col_value], "value", place, out)
        if value is not None and value != actual:
            out.append(f"{place}: {row[col_name]} is {actual} in lpw1, not {value}")
    expected = {name for name, value in vars(p).items() if name.isupper() and isinstance(value, int)}
    for name in sorted(expected - listed - constants_in_tables(blocks)):
        out.append(f"lpw1 constant {name} = {getattr(p, name)} is in no table of the document")


def check_header(blocks: list, out: list[str]) -> None:
    rows = one_table(blocks, "header", out)
    if rows is None:
        return
    where = "header table"
    columns = needed_columns(rows[0], ("Offset", "Size", "Field", "Type"), where, out)
    if columns is None:
        return
    col_off, col_size, col_field, col_type = columns
    expected = [(str(offset), str(size), field, kind) for field, offset, size, kind in header_fields()]
    expected += [
        (str(p.HEADER_SIZE), "length", "payload", "bytes"),
        (f"{p.HEADER_SIZE} + length", str(p.CRC32.size), "crc32", "u32"),
    ]
    data = same_width(rows, where, out)
    if len(data) != len(expected):
        out.append(f"{where} has {len(data)} rows, the frame needs {len(expected)}")
    for row, want in zip(data, expected):
        if (row[col_off], row[col_size], row[col_field], row[col_type]) != want:
            out.append(f"{where}: row {row} should read offset {want[0]}, size {want[1]}, field {want[2]}, type {want[3]}")


def check_layouts(blocks: list, out: list[str]) -> None:
    covered = set()
    for marker, kind, rows in blocks:
        if "layout" not in marker:
            continue
        where = f"layout table {marker['layout']}"
        if kind != "table":
            out.append(f"{where} is not a table")
            continue
        types = [code_of(name) for name in marker.get("types", "").split(",")]
        for name, code in zip(marker.get("types", "").split(","), types):
            if code is None:
                out.append(f"{where}: lpw1 has no frame type {name}")
            else:
                covered.add(code)
        if marker["layout"] == "HELLO":
            fixed = (("doc_len", "I"),)
        else:
            fixed = getattr(p, marker["layout"], None)
            sound = isinstance(fixed, tuple) and bool(fixed) and all(isinstance(f, tuple) and len(f) == 2 for f in fixed)
            if not sound:
                out.append(f"{where}: lpw1 defines no field table {marker['layout']}")
                continue
            for code in types:
                if code is not None and layout_of(code) != fixed:
                    out.append(f"{where}: {p.TYPE_NAMES[code]} payloads do not use {marker['layout']}")
        columns = needed_columns(rows[0], ("Offset", "Size", "Field", "Type"), where, out)
        if columns is None:
            continue
        col_off, col_size, col_field, col_fmt = columns
        data = same_width(rows, where, out)
        expected = []
        offset = 0
        for field, fmt in fixed:
            size = struct.calcsize("<" + fmt)
            expected.append((offset, size, field, FORMATS[fmt]))
            offset += size
        if len(data) < len(expected):
            out.append(f"{where} has {len(data)} rows, the layout needs {len(expected)}")
        for row, (off, size, field, fmt) in zip(data, expected):
            row_off = parse_int(row[col_off], "offset", where, out)
            row_size = parse_int(row[col_size], "size", where, out)
            if (row_off, row_size, row[col_field], row[col_fmt]) != (off, size, field, fmt):
                out.append(f"{where}: row {row} should read offset {off}, size {size}, field {field}, type {fmt}")
        for row in data[len(expected) :]:
            if row[col_size] != "variable":
                out.append(f"{where}: row {row} follows the fixed fields, so its size must be `variable`")
    for code in sorted(set(p.TYPE_NAMES) - covered):
        out.append(f"the payload layout of {p.TYPE_NAMES[code]} is in no layout table")


def check_hex(blocks: list, out: list[str]) -> set[tuple[str, int]]:
    shown: set[tuple[str, int]] = set()
    for marker, kind, content in blocks:
        if "golden" not in marker or kind != "code":
            continue
        where = f"hex example {marker['golden']} offset {marker.get('offset')}"
        if not (GOLDEN / marker["golden"]).is_file():
            out.append(f"{where}: no such golden vector")
            continue
        offset = parse_int(marker["offset"], "offset", where, out)
        length = parse_int(marker.get("length", ""), "length", where, out)
        if offset is None or length is None:
            continue
        starts = {pos: end for pos, _, end in frames_of(marker["golden"])}
        if offset not in starts:
            out.append(f"{where}: no frame starts at that offset")
        elif offset + length > starts[offset]:
            out.append(f"{where}: {length} bytes run past the frame, which ends at offset {starts[offset]}")
        elif generate_golden.from_hex_text(content) != vector(marker["golden"])[offset : offset + length]:
            out.append(f"{where}: the hex block differs from the golden bytes")
        else:
            shown.add((marker["golden"], offset))
    return shown


def check_coverage(shown: set[tuple[str, int]], out: list[str]) -> None:
    for path in sorted(GOLDEN.glob("*.hex")):
        for pos, frame, _ in frames_of(path.name):
            if (path.name, pos) not in shown:
                out.append(f"{path.name}: the {frame.name} frame at offset {pos} is in no hex example")


def rest_of(frame: p.Frame, body: dict | None) -> object:
    """What a frame says beyond the fields a frame of its kind may vary in; a length stands for bulk bytes."""
    if frame.type == p.T_HELLO:
        return len(frame.payload)
    assert body is not None, frame.name
    return {name: len(value) if name in BULK else value for name, value in body.items() if name not in VARYING}


def check_annotations(blocks: list, out: list[str]) -> None:
    annotated: dict[int, list[object]] = {}  # frame type -> what each annotated frame says beyond VARYING
    for marker, kind, rows in blocks:
        if marker.get("decode") != "decode" or kind != "table":
            continue
        where = f"annotation {marker.get('golden')} offset {marker.get('offset')}"
        if not (GOLDEN / marker["golden"]).is_file():
            out.append(f"{where}: no such golden vector")
            continue
        offset = parse_int(marker["offset"], "offset", where, out)
        if offset is None:
            continue
        place = [item for item in frames_of(marker["golden"]) if item[0] == offset]
        if not place:
            out.append(f"{where}: no frame starts at that offset")
            continue
        _, frame, end = place[0]
        shown = vector(marker["golden"])[offset:end]
        if not rows or rows[0] != ["Offset", "Bytes", "Field", "Value"]:
            out.append(f"{where}: the header must be `Offset | Bytes | Field | Value`")
            continue
        fixed = layout_of(frame.type) or ()
        body = None if frame.type == p.T_HELLO else p.decode_body(frame.type, frame.payload)
        values: dict[str, object] = {"magic": "LPW1", "version": shown[4], "type": frame.type, "flags": frame.flags, "length": len(frame.payload)}
        rest = rest_of(frame, body)
        if rest in annotated.setdefault(frame.type, []):
            out.append(f"{where}: this {frame.name} frame differs from a frame annotated before it in {sorted(VARYING)} only, so it needs no table")
        annotated[frame.type].append(rest)
        position = {field: offset for field, offset, _, _ in header_fields()}
        position["crc32"] = len(shown) - p.CRC32.size
        offset_in_body = 0
        for field, fmt in fixed:
            position[field] = p.HEADER_SIZE + offset_in_body
            if field in body:
                values[field] = body[field]
            else:  # msg_len: decode_body returns the message, not its length
                values[field] = struct.unpack_from("<" + fmt, frame.payload, offset_in_body)[0]
            offset_in_body += struct.calcsize("<" + fmt)
        after_fixed = p.HEADER_SIZE + offset_in_body
        if frame.type == p.T_HELLO and frame.payload:
            values["doc_len"] = struct.unpack_from("<I", frame.payload)[0]
            position["doc_len"] = p.HEADER_SIZE
            position["document"] = p.HEADER_SIZE + 4
        if frame.type in (p.T_SWATH, p.T_ERROR, p.T_DEBUG):
            position[{"data": "data", "message": "message", "text": "text"}[{p.T_SWATH: "data", p.T_ERROR: "message", p.T_DEBUG: "text"}[frame.type]]] = after_fixed
            if frame.type == p.T_ERROR:
                values["message"] = body["message"]
            if frame.type == p.T_DEBUG:
                values["text"] = body["text"]
        tail = {p.T_SWATH: "data", p.T_ERROR: "message", p.T_DEBUG: "text"}.get(frame.type)
        if frame.type == p.T_HELLO and frame.payload:
            tail = "document"
        seen = []
        next_offset = 0
        for row in same_width(rows, where, out):
            row_off = parse_int(row[0], "offset", where, out)
            hexed = QUOTED.search(row[1])
            if row_off is None or hexed is None:
                if hexed is None:
                    out.append(f"{where}: row {row} shows no bytes in backticks")
                continue
            data = bytes.fromhex(hexed.group(1))
            field = row[2]
            seen.append(field)
            if row_off != next_offset:
                out.append(f"{where}: row {row} starts at {row_off}, the row before ends at {next_offset}")
            if not data or data != shown[row_off : row_off + len(data)]:
                out.append(f"{where}: row {row} does not show the golden bytes {data and shown[row_off : row_off + len(data)].hex(' ')!r}")
            next_offset = row_off + len(data)
            if field not in position:
                out.append(f"{where}: a {frame.name} frame has no field {field}")
                continue
            if row_off != position[field]:
                out.append(f"{where}: {field} lies at byte {position[field]}, not {row_off}")
            if field in values:
                expected = values[field]
                if isinstance(expected, str):
                    if value_text(row[3]) != expected:
                        out.append(f"{where}: row {row} says {field} = {row[3]!r}, lpw1 decodes {expected!r}")
                else:
                    value = parse_int(row[3], field, where, out)
                    if value is not None and value != expected:
                        out.append(f"{where}: row {row} says {field} = {value}, lpw1 decodes {expected}")
            if field in FIELD_NAMES and row[3].split()[1:] != [FIELD_NAMES[field][values[field]]]:
                out.append(f"{where}: row {row} should name {field} {values[field]} {FIELD_NAMES[field][values[field]]}")
            if field == "crc32":
                (stored,) = struct.unpack_from("<I", shown, len(shown) - p.CRC32.size)
                value = parse_int(row[3], "crc32", where, out)
                if value == stored and value != crc32_bit_by_bit(shown[: position["crc32"]]):
                    out.append(f"{where}: the stored CRC is not the CRC-32 the document describes")
        needed = set(values) | ({"crc32"} if next_offset == len(shown) else {tail} - {None})
        if set(seen) != needed:
            out.append(f"{where}: the rows show {seen}, a {frame.name} frame has {sorted(needed)}")
        if next_offset != len(shown) and tail not in seen[-1:]:
            out.append(f"{where}: the rows end at byte {next_offset} of a {len(shown)}-byte frame")
    for path in sorted(GOLDEN.glob("*.hex")):
        for pos, frame, _ in frames_of(path.name):
            rest = rest_of(frame, None if frame.type == p.T_HELLO else p.decode_body(frame.type, frame.payload))
            if rest not in annotated.get(frame.type, []):
                out.append(f"{path.name}: the {frame.name} frame at offset {pos} has no table, and no annotated {frame.name} frame says the same beyond job_id, page_no and row")


def expected_fields(frame: p.Frame) -> dict[str, int]:
    """Every number a Fields cell must state for one frame, by name."""
    if frame.type == p.T_HELLO:
        return {"document": len(frame.payload) - 4} if frame.payload else {}
    body = p.decode_body(frame.type, frame.payload)
    expected = {name: value for name, value in body.items() if isinstance(value, int)}
    if frame.type == p.T_SWATH:
        expected["data"] = len(body["data"])
    return expected


def check_conversations(blocks: list, out: list[str]) -> None:
    for marker, kind, rows in blocks:
        if "conversation" not in marker or kind != "table":
            continue
        where = f"conversation {marker['conversation']}"
        if not (GOLDEN / marker["conversation"]).is_file():
            out.append(f"{where}: no such golden vector")
            continue
        frames = frames_of(marker["conversation"])
        if not rows or rows[0] != ["#", "Offset", "Length", "Type", "Fields"]:
            out.append(f"{where}: the header must be `# | Offset | Length | Type | Fields`")
            continue
        data = same_width(rows, where, out)
        if len(data) != len(frames):
            out.append(f"{where} lists {len(data)} frames, the vector has {len(frames)}")
        for row, (index, (pos, frame, end)) in zip(data, enumerate(frames)):
            place = f"{where}, frame {index}"
            number = parse_int(row[0], "number", place, out)
            offset = parse_int(row[1], "offset", place, out)
            length = parse_int(row[2], "length", place, out)
            if (number, offset, length) != (index, pos, end - pos):
                out.append(f"{place} is frame {index} at offset {pos}, {end - pos} bytes long: {row}")
            if row[3] != frame.name:
                out.append(f"{place}: lpw1 calls the frame {frame.name}: {row}")
            stated = {found.group(1): int(found.group(2)) for found in map(PAIR.fullmatch, row[4].split(";")) if found}
            if stated != expected_fields(frame):
                out.append(f"{place} states {row[4]!r}, lpw1 decodes {expected_fields(frame)}")


def golden_capabilities() -> dict:
    """The printer's capabilities document, as the hello vector carries it."""
    answers = [frame for _, frame, _ in frames_of("hello.hex") if frame.payload]
    if not answers:
        raise AssertionError("hello.hex carries no capabilities document")
    return p.decode_hello(answers[0].payload)


def check_capabilities(text: str, out: list[str]) -> None:
    """The capabilities document the document quotes must be the golden one."""
    found = JSON_BLOCK.search(text)
    if not found:
        out.append("the document quotes no capabilities document")
        return
    try:
        stated = json.loads(found.group(1))
    except ValueError as exc:
        out.append(f"the capabilities document is not valid JSON: {exc}")
        return
    real = golden_capabilities()
    if stated != real:
        out.append(f"the capabilities document differs from the hello vector: {stated} != {real}")


@functools.lru_cache(maxsize=16)
def check(text: str) -> dict[str, list[str]]:
    """Every disagreement between one document and lpw1, grouped by check name."""
    found: dict[str, list[str]] = {name: [] for name in CHECKS}
    blocks = marked_blocks(text)
    check_last_section(text, found["section"])
    check_names(text, found["names"])
    check_vocabulary(text, found["vocabulary"])
    check_frame_types(blocks, found["frame-types"])
    check_error_codes(blocks, found["error-codes"])
    check_states(blocks, found["states"])
    check_constants(blocks, found["constants"])
    check_header(blocks, found["header"])
    check_layouts(blocks, found["layouts"])
    check_coverage(check_hex(blocks, found["hex"]), found["coverage"])
    check_annotations(blocks, found["annotations"])
    check_conversations(blocks, found["conversations"])
    check_capabilities(text, found["capabilities"])
    return found


def problems() -> dict[str, list[str]]:
    """lpw1's verdict on the document as committed, grouped by check name."""
    return check(document())


# ---- the document against lpw1 ---------------------------------------------
def test_open_questions_is_the_last_section():
    assert problems()["section"] == []


def test_every_frame_type_error_code_and_state_is_named():
    assert problems()["names"] == []


def test_no_frame_type_or_error_code_outside_lpw1_is_named():
    assert problems()["vocabulary"] == []


def test_frame_type_table_matches_lpw1():
    assert problems()["frame-types"] == []


def test_error_code_table_matches_lpw1():
    assert problems()["error-codes"] == []


def test_state_table_matches_lpw1():
    assert problems()["states"] == []


def test_constants_table_matches_lpw1():
    assert problems()["constants"] == []


def test_frame_header_table_matches_lpw1():
    assert problems()["header"] == []


def test_payload_layouts_match_lpw1():
    assert problems()["layouts"] == []


def test_hex_examples_match_the_golden_vectors():
    assert problems()["hex"] == []


def test_every_golden_frame_is_shown():
    assert problems()["coverage"] == []


def test_frame_annotations_match_lpw1():
    assert problems()["annotations"] == []


def test_conversations_match_the_golden_vectors():
    assert problems()["conversations"] == []


def test_the_capabilities_document_is_the_one_the_hello_vector_carries():
    assert problems()["capabilities"] == []


def test_the_crc_is_the_crc_32_the_document_describes():
    assert crc32_bit_by_bit(b"123456789") == 0xCBF43926
    text = document()
    assert "0xCBF43926" in text and "0xEDB88320" in text
    assert problems()["annotations"] == []


def test_layout_lookup_follows_lpw1_for_every_frame_type():
    assert layout_of(p.T_HELLO) is None
    for code in p.KNOWN_TYPES - {p.T_HELLO}:
        assert layout_of(code) in ALL_LAYOUTS, p.TYPE_NAMES[code]


# ---- the guards see a damaged document -------------------------------------
def damaged(old: str, new: str) -> str:
    """The document with one deliberate mistake; the test fails if the mistake would not apply."""
    text = document()
    assert text.count(old) == 1, f"expected exactly one {old!r} in the document"
    return text.replace(old, new)


def without_row(prefix: str) -> str:
    lines = document().splitlines(keepends=True)
    kept = [line for line in lines if not line.startswith(prefix)]
    assert len(kept) == len(lines) - 1, f"expected exactly one row starting with {prefix!r}"
    return "".join(kept)


def test_guard_sees_a_frame_type_that_lpw1_lacks():
    assert check(damaged("| 1334 | 20 | DATA_ACK | job_id=7 |", "| 1334 | 20 | DATAACK | job_id=7 |"))["vocabulary"]


def test_guard_sees_a_frame_type_that_went_missing():
    text = re.sub(r"(?<![A-Za-z0-9_])FUSER(?![A-Za-z0-9_])", "FUSERR", document())
    assert text != document()
    assert check(text)["names"]


def test_guard_sees_a_frame_type_sent_the_wrong_way():
    assert check(damaged("| T_PAGE | host to printer |", "| T_PAGE | printer to host |"))["frame-types"]


def test_guard_sees_a_dropped_error_code():
    assert check(without_row("| `16` | FUSER | E_FUSER | yes |"))["error-codes"]


def test_guard_sees_a_wrong_abort_flag():
    assert check(damaged("| E_BUSY | no |", "| E_BUSY | yes |"))["error-codes"]


def test_guard_sees_a_wrong_state_constant():
    assert check(damaged("| `0` | idle | S_IDLE |", "| `0` | idle | S_IDDLE |"))["states"]


def test_guard_sees_a_wrong_constant():
    assert check(damaged("| WINDOW_SWATHS | `16` |", "| WINDOW_SWATHS | `32` |"))["constants"]


def test_guard_sees_a_shifted_layout_offset():
    assert check(damaged("| 8 | 1 | side | u8 |", "| 9 | 1 | side | u8 |"))["layouts"]


def test_guard_sees_an_altered_hex_byte():
    assert check(damaged("00000010  cd 6f da 19", "00000010  cd 6f da 1a"))["hex"]


def test_guard_sees_a_shifted_header_offset():
    assert check(damaged("| 8 | 4 | length | u32 | payload size in bytes |", "| 9 | 4 | length | u32 | payload size in bytes |"))["header"]


def test_guard_sees_a_wrong_annotated_value():
    assert check(damaged("| 24 | `04 00 00 00` | rows_done | `4` |", "| 24 | `04 00 00 00` | rows_done | `5` |"))["annotations"]


def test_guard_sees_a_wrong_annotated_name():
    assert check(damaged("| 16 | `04 00` | code | `4` NO_MEDIA |", "| 16 | `04 00` | code | `4` NO_PAPER |"))["annotations"]


def test_guard_sees_a_frame_annotated_twice_over():
    assert check(damaged("<!-- doc-check: decode golden=job_cmyk_duplex.hex offset=5060 -->", "<!-- doc-check: decode golden=job_cmyk_duplex.hex offset=20240 -->"))["annotations"]


def test_guard_sees_a_frame_left_without_a_table():
    assert check(damaged("<!-- doc-check: decode golden=hello.hex offset=16 -->", "<!-- doc-check: decode golden=hello.hex offset=0 -->"))["annotations"]


def test_guard_sees_a_wrong_conversation_field():
    assert check(damaged("| 2668 | 20 | JOB_END | job_id=7 |", "| 2668 | 20 | JOB_END | job_id=8 |"))["conversations"]


def test_guard_sees_open_questions_that_are_not_last():
    assert check(document() + "\n## Appendix\n")["section"]


def test_guard_sees_a_wrong_capability():
    assert check(damaged('"model": "librejet-ref"', '"model": "librejet-XXX"'))["capabilities"]
