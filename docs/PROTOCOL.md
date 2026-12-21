# LPW-1 wire protocol

This is the normative description of LPW-1, the framed binary protocol a host speaks to a printer. `protocol/lpw1.py` is the reference encoder and decoder, and this text is read from it. In every table and hex block that follows a `doc-check` comment, the types, names, codes, offsets, sizes, values and bytes were read from that module and from the golden vectors in `protocol/golden/` rather than typed by hand, and `protocol/tests/test_protocol_doc.py` reads each of them back and compares it with the code whenever the tests run. Where this text and lpw1.py disagree, lpw1.py is right and this text has a bug.

lpw1.py is a codec. It frames bytes, packs and unpacks payloads, and checks a capabilities document, a page header and a swath header against rules. It does not open a device, it does not keep a job state, and it does not say when a frame is sent. Where a host or firmware writer would expect a rule and lpw1.py has none, this document says so instead of inventing one, and lists the gap with its line reference in the last section, Open questions.

## Scope

LPW-1 carries print jobs from a host to a printer and reports back. A job has pages. Each side of a page is announced by a PAGE frame and its rows travel in SWATH frames. A printer describes itself with a HELLO frame carrying a JSON document, reports its state in STATE frames and its progress in PROGRESS frames, refuses work with ERROR frames and acknowledges data with DATA_ACK frames.

lpw1.py defines, and this document states:

- the frame: a 12-byte header, the payload and a CRC-32;
- twelve frame types, the direction each travels in, and the layout of each payload with byte offsets and types;
- seventeen error codes and four printer states, by number and name;
- the rules a capabilities document, a PAGE header and a SWATH header must satisfy;
- the bytes of four recorded conversations and of an empty recording, the golden vectors.

lpw1.py does not define: which frame is legal when, the job state machine, the flow-control window, what the error codes and the states mean, and what either side does with a frame it does not know. The golden vectors show one order in which the frames can appear. They are examples, not rules. Every gap is listed under Open questions with the lines that do not fill it.

## Transport

lpw1.py names no transport. It works on bytes already read and on bytes to be written: `encode` returns one frame, `decode` reads one frame from a buffer, `iter_frames` walks a whole buffer and `StreamDecoder` reads frames out of a byte stream as it arrives. The docstring of `StreamDecoder` names serial connections and sockets as the streams it is written for (lpw1.py:227).

A frame needs nothing from the transport to be found: a receiver locates the magic, reads the length and knows where the frame ends (see Decoding). `StreamDecoder.feed` accepts the bytes in pieces of any size, so a transport may split a frame anywhere. `decode` and `iter_frames` need whole frames in memory.

## Frame format

Every frame is a 12-byte header, the payload and a 4-byte checksum. All integers are little-endian, in the header and in every payload: every struct format in lpw1.py starts with `<` (lpw1.py:17-18, 286, 294, 382).

<!-- doc-check: header -->
| Offset | Size | Field | Type | Content |
|---|---|---|---|---|
| 0 | 4 | magic | 4 bytes | `LPW1` |
| 4 | 1 | version | u8 | 1 |
| 5 | 1 | type | u8 | one of the twelve frame types |
| 6 | 2 | flags | u16 | 0 in every golden frame |
| 8 | 4 | length | u32 | payload size in bytes |
| 12 | length | payload | bytes | see Payloads |
| 12 + length | 4 | crc32 | u32 | checksum of the bytes before it |

lpw1.py packs the header with one struct, `<4sBBHI`, for magic, version, type, flags and length (lpw1.py:17), and the checksum as a little-endian u32 (lpw1.py:18).

- magic is the four bytes `LPW1` (lpw1.py:15).
- version is written as 1, the value of VERSION, by `encode` (lpw1.py:16, 186). `decode` refuses any other value; see Versioning and unknown frames.
- type is one of the twelve frame types listed under Frame types. `encode` frames any value from 0 to 255.
- flags is not interpreted anywhere in lpw1.py. `encode` accepts any value from 0 to 65535 and `decode` returns it (lpw1.py:182-183, 215). Every frame in the golden vectors carries 0, and so does every frame `StreamDecoder.feed` returns, whatever its header said (lpw1.py:277).
- length counts the payload bytes only: neither the header nor the checksum is included.
- crc32 is the checksum of the header and the payload together, that is of the first 12 + length bytes of the frame (lpw1.py:186-187).

Sizes:

- HEADER_SIZE is 12 and FRAME_OVERHEAD, header plus checksum, is 16 (lpw1.py:19-20). The shortest frame is therefore 16 bytes; hello.hex starts with one.
- MAX_PAYLOAD is 16777216 bytes (lpw1.py:21), so the longest frame is 16777232 bytes. `encode` raises ValueError for a longer payload (lpw1.py:184-185) and `StreamDecoder.feed` drops a frame that announces one (lpw1.py:265-268). `decode` does not apply the limit (lpw1.py:190-215).
- `encode` also raises ValueError for a type outside 0 to 255 or flags outside 0 to 65535 (lpw1.py:180-183).

The integer constants of lpw1.py that are not the code of a frame type, an error code or a state; those stand in the tables of Frame types, Error codes and Job states:

<!-- doc-check: constants -->
| Name | Value | Meaning |
|---|---|---|
| BITS_PER_PIXEL | `1` | the only number of bits per pixel that lpw1.py defines |
| FRAME_OVERHEAD | `16` | header plus checksum: bytes of a frame that are not payload |
| HEADER_SIZE | `12` | size of the header in bytes |
| JOB_PAYLOAD_SIZE | `4` | size of the payload of the five job frames |
| MAX_PAYLOAD | `16777216` | largest payload `encode` frames, in bytes |
| PLANE_SET_CMYK | `1` | plane_set of a four-plane page: the planes K, C, M and Y |
| PLANE_SET_K | `0` | plane_set of a black-only page: the plane K |
| SIDE_BACK | `1` | `side` of the back of a page |
| SIDE_FRONT | `0` | `side` of the front of a page |
| SWATH_HEADER_SIZE | `20` | size of the fixed part of a SWATH payload |
| VERSION | `1` | the only version `encode` writes and `decode` accepts |
| WINDOW_SWATHS | `16` | swaths the host may have outstanding before a DATA_ACK, says the comment; no code reads it |

## Checksum

The last four bytes of a frame are the CRC-32 of everything before them: header and payload together, 12 + length bytes (lpw1.py:186-187). The value is stored as a little-endian u32.

lpw1.py computes it with `zlib.crc32(data) & 0xFFFFFFFF` (lpw1.py:175-176). That is the CRC-32 of ZIP, PNG and IEEE 802.3: polynomial 0x04C11DB7 in its reflected form 0xEDB88320, initial value 0xFFFFFFFF, each byte taken least significant bit first, and the result exclusive-or-ed with 0xFFFFFFFF. Two check values: the CRC-32 of the nine bytes `123456789` is 0xCBF43926, and the CRC-32 of no bytes is 0. The test module recomputes the checksum of every frame that is listed whole under Worked examples, bit by bit with these parameters, and compares it with the stored bytes.

A frame whose checksum does not match is reported with the error code E_CRC (lpw1.py:213-214, 272-273).

## Frame types

There are twelve frame types. Each travels in one direction only, except HELLO and DEBUG, which travel in both. The two direction sets are HOST_TO_PRINTER and PRINTER_TO_HOST (lpw1.py:52-55). The name in the second column is what `Frame.name` returns (lpw1.py:37-50, 171-172).

lpw1.py does not say when a frame is sent. The last column records where the golden vectors, which lpw1.py is tested against, put each one. It is evidence, not a rule.

<!-- doc-check: frame-types -->
| Type | Name | Constant | Direction | Where the golden vectors send it |
|---|---|---|---|---|
| `1` | HELLO | T_HELLO | both directions | hello.hex: an empty one, then one with the document |
| `2` | PAGE | T_PAGE | host to printer | after JOB_START; in job_cmyk_duplex.hex once more for the back side |
| `4` | SWATH | T_SWATH | host to printer | after the PAGE header it belongs to |
| `6` | JOB_START | T_JOB_START | host to printer | first frame of each vector except hello.hex |
| `8` | JOB_END | T_JOB_END | host to printer | after the last SWATH, before COMMIT |
| `10` | COMMIT | T_COMMIT | host to printer | the last frame the host sends in both job vectors |
| `12` | CANCEL | T_CANCEL | host to printer | errors.hex: after the first ERROR |
| `16` | STATE | T_STATE | printer to host | job_cmyk_duplex.hex: after the first SWATH, and after COMMIT |
| `18` | PROGRESS | T_PROGRESS | printer to host | after the last SWATH: before JOB_END in job_k_simplex.hex, after it in job_cmyk_duplex.hex |
| `20` | ERROR | T_ERROR | printer to host | errors.hex: three times |
| `22` | DATA_ACK | T_DATA_ACK | printer to host | once per job: after 1 of 2 swaths, after 3 of 4 |
| `24` | DEBUG | T_DEBUG | both directions | errors.hex: once |

A type value outside these twelve is not refused by `encode` or by the readers; see Versioning and unknown frames.

## Payloads

The reference codec has seven field tables, and they cover eleven frame types (lpw1.py:114-151): five types share one table, and SWATH, ERROR and DEBUG carry bytes after their fixed fields. HELLO has no field table there; it carries a document (lpw1.py:377-392). The tables below are eight: the codec's seven and one for the way HELLO's document is framed. Offsets in the tables below count from the first byte of the payload. `encode_body` sends 0 for a field the caller leaves out (lpw1.py:284-286), and `decode_body` refuses a fixed part of the wrong size (lpw1.py:289-293).

### HELLO

A HELLO payload is a u32 giving the length of a document in bytes, then the document: UTF-8 text holding one JSON object with the printer's capabilities (lpw1.py:377-392).

<!-- doc-check: layout=HELLO types=HELLO -->
| Offset | Size | Field | Type |
|---|---|---|---|
| 0 | 4 | doc_len | u32 |
| 4 | variable | document | one JSON object as UTF-8 text |

`encode_hello` writes the JSON without spaces, keys in the order of the Python dict and every character as it is, so the document may hold any letter, and raises ValueError if the document exceeds 4294967295 bytes (lpw1.py:377-382). `decode_hello` raises ProtocolError for a payload shorter than 4 bytes or one whose length does not match (lpw1.py:385-391).

hello.hex holds a probe and its answer: the host sends a HELLO with no payload, and the printer answers with a HELLO carrying its capabilities document (generate_golden.py:147-148). The document of the reference printer, decoded from that frame:

```json
{
  "protocol": 1,
  "model": "librejet-ref",
  "serial": "LJ-000001",
  "firmware": {
    "name": "lpfw",
    "version": "0.1.0",
    "commit": "0000000"
  },
  "kind": "inkjet",
  "colors": [
    [
      "K"
    ],
    [
      "K",
      "C",
      "M",
      "Y"
    ]
  ],
  "duplex": {
    "binding": "long_edge",
    "back_transform": "mirror_x"
  },
  "planes": [
    "K",
    "C",
    "M",
    "Y"
  ],
  "dpi": [
    600,
    600
  ],
  "swath": {
    "kind": "raster",
    "rows": 50
  },
  "page": {
    "width_px": 4961,
    "height_px": 7016
  },
  "printable": {
    "x0": 60,
    "y0": 120,
    "width": 4800,
    "height": 6600
  },
  "bits_per_pixel": 1,
  "planes_interleaved": true,
  "trays": [
    {
      "id": 1,
      "name": "tray-1"
    },
    {
      "id": 2,
      "name": "manual"
    }
  ]
}
```

`validate_capabilities` checks a document as follows (lpw1.py:414-440), against the fifteen keys of REQUIRED_CAPABILITIES (lpw1.py:395-411):

| Key | Rule |
|---|---|
| all fifteen keys | must be present |
| protocol | equal to 1 |
| model, serial, firmware, swath, printable, planes_interleaved | presence only: the value is not checked |
| kind | `inkjet` or `laser` |
| planes | not empty, no duplicate, each one of K, C, M, Y |
| colors | not empty; the entries are not checked here |
| dpi | a list of exactly two positive integers |
| page | width_px and height_px positive integers |
| bits_per_pixel | exactly 1 |
| trays | not empty, each tray with a positive integer id |
| duplex | false, or an object whose binding is `long_edge` or `short_edge` |

Every violation raises ProtocolError with the code E_PROTOCOL, the default code (lpw1.py:159); none is reported as E_UNSUPPORTED.

### PAGE

A PAGE header describes one side of one page of a job. Each SWATH that belongs to it repeats four of its fields: job_id, page_no, width_px and plane_count (lpw1.py:477-479).

<!-- doc-check: layout=PAGE_FIELDS types=PAGE -->
| Offset | Size | Field | Type |
|---|---|---|---|
| 0 | 4 | job_id | u32 |
| 4 | 4 | page_no | u32 |
| 8 | 1 | side | u8 |
| 9 | 1 | tray | u8 |
| 10 | 1 | plane_set | u8 |
| 11 | 1 | reserved | u8 |
| 12 | 2 | width_px | u16 |
| 14 | 2 | height_px | u16 |
| 16 | 2 | plane_count | u16 |
| 18 | 2 | reserved2 | u16 |

`validate_page` checks a PAGE header against the printer's capabilities document by these rules (lpw1.py:451-472):

| Field | Accepted when | Otherwise |
|---|---|---|
| side | 0, the front, or 1, the back (SIDE_FRONT, SIDE_BACK) | E_PROTOCOL |
| plane_set | 0, K only, or 1, K C M Y (PLANE_SET_K, PLANE_SET_CMYK) | E_UNSUPPORTED |
| plane_count | equal to the number of planes in plane_set: 1 or 4 | E_PROTOCOL |
| colors | some entry of the printer's colors contains every plane of plane_set | E_UNSUPPORTED |
| planes | every plane of plane_set is among the printer's planes | E_UNSUPPORTED |
| width_px | from 1 up to the printer's page.width_px | E_UNSUPPORTED |
| height_px | from 1 up to the printer's page.height_px | E_UNSUPPORTED |
| tray | one of the printer's tray ids, or 0 for the printer's default tray | E_UNSUPPORTED |
| side 1 | only on a printer whose duplex is not false | E_UNSUPPORTED |
| job_id, page_no, reserved, reserved2 | not checked | nothing |

The values of the reference page, 4961 by 7016 pixels, are A4 at 600 dpi (generate_golden.py:27-28).

### SWATH

A SWATH carries a band of one side of a page: `rows` rows of every plane, starting at row `row`. The fixed part is 20 bytes (SWATH_HEADER_SIZE, lpw1.py:317); the data follows it.

<!-- doc-check: layout=SWATH_FIELDS types=SWATH -->
| Offset | Size | Field | Type |
|---|---|---|---|
| 0 | 4 | job_id | u32 |
| 4 | 4 | page_no | u32 |
| 8 | 4 | row | u32 |
| 12 | 2 | rows | u16 |
| 14 | 2 | width_px | u16 |
| 16 | 2 | plane_count | u16 |
| 18 | 2 | row_bytes | u16 |
| 20 | variable | data | rows times plane_count times row_bytes bytes |

The data holds rows times plane_count times row_bytes bytes (lpw1.py:329, 357-358). row_bytes is the size of one row of one plane in bytes, `(width_px * bits + 7) // 8` with BITS_PER_PIXEL, which is 1 (lpw1.py:111, 352-354). For the 4961 pixels of the reference page a row is 621 bytes, so a SWATH of 2 rows and 1 plane carries 1242 bytes of data and one of 2 rows and 4 planes carries 4968, as the golden vectors do.

`pack_row` and `unpack_row` pack and unpack one row (lpw1.py:361-373). Bits are taken most significant bit first: bit 7 of byte 0 is pixel 0. The bits left over at the end of a row are 0. Whether a set bit means an ink dot or a blank one is not said in lpw1.py.

- `encode_body` computes row_bytes from width_px unless the caller passes it, and appends `data` without looking at its length (lpw1.py:301-302).
- `decode_body` refuses a SWATH whose data is not rows times plane_count times row_bytes bytes long (lpw1.py:326-332).
- `validate_swath` refuses a SWATH header that does not fit its PAGE header, always with E_PROTOCOL (lpw1.py:475-485):
  - job_id, page_no, width_px or plane_count different from the PAGE header's;
  - rows outside 1 to 65535;
  - row plus rows beyond the PAGE header's height_px;
  - row_bytes different from row_bytes(width_px).

### JOB_START, JOB_END, COMMIT, CANCEL, DATA_ACK

These five frames carry a job id and nothing else. JOB_PAYLOAD_SIZE is 4 (lpw1.py:318).

<!-- doc-check: layout=JOB_FIELDS types=JOB_START,JOB_END,COMMIT,CANCEL,DATA_ACK -->
| Offset | Size | Field | Type |
|---|---|---|---|
| 0 | 4 | job_id | u32 |

The first four travel from the host to the printer and DATA_ACK from the printer to the host (lpw1.py:52-55). What the golden vectors show them doing is listed under Frame types and under Flow control. lpw1.py itself attaches no behaviour to any of the five beyond this layout.

### STATE

A STATE frame reports the printer. lpw1.py names the fields and the four state values and says nothing more about them. The golden vectors hold two STATE frames, both in job_cmyk_duplex.hex:

| Field | STATE at offset 5060 | STATE at offset 20240 |
|---|---|---|
| state | `1` printing | `0` idle |
| tray | `1` | `1` |
| media | `0` | `0` |
| duplex | `1` | `1` |
| media_present | `1` | `0` |
| cover_open | `0` | `0` |
| committed | `0` | `1` |
| reserved | `0` | `0` |
| job_id | `9` | `9` |
| pages_completed | `0` | `1` |
| error_code | `0` | `0` |

<!-- doc-check: layout=STATE_FIELDS types=STATE -->
| Offset | Size | Field | Type |
|---|---|---|---|
| 0 | 1 | state | u8 |
| 1 | 1 | tray | u8 |
| 2 | 1 | media | u8 |
| 3 | 1 | duplex | u8 |
| 4 | 1 | media_present | u8 |
| 5 | 1 | cover_open | u8 |
| 6 | 1 | committed | u8 |
| 7 | 1 | reserved | u8 |
| 8 | 4 | job_id | u32 |
| 12 | 4 | pages_completed | u32 |
| 16 | 4 | error_code | u32 |

### PROGRESS

A PROGRESS frame reports how far one side of one page is. Both job vectors send one, after the page's last SWATH, with rows_total equal to the page height. In job_cmyk_duplex.hex rows_done is 8 after four SWATH frames of 2 rows, two on each side of the page, and side is 1. Whether that is the intended meaning of the two fields is one of the open questions.

<!-- doc-check: layout=PROGRESS_FIELDS types=PROGRESS -->
| Offset | Size | Field | Type |
|---|---|---|---|
| 0 | 4 | job_id | u32 |
| 4 | 4 | page_no | u32 |
| 8 | 4 | side | u32 |
| 12 | 4 | rows_done | u32 |
| 16 | 4 | rows_total | u32 |

`side` is a u32 here and a u8 in a PAGE header (lpw1.py:118, 149).

### ERROR

An ERROR frame reports one error code for one job, with a message for humans. msg_len counts bytes of UTF-8, not characters: `papier bloqué à l'entrée` in errors.hex is 24 characters and 27 bytes.

<!-- doc-check: layout=ERROR_FIELDS types=ERROR -->
| Offset | Size | Field | Type |
|---|---|---|---|
| 0 | 4 | job_id | u32 |
| 4 | 2 | code | u16 |
| 6 | 2 | msg_len | u16 |
| 8 | variable | message | msg_len bytes of UTF-8 text |

`encode_body` writes the message as UTF-8 and sets msg_len itself (lpw1.py:309-311). `decode_body` refuses a message of another length than msg_len and decodes it as UTF-8, replacing what cannot be decoded (lpw1.py:339-344). The codes are listed under Error codes.

### DEBUG

A DEBUG frame carries one byte naming a channel and then free text, with no length field: the text is whatever follows (lpw1.py:312-313, 345-348). lpw1.py defines no channels. `decode_body` refuses an empty payload; a payload of the channel byte alone yields an empty text. DEBUG travels in both directions, so the DEBUG frame in errors.hex cannot be attributed to one side from the vector alone.

<!-- doc-check: layout=DEBUG_FIELDS types=DEBUG -->
| Offset | Size | Field | Type |
|---|---|---|---|
| 0 | 1 | channel | u8 |
| 1 | variable | text | UTF-8 text up to the end of the payload |

## Error codes

An ERROR frame reports one of seventeen codes. lpw1.py gives each code a number, a name and one property: whether it aborts the job, that is whether it is in JOB_ABORTING_ERRORS (lpw1.py:95). It gives no other meaning, says who raises a code only where lpw1.py raises it itself, and attaches no behaviour to the aborting set. The last column therefore lists only what can be read from lpw1.py and the golden vectors.

<!-- doc-check: error-codes -->
| Code | Name | Constant | Aborts the job | Where lpw1.py raises it or a vector shows it |
|---|---|---|---|---|
| `1` | CRC | E_CRC | no | `decode` and `StreamDecoder.feed` for a frame whose checksum does not match |
| `2` | PROTOCOL | E_PROTOCOL | no | the default code: every other error lpw1.py raises |
| `3` | BUSY | E_BUSY | no | the name only |
| `4` | NO_MEDIA | E_NO_MEDIA | yes | errors.hex, with the message `no paper in tray 1` |
| `5` | JAM | E_JAM | yes | errors.hex, with the message `papier bloqué à l'entrée` |
| `6` | COVER_OPEN | E_COVER_OPEN | yes | the name only |
| `7` | UNSUPPORTED | E_UNSUPPORTED | no | `plane_count` for an unknown plane set, and `validate_page` for an unknown plane set or a page the printer's capabilities do not cover; errors.hex, with the message `plane set 5` |
| `8` | OVERFLOW | E_OVERFLOW | no | the name only |
| `9` | TRANSPORT | E_TRANSPORT | no | the name only |
| `10` | SENSOR | E_SENSOR | yes | the name only |
| `11` | HEAD | E_HEAD | yes | the name only |
| `12` | MOTOR | E_MOTOR | yes | the name only |
| `13` | TEMP | E_TEMP | yes | the name only |
| `14` | HW | E_HW | no | the name only |
| `15` | MEMORY | E_MEMORY | yes | the name only |
| `16` | FUSER | E_FUSER | yes | the name only |
| `17` | IO | E_IO | yes | the name only |

ProtocolError carries the same codes. lpw1.py raises it with E_CRC for a checksum mismatch (lpw1.py:214), with E_UNSUPPORTED only from `plane_count` and `validate_page` (lpw1.py:448, 456, 460, 462, 465, 467, 470, 472), and with E_PROTOCOL, the default (lpw1.py:159), for every other error it raises.

## Job states

The four states a printer can be in:

<!-- doc-check: states -->
| Code | Name | Constant | Where the golden vectors show it |
|---|---|---|---|
| `0` | idle | S_IDLE | job_cmyk_duplex.hex, after COMMIT, with committed 1 |
| `1` | printing | S_PRINTING | job_cmyk_duplex.hex, after the first SWATH |
| `2` | offline | S_OFFLINE | in no vector |
| `3` | error | S_ERROR | in no vector |

lpw1.py defines no job state machine. It names the four states and the fields of a STATE frame and stops there: nothing in the module holds a current state, lists the transitions between states, or checks that a frame is legal in the state the printer is in. `encode` frames any of the twelve types in any order (lpw1.py:179-187), and `decode` accepts any well-formed frame (lpw1.py:190-215). So this document cannot state which frame is legal in which state, nor what the printer reports after CANCEL or after an error that aborts the job. The table above is all the evidence there is: two STATE frames in one vector.

## Flow control

Flow control has four frames and two constants. This is everything lpw1.py says about them:

- DATA_ACK travels from the printer to the host and carries the job id (lpw1.py:55, 114). Nothing else: the frame does not say which swaths or how many it acknowledges.
- WINDOW_SWATHS is 16, commented as the number of swaths the host may have outstanding before a DATA_ACK (lpw1.py:110). No other line of lpw1.py reads it: nothing counts outstanding swaths.
- JOB_END, COMMIT and CANCEL travel from the host to the printer and carry the job id (lpw1.py:52-54, 114).
- JOB_ABORTING_ERRORS names the ten error codes that abort a job (lpw1.py:95). No other line of lpw1.py reads it.

The golden vectors put the frames in this order:

- job_k_simplex.hex: JOB_START, PAGE, SWATH, DATA_ACK, SWATH, PROGRESS, JOB_END, COMMIT. One acknowledge, after the first of two swaths.
- job_cmyk_duplex.hex: JOB_START, PAGE, SWATH, STATE, SWATH, PAGE, SWATH, DATA_ACK, SWATH, JOB_END, PROGRESS, COMMIT, STATE. One acknowledge, after the third of four swaths, the first of the back side.
- errors.hex: JOB_START, ERROR, CANCEL, ERROR, DEBUG, ERROR. The host cancels after the first error, and the printer sends two more ERROR frames for the same job id.

The vectors are recordings of a conversation. lpw1.py would encode and decode the same frames in any other order just as well.

What a host does on receiving DATA_ACK, whether the window of WINDOW_SWATHS counts the swaths of a page or of a whole job, what the printer does on JOB_END, COMMIT or CANCEL, and whether COMMIT may follow an error that aborts the job are not defined; see Open questions.

## Versioning and unknown frames

Every frame carries a version byte, and the capabilities document carries a `protocol` field.

- `encode` writes version 1 (lpw1.py:186).
- `decode` refuses any other version with ProtocolError, code E_PROTOCOL and the message `unsupported version 2` for version 2, before it looks at the length or the checksum (lpw1.py:205-206).
- `validate_capabilities` refuses a document whose protocol is not 1, also with E_PROTOCOL (lpw1.py:418-419).
- The stream decoder does not check the version: `StreamDecoder.feed` unpacks only the type and the length (lpw1.py:263), so a frame with version 2 and a correct checksum is returned like any other.
- lpw1.py has no negotiation. No frame offers or asks for a version, and nothing says what a printer should do with a frame of another version beyond what its two readers do, which differs.

For frame types the same holds with one difference, that nothing in lpw1.py refuses an unknown type at all:

- Twelve type values are defined (lpw1.py:24-35). `encode` frames any value from 0 to 255 (lpw1.py:180-181).
- `decode` and `StreamDecoder.feed` return a frame of any type; its name is `0x7e` for type 126 (lpw1.py:172, 215, 277).
- Only `encode_body` and `decode_body` refuse it, with ProtocolError and the message `no fixed layout for type 0x7e` (lpw1.py:314, 349).

Whether a printer skips a frame of an unknown type in silence or answers with E_UNSUPPORTED is not stated. An unknown error code in an ERROR frame or an unknown state in a STATE frame is returned by `decode_body` without complaint.

A frame does not need to be understood to be skipped: its length field says where it ends. `StreamDecoder.feed` relies on that inside undamaged input; after damage it searches for the next magic instead (see Decoding).

## Decoding

lpw1.py offers three readers. They agree on what a frame is and differ in how they treat damage.

`decode(buf, offset)` reads one frame at `offset` and returns the frame and the offset just past it (lpw1.py:190-215). For everything else it raises ProtocolError:

| Input | Message | code | truncated |
|---|---|---|---|
| offset below 0 or beyond the buffer | `offset out of range: N` | E_PROTOCOL | false |
| fewer than 12 bytes from offset | `truncated header` | E_PROTOCOL | true |
| another magic | `bad magic b'..' at offset N` | E_PROTOCOL | false |
| another version | `unsupported version N` | E_PROTOCOL | false |
| fewer bytes than length announces | `truncated frame` | E_PROTOCOL | true |
| another checksum | `crc mismatch at offset N` | E_CRC | false |

The checks run in the order of the table, so a frame with a wrong version and a bad checksum is reported as the version error. A frame that announces more than MAX_PAYLOAD bytes is not refused: while the buffer is shorter than that, the report is `truncated frame`, the same as for a frame cut off by the end of a buffer.

`iter_frames(buf)` yields every frame from the start of the buffer and stops at the first damaged one by raising the error `decode` raises for it (lpw1.py:218-223).

`StreamDecoder` reads a byte stream (lpw1.py:226-280). `feed(data)` appends the bytes to what is left from earlier calls, returns the frames that are complete and keeps the rest; `buffered` says how many bytes are kept. It never raises ProtocolError. Damage is passed to the `on_error(code, message)` callback given to the constructor, if there is one, and then skipped:

| Situation | Report | What happens next |
|---|---|---|
| bytes before a magic | E_PROTOCOL, `skipped N byte(s) before magic` | those bytes are dropped |
| length above MAX_PAYLOAD | E_PROTOCOL, `oversized frame (N bytes) dropped` | the 12 header bytes are dropped and the next magic is searched from there |
| another checksum | E_CRC, `crc mismatch at stream offset N` | one byte is dropped and the next magic is searched from there |
| no magic in the rest | none | the last three bytes are kept, since a magic may begin in them |
| fewer than 12 bytes, or a frame not complete yet | none | everything is kept until more bytes arrive |

Without a callback, damaged bytes are dropped silently. Inside undamaged input the reader trusts the length field: it takes each frame to start right after the one before, and there it finds the magic, so a magic that appears inside a payload does not disturb it. When fewer than 12 bytes are buffered the reader examines none of them, so a short remainder, up to 11 bytes, stays in `buffered` untouched until more arrive. Two things it does not pass on: it does not check the version (lpw1.py:263), and every frame comes back with flags 0, whatever the header said (lpw1.py:277).

## Worked examples

The golden vectors are four recorded conversations and one empty recording, in `protocol/golden/` (generate_golden.py:146-186). `python3 protocol/generate_golden.py` writes them from lpw1.py, and a change to lpw1.py that alters them fails the codec's tests until the vectors are regenerated on purpose (generate_golden.py:4-10). Each vector is a text file: 16 bytes per line as lowercase hex, after an 8-digit byte offset and two spaces (generate_golden.py:127-132). The file expected.json beside them holds the decoded fields of every frame (generate_golden.py:114-124, 189-196). The offsets in the tables and hex blocks below are byte offsets into the vector file.

SWATH data in the vectors is random bytes from one fixed seed (generate_golden.py:56, 86), so it shows the frame layout and not an image.

Every frame of every vector appears below as hex. Frames up to 64 bytes long are shown whole: the hex always, and a table of their fields where the frame is not one already tabulated. Of the longer ones, the HELLO with the document and the SWATH frames, the hex shows the first 32 bytes, and the table lists the first 16 bytes of the document or of the data and stops there, before the checksum. Each frame has either a table of its fields or the hex alone. The first frame of each kind has the table, and so has every later frame whose other fields differ from an annotated frame of its kind; a frame that differs in job_id, page_no or row only (and, for a SWATH, in its data) is given as hex alone.

### hello

The host probes, the printer answers (generate_golden.py:147-148).

<!-- doc-check: conversation=hello.hex -->
| # | Offset | Length | Type | Fields |
|---|---|---|---|---|
| 0 | 0 | 16 | HELLO |  |
| 1 | 16 | 538 | HELLO | document=518 |

**Frame 0: HELLO, the host's probe, with no payload.**

<!-- doc-check: golden=hello.hex offset=0 length=16 -->
```text
00000000  4c 50 57 31 01 01 00 00 00 00 00 00 b0 a3 5d 3e
```

<!-- doc-check: decode golden=hello.hex offset=0 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `01` | type | `1` HELLO |
| 6 | `00 00` | flags | `0` |
| 8 | `00 00 00 00` | length | `0` |
| 12 | `b0 a3 5d 3e` | crc32 | `0x3e5da3b0` |

**Frame 1: HELLO, the printer's answer, with the capabilities document.**

<!-- doc-check: golden=hello.hex offset=16 length=32 -->
```text
00000010  4c 50 57 31 01 01 00 00 0a 02 00 00 06 02 00 00
00000020  7b 22 70 72 6f 74 6f 63 6f 6c 22 3a 31 2c 22 6d
```

<!-- doc-check: decode golden=hello.hex offset=16 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `01` | type | `1` HELLO |
| 6 | `00 00` | flags | `0` |
| 8 | `0a 02 00 00` | length | `522` |
| 12 | `06 02 00 00` | doc_len | `518` |
| 16 | `7b 22 70 72 6f 74 6f 63 6f 6c 22 3a 31 2c 22 6d` | document | the first 16 of 518 bytes |

### job_k_simplex

One mono page, two swaths, one acknowledge, the job is committed (generate_golden.py:149-159).

<!-- doc-check: conversation=job_k_simplex.hex -->
| # | Offset | Length | Type | Fields |
|---|---|---|---|---|
| 0 | 0 | 20 | JOB_START | job_id=7 |
| 1 | 20 | 36 | PAGE | job_id=7;page_no=1;side=0;tray=1;plane_set=0;reserved=0;width_px=4961;height_px=7016;plane_count=1;reserved2=0 |
| 2 | 56 | 1278 | SWATH | job_id=7;page_no=1;row=0;rows=2;width_px=4961;plane_count=1;row_bytes=621;data=1242 |
| 3 | 1334 | 20 | DATA_ACK | job_id=7 |
| 4 | 1354 | 1278 | SWATH | job_id=7;page_no=1;row=2;rows=2;width_px=4961;plane_count=1;row_bytes=621;data=1242 |
| 5 | 2632 | 36 | PROGRESS | job_id=7;page_no=1;side=0;rows_done=4;rows_total=7016 |
| 6 | 2668 | 20 | JOB_END | job_id=7 |
| 7 | 2688 | 20 | COMMIT | job_id=7 |

**Frame 0: JOB_START.**

<!-- doc-check: golden=job_k_simplex.hex offset=0 length=20 -->
```text
00000000  4c 50 57 31 01 06 00 00 04 00 00 00 07 00 00 00
00000010  cd 6f da 19
```

<!-- doc-check: decode golden=job_k_simplex.hex offset=0 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `06` | type | `6` JOB_START |
| 6 | `00 00` | flags | `0` |
| 8 | `04 00 00 00` | length | `4` |
| 12 | `07 00 00 00` | job_id | `7` |
| 16 | `cd 6f da 19` | crc32 | `0x19da6fcd` |

**Frame 1: PAGE, the front of page 1, black only.**

<!-- doc-check: golden=job_k_simplex.hex offset=20 length=36 -->
```text
00000014  4c 50 57 31 01 02 00 00 14 00 00 00 07 00 00 00
00000024  01 00 00 00 00 01 00 00 61 13 68 1b 01 00 00 00
00000034  34 f6 89 b4
```

<!-- doc-check: decode golden=job_k_simplex.hex offset=20 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `02` | type | `2` PAGE |
| 6 | `00 00` | flags | `0` |
| 8 | `14 00 00 00` | length | `20` |
| 12 | `07 00 00 00` | job_id | `7` |
| 16 | `01 00 00 00` | page_no | `1` |
| 20 | `00` | side | `0` front |
| 21 | `01` | tray | `1` |
| 22 | `00` | plane_set | `0` PLANE_SET_K |
| 23 | `00` | reserved | `0` |
| 24 | `61 13` | width_px | `4961` |
| 26 | `68 1b` | height_px | `7016` |
| 28 | `01 00` | plane_count | `1` |
| 30 | `00 00` | reserved2 | `0` |
| 32 | `34 f6 89 b4` | crc32 | `0xb489f634` |

**Frame 2: SWATH, rows 0 and 1.**

<!-- doc-check: golden=job_k_simplex.hex offset=56 length=32 -->
```text
00000038  4c 50 57 31 01 04 00 00 ee 04 00 00 07 00 00 00
00000048  01 00 00 00 00 00 00 00 02 00 61 13 01 00 6d 02
```

<!-- doc-check: decode golden=job_k_simplex.hex offset=56 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `04` | type | `4` SWATH |
| 6 | `00 00` | flags | `0` |
| 8 | `ee 04 00 00` | length | `1262` |
| 12 | `07 00 00 00` | job_id | `7` |
| 16 | `01 00 00 00` | page_no | `1` |
| 20 | `00 00 00 00` | row | `0` |
| 24 | `02 00` | rows | `2` |
| 26 | `61 13` | width_px | `4961` |
| 28 | `01 00` | plane_count | `1` |
| 30 | `6d 02` | row_bytes | `621` |
| 32 | `5a 42 8b 9b 03 68 fb 16 48 6f 0f 89 9e 60 50 f4` | data | the first 16 of 1242 bytes |

**Frame 3: DATA_ACK.**

<!-- doc-check: golden=job_k_simplex.hex offset=1334 length=20 -->
```text
00000536  4c 50 57 31 01 16 00 00 04 00 00 00 07 00 00 00
00000546  06 ab 2c b7
```

<!-- doc-check: decode golden=job_k_simplex.hex offset=1334 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `16` | type | `22` DATA_ACK |
| 6 | `00 00` | flags | `0` |
| 8 | `04 00 00 00` | length | `4` |
| 12 | `07 00 00 00` | job_id | `7` |
| 16 | `06 ab 2c b7` | crc32 | `0xb72cab06` |

**Frame 4: SWATH, rows 2 and 3.**

<!-- doc-check: golden=job_k_simplex.hex offset=1354 length=32 -->
```text
0000054a  4c 50 57 31 01 04 00 00 ee 04 00 00 07 00 00 00
0000055a  01 00 00 00 02 00 00 00 02 00 61 13 01 00 6d 02
```

**Frame 5: PROGRESS.**

<!-- doc-check: golden=job_k_simplex.hex offset=2632 length=36 -->
```text
00000a48  4c 50 57 31 01 12 00 00 14 00 00 00 07 00 00 00
00000a58  01 00 00 00 00 00 00 00 04 00 00 00 68 1b 00 00
00000a68  91 75 84 40
```

<!-- doc-check: decode golden=job_k_simplex.hex offset=2632 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `12` | type | `18` PROGRESS |
| 6 | `00 00` | flags | `0` |
| 8 | `14 00 00 00` | length | `20` |
| 12 | `07 00 00 00` | job_id | `7` |
| 16 | `01 00 00 00` | page_no | `1` |
| 20 | `00 00 00 00` | side | `0` front |
| 24 | `04 00 00 00` | rows_done | `4` |
| 28 | `68 1b 00 00` | rows_total | `7016` |
| 32 | `91 75 84 40` | crc32 | `0x40847591` |

**Frame 6: JOB_END.**

<!-- doc-check: golden=job_k_simplex.hex offset=2668 length=20 -->
```text
00000a6c  4c 50 57 31 01 08 00 00 04 00 00 00 07 00 00 00
00000a7c  cb 44 ac 4b
```

<!-- doc-check: decode golden=job_k_simplex.hex offset=2668 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `08` | type | `8` JOB_END |
| 6 | `00 00` | flags | `0` |
| 8 | `04 00 00 00` | length | `4` |
| 12 | `07 00 00 00` | job_id | `7` |
| 16 | `cb 44 ac 4b` | crc32 | `0x4bac44cb` |

**Frame 7: COMMIT.**

<!-- doc-check: golden=job_k_simplex.hex offset=2688 length=20 -->
```text
00000a80  4c 50 57 31 01 0a 00 00 04 00 00 00 07 00 00 00
00000a90  0a fd c0 13
```

<!-- doc-check: decode golden=job_k_simplex.hex offset=2688 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `0a` | type | `10` COMMIT |
| 6 | `00 00` | flags | `0` |
| 8 | `04 00 00 00` | length | `4` |
| 12 | `07 00 00 00` | job_id | `7` |
| 16 | `0a fd c0 13` | crc32 | `0x13c0fd0a` |

### job_cmyk_duplex

A CMYK page printed on both sides, printer status frames interleaved (generate_golden.py:160-175). The frames have the layouts shown above with other values. The hex shows every frame except the four SWATH frames whole; of those it shows the first 32 bytes. The two PAGE headers, the first SWATH, the two STATE frames and the PROGRESS frame are annotated: they show what this vector adds.

<!-- doc-check: conversation=job_cmyk_duplex.hex -->
| # | Offset | Length | Type | Fields |
|---|---|---|---|---|
| 0 | 0 | 20 | JOB_START | job_id=9 |
| 1 | 20 | 36 | PAGE | job_id=9;page_no=1;side=0;tray=1;plane_set=1;reserved=0;width_px=4961;height_px=7016;plane_count=4;reserved2=0 |
| 2 | 56 | 5004 | SWATH | job_id=9;page_no=1;row=0;rows=2;width_px=4961;plane_count=4;row_bytes=621;data=4968 |
| 3 | 5060 | 36 | STATE | state=1;tray=1;media=0;duplex=1;media_present=1;cover_open=0;committed=0;reserved=0;job_id=9;pages_completed=0;error_code=0 |
| 4 | 5096 | 5004 | SWATH | job_id=9;page_no=1;row=2;rows=2;width_px=4961;plane_count=4;row_bytes=621;data=4968 |
| 5 | 10100 | 36 | PAGE | job_id=9;page_no=1;side=1;tray=1;plane_set=1;reserved=0;width_px=4961;height_px=7016;plane_count=4;reserved2=0 |
| 6 | 10136 | 5004 | SWATH | job_id=9;page_no=1;row=4;rows=2;width_px=4961;plane_count=4;row_bytes=621;data=4968 |
| 7 | 15140 | 20 | DATA_ACK | job_id=9 |
| 8 | 15160 | 5004 | SWATH | job_id=9;page_no=1;row=6;rows=2;width_px=4961;plane_count=4;row_bytes=621;data=4968 |
| 9 | 20164 | 20 | JOB_END | job_id=9 |
| 10 | 20184 | 36 | PROGRESS | job_id=9;page_no=1;side=1;rows_done=8;rows_total=7016 |
| 11 | 20220 | 20 | COMMIT | job_id=9 |
| 12 | 20240 | 36 | STATE | state=0;tray=1;media=0;duplex=1;media_present=0;cover_open=0;committed=1;reserved=0;job_id=9;pages_completed=1;error_code=0 |

**Frame 0: JOB_START.**

<!-- doc-check: golden=job_cmyk_duplex.hex offset=0 length=20 -->
```text
00000000  4c 50 57 31 01 06 00 00 04 00 00 00 09 00 00 00
00000010  fe 18 05 f9
```

**Frame 1: PAGE, the front of page 1, four planes.**

<!-- doc-check: golden=job_cmyk_duplex.hex offset=20 length=36 -->
```text
00000014  4c 50 57 31 01 02 00 00 14 00 00 00 09 00 00 00
00000024  01 00 00 00 00 01 01 00 61 13 68 1b 04 00 00 00
00000034  5f 26 6d 75
```

<!-- doc-check: decode golden=job_cmyk_duplex.hex offset=20 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `02` | type | `2` PAGE |
| 6 | `00 00` | flags | `0` |
| 8 | `14 00 00 00` | length | `20` |
| 12 | `09 00 00 00` | job_id | `9` |
| 16 | `01 00 00 00` | page_no | `1` |
| 20 | `00` | side | `0` front |
| 21 | `01` | tray | `1` |
| 22 | `01` | plane_set | `1` PLANE_SET_CMYK |
| 23 | `00` | reserved | `0` |
| 24 | `61 13` | width_px | `4961` |
| 26 | `68 1b` | height_px | `7016` |
| 28 | `04 00` | plane_count | `4` |
| 30 | `00 00` | reserved2 | `0` |
| 32 | `5f 26 6d 75` | crc32 | `0x756d265f` |

**Frame 2: SWATH, rows 0 and 1.**

<!-- doc-check: golden=job_cmyk_duplex.hex offset=56 length=32 -->
```text
00000038  4c 50 57 31 01 04 00 00 7c 13 00 00 09 00 00 00
00000048  01 00 00 00 00 00 00 00 02 00 61 13 04 00 6d 02
```

<!-- doc-check: decode golden=job_cmyk_duplex.hex offset=56 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `04` | type | `4` SWATH |
| 6 | `00 00` | flags | `0` |
| 8 | `7c 13 00 00` | length | `4988` |
| 12 | `09 00 00 00` | job_id | `9` |
| 16 | `01 00 00 00` | page_no | `1` |
| 20 | `00 00 00 00` | row | `0` |
| 24 | `02 00` | rows | `2` |
| 26 | `61 13` | width_px | `4961` |
| 28 | `04 00` | plane_count | `4` |
| 30 | `6d 02` | row_bytes | `621` |
| 32 | `5a 42 8b 9b 03 68 fb 16 48 6f 0f 89 9e 60 50 f4` | data | the first 16 of 4968 bytes |

**Frame 3: STATE, printing.**

<!-- doc-check: golden=job_cmyk_duplex.hex offset=5060 length=36 -->
```text
000013c4  4c 50 57 31 01 10 00 00 14 00 00 00 01 01 00 01
000013d4  01 00 00 00 09 00 00 00 00 00 00 00 00 00 00 00
000013e4  cb 32 f9 be
```

<!-- doc-check: decode golden=job_cmyk_duplex.hex offset=5060 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `10` | type | `16` STATE |
| 6 | `00 00` | flags | `0` |
| 8 | `14 00 00 00` | length | `20` |
| 12 | `01` | state | `1` printing |
| 13 | `01` | tray | `1` |
| 14 | `00` | media | `0` |
| 15 | `01` | duplex | `1` |
| 16 | `01` | media_present | `1` |
| 17 | `00` | cover_open | `0` |
| 18 | `00` | committed | `0` |
| 19 | `00` | reserved | `0` |
| 20 | `09 00 00 00` | job_id | `9` |
| 24 | `00 00 00 00` | pages_completed | `0` |
| 28 | `00 00 00 00` | error_code | `0` |
| 32 | `cb 32 f9 be` | crc32 | `0xbef932cb` |

**Frame 4: SWATH, rows 2 and 3.**

<!-- doc-check: golden=job_cmyk_duplex.hex offset=5096 length=32 -->
```text
000013e8  4c 50 57 31 01 04 00 00 7c 13 00 00 09 00 00 00
000013f8  01 00 00 00 02 00 00 00 02 00 61 13 04 00 6d 02
```

**Frame 5: PAGE, the back of page 1.**

<!-- doc-check: golden=job_cmyk_duplex.hex offset=10100 length=36 -->
```text
00002774  4c 50 57 31 01 02 00 00 14 00 00 00 09 00 00 00
00002784  01 00 00 00 01 01 01 00 61 13 68 1b 04 00 00 00
00002794  30 6a c8 ee
```

<!-- doc-check: decode golden=job_cmyk_duplex.hex offset=10100 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `02` | type | `2` PAGE |
| 6 | `00 00` | flags | `0` |
| 8 | `14 00 00 00` | length | `20` |
| 12 | `09 00 00 00` | job_id | `9` |
| 16 | `01 00 00 00` | page_no | `1` |
| 20 | `01` | side | `1` back |
| 21 | `01` | tray | `1` |
| 22 | `01` | plane_set | `1` PLANE_SET_CMYK |
| 23 | `00` | reserved | `0` |
| 24 | `61 13` | width_px | `4961` |
| 26 | `68 1b` | height_px | `7016` |
| 28 | `04 00` | plane_count | `4` |
| 30 | `00 00` | reserved2 | `0` |
| 32 | `30 6a c8 ee` | crc32 | `0xeec86a30` |

**Frame 6: SWATH, rows 4 and 5, the first of the back side.**

<!-- doc-check: golden=job_cmyk_duplex.hex offset=10136 length=32 -->
```text
00002798  4c 50 57 31 01 04 00 00 7c 13 00 00 09 00 00 00
000027a8  01 00 00 00 04 00 00 00 02 00 61 13 04 00 6d 02
```

**Frame 7: DATA_ACK.**

<!-- doc-check: golden=job_cmyk_duplex.hex offset=15140 length=20 -->
```text
00003b24  4c 50 57 31 01 16 00 00 04 00 00 00 09 00 00 00
00003b34  35 dc f3 57
```

**Frame 8: SWATH, rows 6 and 7.**

<!-- doc-check: golden=job_cmyk_duplex.hex offset=15160 length=32 -->
```text
00003b38  4c 50 57 31 01 04 00 00 7c 13 00 00 09 00 00 00
00003b48  01 00 00 00 06 00 00 00 02 00 61 13 04 00 6d 02
```

**Frame 9: JOB_END.**

<!-- doc-check: golden=job_cmyk_duplex.hex offset=20164 length=20 -->
```text
00004ec4  4c 50 57 31 01 08 00 00 04 00 00 00 09 00 00 00
00004ed4  f8 33 73 ab
```

**Frame 10: PROGRESS, for the back side.**

<!-- doc-check: golden=job_cmyk_duplex.hex offset=20184 length=36 -->
```text
00004ed8  4c 50 57 31 01 12 00 00 14 00 00 00 09 00 00 00
00004ee8  01 00 00 00 01 00 00 00 08 00 00 00 68 1b 00 00
00004ef8  d6 67 76 95
```

<!-- doc-check: decode golden=job_cmyk_duplex.hex offset=20184 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `12` | type | `18` PROGRESS |
| 6 | `00 00` | flags | `0` |
| 8 | `14 00 00 00` | length | `20` |
| 12 | `09 00 00 00` | job_id | `9` |
| 16 | `01 00 00 00` | page_no | `1` |
| 20 | `01 00 00 00` | side | `1` back |
| 24 | `08 00 00 00` | rows_done | `8` |
| 28 | `68 1b 00 00` | rows_total | `7016` |
| 32 | `d6 67 76 95` | crc32 | `0x957667d6` |

**Frame 11: COMMIT.**

<!-- doc-check: golden=job_cmyk_duplex.hex offset=20220 length=20 -->
```text
00004efc  4c 50 57 31 01 0a 00 00 04 00 00 00 09 00 00 00
00004f0c  39 8a 1f f3
```

**Frame 12: STATE, idle, the job committed.**

<!-- doc-check: golden=job_cmyk_duplex.hex offset=20240 length=36 -->
```text
00004f10  4c 50 57 31 01 10 00 00 14 00 00 00 00 01 00 01
00004f20  00 00 01 00 09 00 00 00 01 00 00 00 00 00 00 00
00004f30  f4 79 53 24
```

<!-- doc-check: decode golden=job_cmyk_duplex.hex offset=20240 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `10` | type | `16` STATE |
| 6 | `00 00` | flags | `0` |
| 8 | `14 00 00 00` | length | `20` |
| 12 | `00` | state | `0` idle |
| 13 | `01` | tray | `1` |
| 14 | `00` | media | `0` |
| 15 | `01` | duplex | `1` |
| 16 | `00` | media_present | `0` |
| 17 | `00` | cover_open | `0` |
| 18 | `01` | committed | `1` |
| 19 | `00` | reserved | `0` |
| 20 | `09 00 00 00` | job_id | `9` |
| 24 | `01 00 00 00` | pages_completed | `1` |
| 28 | `00 00 00 00` | error_code | `0` |
| 32 | `f4 79 53 24` | crc32 | `0x245379f4` |

### errors

Error reporting, one message in plain letters and one with accented letters, a cancellation, debug output (generate_golden.py:176-184). Every frame is shown whole.

<!-- doc-check: conversation=errors.hex -->
| # | Offset | Length | Type | Fields |
|---|---|---|---|---|
| 0 | 0 | 20 | JOB_START | job_id=3 |
| 1 | 20 | 42 | ERROR | job_id=3;code=4 |
| 2 | 62 | 20 | CANCEL | job_id=3 |
| 3 | 82 | 51 | ERROR | job_id=3;code=5 |
| 4 | 133 | 28 | DEBUG | channel=1 |
| 5 | 161 | 35 | ERROR | job_id=3;code=7 |

**Frame 0: JOB_START.**

<!-- doc-check: golden=errors.hex offset=0 length=20 -->
```text
00000000  4c 50 57 31 01 06 00 00 04 00 00 00 03 00 00 00
00000010  9a f8 b8 96
```

**Frame 1: ERROR, no media, a message in plain letters.**

<!-- doc-check: golden=errors.hex offset=20 length=42 -->
```text
00000014  4c 50 57 31 01 14 00 00 1a 00 00 00 03 00 00 00
00000024  04 00 12 00 6e 6f 20 70 61 70 65 72 20 69 6e 20
00000034  74 72 61 79 20 31 88 63 17 a0
```

<!-- doc-check: decode golden=errors.hex offset=20 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `14` | type | `20` ERROR |
| 6 | `00 00` | flags | `0` |
| 8 | `1a 00 00 00` | length | `26` |
| 12 | `03 00 00 00` | job_id | `3` |
| 16 | `04 00` | code | `4` NO_MEDIA |
| 18 | `12 00` | msg_len | `18` |
| 20 | `6e 6f 20 70 61 70 65 72 20 69 6e 20 74 72 61 79 20 31` | message | `no paper in tray 1` |
| 38 | `88 63 17 a0` | crc32 | `0xa0176388` |

**Frame 2: CANCEL.**

<!-- doc-check: golden=errors.hex offset=62 length=20 -->
```text
0000003e  4c 50 57 31 01 0c 00 00 04 00 00 00 03 00 00 00
0000004e  1e a0 17 74
```

<!-- doc-check: decode golden=errors.hex offset=62 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `0c` | type | `12` CANCEL |
| 6 | `00 00` | flags | `0` |
| 8 | `04 00 00 00` | length | `4` |
| 12 | `03 00 00 00` | job_id | `3` |
| 16 | `1e a0 17 74` | crc32 | `0x7417a01e` |

**Frame 3: ERROR, a jam, a message with accented characters.**

<!-- doc-check: golden=errors.hex offset=82 length=51 -->
```text
00000052  4c 50 57 31 01 14 00 00 23 00 00 00 03 00 00 00
00000062  05 00 1b 00 70 61 70 69 65 72 20 62 6c 6f 71 75
00000072  c3 a9 20 c3 a0 20 6c 27 65 6e 74 72 c3 a9 65 75
00000082  a0 5d e1
```

<!-- doc-check: decode golden=errors.hex offset=82 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `14` | type | `20` ERROR |
| 6 | `00 00` | flags | `0` |
| 8 | `23 00 00 00` | length | `35` |
| 12 | `03 00 00 00` | job_id | `3` |
| 16 | `05 00` | code | `5` JAM |
| 18 | `1b 00` | msg_len | `27` |
| 20 | `70 61 70 69 65 72 20 62 6c 6f 71 75 c3 a9 20 c3 a0 20 6c 27 65 6e 74 72 c3 a9 65` | message | `papier bloqué à l'entrée` |
| 47 | `75 a0 5d e1` | crc32 | `0xe15da075` |

**Frame 4: DEBUG.**

<!-- doc-check: golden=errors.hex offset=133 length=28 -->
```text
00000085  4c 50 57 31 01 18 00 00 0c 00 00 00 01 73 74 61
00000095  74 65 3d 65 72 72 6f 72 ca 4b ce 3d
```

<!-- doc-check: decode golden=errors.hex offset=133 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `18` | type | `24` DEBUG |
| 6 | `00 00` | flags | `0` |
| 8 | `0c 00 00 00` | length | `12` |
| 12 | `01` | channel | `1` |
| 13 | `73 74 61 74 65 3d 65 72 72 6f 72` | text | `state=error` |
| 24 | `ca 4b ce 3d` | crc32 | `0x3dce4bca` |

**Frame 5: ERROR, unsupported.**

<!-- doc-check: golden=errors.hex offset=161 length=35 -->
```text
000000a1  4c 50 57 31 01 14 00 00 13 00 00 00 03 00 00 00
000000b1  07 00 0b 00 70 6c 61 6e 65 20 73 65 74 20 35 45
000000c1  9b 72 6d
```

<!-- doc-check: decode golden=errors.hex offset=161 -->
| Offset | Bytes | Field | Value |
|---|---|---|---|
| 0 | `4c 50 57 31` | magic | `LPW1` |
| 4 | `01` | version | `1` |
| 5 | `14` | type | `20` ERROR |
| 6 | `00 00` | flags | `0` |
| 8 | `13 00 00 00` | length | `19` |
| 12 | `03 00 00 00` | job_id | `3` |
| 16 | `07 00` | code | `7` UNSUPPORTED |
| 18 | `0b 00` | msg_len | `11` |
| 20 | `70 6c 61 6e 65 20 73 65 74 20 35` | message | `plane set 5` |
| 31 | `45 9b 72 6d` | crc32 | `0x6d729b45` |

### empty

empty.hex holds no bytes at all: an empty recording is a valid vector and yields no frame (generate_golden.py:185).

<!-- doc-check: conversation=empty.hex -->
| # | Offset | Length | Type | Fields |
|---|---|---|---|---|

## Open questions

lpw1.py is silent, unclear or doubtful on the points below. Each entry names the lines that do not settle it. None of them is resolved in this document: they are for the host and firmware sides to decide and for lpw1.py to state once decided.

1. **Transport.** lpw1.py names none; the docstring of `StreamDecoder` mentions serial connections and sockets (lpw1.py:227) and nothing else does. Whether LPW-1 runs over USB, and what a transport may do to a frame, is stated nowhere in the code.

2. **Job state machine.** Four states are named (lpw1.py:98-102) and no state machine exists: nothing holds the current state, lists transitions, or checks that a frame is legal in the state the printer is in. `encode` frames any type in any order (lpw1.py:179-187) and `decode` accepts any well-formed frame (lpw1.py:190-215). Which frame is legal in which state, and what the printer reports after CANCEL or after an error that aborts the job, cannot be read from lpw1.py. errors.hex sends no STATE frame after its CANCEL; its DEBUG text says `state=error`.

3. **When frames are sent.** lpw1.py fixes the direction of each type (lpw1.py:52-55) and no more. It does not say that a job must start with JOB_START, that SWATH frames must follow their PAGE header, or when the printer must send STATE or PROGRESS. The golden vectors are the only evidence, and they differ from each other: PROGRESS comes before JOB_END in job_k_simplex.hex and after it in job_cmyk_duplex.hex.

4. **Meaning of the states and of the STATE fields.** STATE_FIELDS names eleven fields (lpw1.py:136-148). Nothing says what `media`, `duplex`, `media_present` or `committed` hold, what `pages_completed` counts, or whether `error_code` uses the error codes of lpw1.py:58-74. That field is 0 in both STATE frames of the vectors, and nothing in lpw1.py or generate_golden.py ever sets it to anything else. The states offline and error appear in no vector.

5. **Flow control.** WINDOW_SWATHS is 16, commented as the swaths the host may have outstanding before a DATA_ACK (lpw1.py:110), and no other line reads it. DATA_ACK carries a job id only (lpw1.py:114), so it does not say which swaths it acknowledges. Whether the window counts the swaths of a page or of a whole job, and what the host does on receiving a DATA_ACK, is not defined. The vectors acknowledge after the first of two swaths and after the third of four (generate_golden.py:154, 169).

6. **JOB_END, COMMIT and CANCEL.** The three carry a job id and nothing else (lpw1.py:114, 303-304). lpw1.py does not say what the printer does on any of them, whether it answers, or whether JOB_END must precede COMMIT. In job_k_simplex.hex COMMIT is the last frame (generate_golden.py:157-158). In job_cmyk_duplex.hex a PROGRESS frame lies between JOB_END and COMMIT, and one STATE frame follows the COMMIT with `committed` set to 1 (generate_golden.py:171-174). Whether any of these printer frames is an answer is not said.

7. **JOB_ABORTING_ERRORS.** Ten codes are listed as aborting a job (lpw1.py:95) and the set is read by no other line. Whether the host must send CANCEL after such an error, whether a job survives the other seven codes, and what the printer does next are not defined. In errors.hex the host cancels after E_NO_MEDIA, and the printer then reports E_JAM and E_UNSUPPORTED for the same job id (generate_golden.py:179-183).

8. **Meaning of the error codes.** lpw1.py:58-94 gives a number and a name to each code. lpw1.py itself raises only E_CRC, E_PROTOCOL and E_UNSUPPORTED. It does not say when a printer raises the other fourteen, or how a host recovers from any of them. The line between E_PROTOCOL and E_UNSUPPORTED is also open to question: a plane_count that does not match its plane_set is E_PROTOCOL (lpw1.py:457-458) while an unknown plane_set is E_UNSUPPORTED (lpw1.py:455-456), and every bad capabilities document is E_PROTOCOL (lpw1.py:414-440), including one that announces another protocol version.

9. **Plane order inside SWATH data.** The data is rows times plane_count times row_bytes bytes (lpw1.py:329, 357-358). Whether planes are stored one after another or interleaved row by row, which plane comes first, and what a set bit means are not said. The capabilities key planes_interleaved suggests an answer and is checked for presence only (lpw1.py:408, 415-417). The vectors fill the data with random bytes (generate_golden.py:86).

10. **Row numbering on the back side of a page.** `row` plus `rows` must not pass the PAGE header's height_px (lpw1.py:482-483), so rows are counted within one side. job_cmyk_duplex.hex nevertheless continues the numbering across the two sides of page 1: the back side's SWATH frames say row 4 and row 6 (generate_golden.py:168, 170), and its PROGRESS frame says rows_done 8 for side 1 (generate_golden.py:172). Whether `row` restarts at 0 on each side, and whether rows_done counts one side or the whole page, is not stated.

11. **Printable area and the back side's image.** `printable` and the duplex key `back_transform` are in the reference document (generate_golden.py:39, 44) and no function of lpw1.py reads either value: `printable` is checked for presence alone (lpw1.py:406, 415-417), and `back_transform` is read nowhere; its name appears once, in the text of the error raised for a bad duplex entry (lpw1.py:438-440). No frame carries an origin. How rows map onto the printable area, and how the host transforms the back side's raster, is not defined.

12. **Resolution and swath height.** The capabilities document states `dpi` and `swath.rows` (lpw1.py:403-404; generate_golden.py:41-43), and no frame carries a resolution. lpw1.py does not read `swath.rows`: `validate_swath` accepts 1 to 65535 rows (lpw1.py:480-481), the reference document says 50 and the vectors use 2 (generate_golden.py:29-30). Whether a host must render at the stated resolution and cut pages into swaths of the stated height is not defined.

13. **Reserved fields.** PAGE has `reserved` and `reserved2` (lpw1.py:121, 125), and STATE has `reserved` (lpw1.py:144). `encode_body` sends 0 for them when the caller omits them (lpw1.py:284-286), and no reader checks them. Whether a receiver must ignore them or refuse a non-zero value is not stated.

14. **Tray 0.** `validate_page` accepts tray 0 on every printer, commented as the printer's default (lpw1.py:468-470), although tray ids must be positive (lpw1.py:436-437). No vector uses tray 0, and no document lists it.

15. **Unknown frame types.** Twelve type values are defined (lpw1.py:24-35). For the others lpw1.py says nothing: `encode` frames any of them (lpw1.py:180-181), `decode` and `StreamDecoder.feed` return them under the name `0xnn` (lpw1.py:172, 215, 277), and only `encode_body` and `decode_body` refuse them (lpw1.py:314, 349). Whether a printer skips a frame of an unknown type in silence or answers with E_UNSUPPORTED is not defined. An unknown error code in an ERROR frame or an unknown state in a STATE frame is returned by `decode_body` without complaint.

16. **Unknown versions.** `decode` refuses a frame whose version is not 1 (lpw1.py:205-206). `StreamDecoder.feed` never reads the version byte (lpw1.py:263) and returns such a frame when its checksum is good, so the two readers disagree. No frame offers or asks for a version, and nothing says whether a printer may keep reading after a frame of another version.

17. **Flags.** No flag bit is defined. `decode` returns the flags of the header (lpw1.py:215), and `StreamDecoder.feed` returns 0 for every frame (lpw1.py:263, 277), so a reader built on the stream decoder cannot see them. Whether flags are meant to be used at all is open.

18. **MAX_PAYLOAD in `decode`.** `encode` and `StreamDecoder.feed` enforce the limit (lpw1.py:184-185, 265-268); `decode` does not (lpw1.py:207-210). A frame that announces a payload above the limit yields `truncated frame`, the same report as for a frame cut off by the end of the buffer, and the two cannot be told apart.

19. **Errors that are not ProtocolError.** `encode` and `encode_hello` raise ValueError (lpw1.py:180-185, 380-381). `encode_body` raises KeyError for a SWATH without width_px (lpw1.py:301) and struct.error for a message longer than 65535 bytes (lpw1.py:311). `unpack_row` raises IndexError when more bits are asked for than the data holds (lpw1.py:371-373). ProtocolError is itself a ValueError (lpw1.py:156), so a caller that catches ValueError catches every ProtocolError as well, but none of the KeyError, struct.error or IndexError above.

20. **decode_hello and damaged documents.** `json.loads` and the UTF-8 decoding at lpw1.py:392 raise their own errors, which are not ProtocolError, and a document that is valid JSON but not an object is returned as it is.

21. **Validation is a separate step.** Nothing in `encode`, `decode`, `encode_body` or `decode_body` calls `validate_capabilities`, `validate_page` or `validate_swath`. `encode_body` packs any values, a PAGE header with side 2 for example, and `decode_body` returns them. While decoding, `decode_body` checks the size of the fixed part (lpw1.py:291-292), the SWATH data length (lpw1.py:329-331), the ERROR message length (lpw1.py:342-343) and that a DEBUG payload is not empty (lpw1.py:346-347), and nothing else; `encode_body` does not check the length of SWATH data at all (lpw1.py:302). Whether a printer must run the three validators on what it receives is not said.

22. **HELLO.** `encode_body` and `decode_body` refuse the type (lpw1.py:314, 349); HELLO has a pair of functions of its own (lpw1.py:377-392). A HELLO with no payload passes `decode` and `StreamDecoder.feed` and is refused by `decode_hello` (lpw1.py:387-388). That the host's probe is empty, and that the printer must answer it, is shown by hello.hex alone.

23. **The capabilities document is checked in part.** Of its fifteen keys, `validate_capabilities` reads the values of nine and checks six for presence only (lpw1.py:395-440). The entries of `colors` are first read by `validate_page`, which takes each to be a list of plane letters (lpw1.py:459). A document that is valid JSON but has the wrong shape raises TypeError or AttributeError instead of ProtocolError, for example when `page` is not an object (lpw1.py:432) or `planes` is not a list (lpw1.py:423).

24. **Stream offsets in reports.** The offset in `crc mismatch at stream offset N` (lpw1.py:273) and the count in `skipped N byte(s) before magic` (lpw1.py:259) are measured from the start of the decoder's buffer for the current call, which holds only the bytes left over from earlier calls plus the new ones (lpw1.py:247, 279). A caller that feeds the stream in pieces cannot locate the damage from these numbers.

25. **`_VARIABLE`.** It is defined (lpw1.py:153) and used nowhere. The field tables hold fixed fields only; the variable parts of SWATH, ERROR and DEBUG are appended by hand (lpw1.py:302, 311, 313).

26. **Widths of the same concept differ.** `side` is a u8 in a PAGE header and a u32 in PROGRESS (lpw1.py:118, 149). An error's `code` is a u16, and a STATE frame's `error_code` is a u32 (lpw1.py:147, 150). If the two are meant to hold the same numbering, a STATE frame can report values that no ERROR frame can.

27. **`iter_frames`.** Its return annotation names Iterator (lpw1.py:218), which lpw1.py does not import (lpw1.py:13). The annotation is never evaluated because of `from __future__ import annotations` (lpw1.py:7), so the function works; a type checker, or `typing.get_type_hints`, does not.

28. **Comparisons by equality.** `validate_page` tests `side` and `tray` with `in` (lpw1.py:453, 468), so True is accepted as the back side and as tray 1. On the wire both fields are integers of a fixed width, so this only matters to a caller that passes other types.

29. **Two limits for one document.** `encode_hello` accepts a document of up to 4294967295 bytes (lpw1.py:380-381), and `encode` refuses a payload above MAX_PAYLOAD (lpw1.py:184-185), so the larger limit can never be used through `encode`.
