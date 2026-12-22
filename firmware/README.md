# The librejet firmware

The firmware of a librejet printer, and the LPW-1 wire protocol in C.

This is the skeleton: the protocol library, its tests against the golden
vectors, a cross-check against the reference codec, and a small host program
that reads a vector and prints the frames it holds.  The printer itself —
the motion, the head, the paper path — is still to come; see the
[roadmap](../docs/ROADMAP.md).

## Build and test

Everything is built inside the development shell, which brings CMake, a C
compiler and Python 3:

```sh
nix develop
cmake -S firmware -B build/fw-host -DCMAKE_BUILD_TYPE=Debug -DLP_PLATFORM=host
cmake --build build/fw-host
ctest --test-dir build/fw-host --output-on-failure
```

`tools/check.sh fast` runs the same build after the Python tests.

Four tests are registered with ctest:

| Test | What it checks |
|---|---|
| `lpw1_unit` | the framing, the payload layouts and the streaming parser |
| `lpw1_golden_vectors` | every vector of `protocol/golden/` against `protocol/golden/expected.json` |
| `lpw1_crosscheck` | the C library against `protocol/lpw1.py`, frame by frame and on damaged streams |
| `lpw1_gen_vectors` | that the generator of the golden vectors writes only what agrees with the JSON |

The golden vectors are generated from the JSON at build time by
`firmware/tests/gen_vectors.py`, so the JSON stays the authority: the
generator refuses to write anything when the bytes and the JSON disagree.
Python 3 is needed for that, which the development shell has.

The cross-check (`firmware/tests/crosscheck.py`) encodes 2000 frames with
the reference codec, reads them with the C library and compares them field
by field and byte for byte; then it does the same with 173 damaged streams,
read in chunks of one, three and seven bytes and in one piece.  It says
where the two readers find a different number of frames and why: the C
refuses what the reference hands out, and each refusal is one of the rules
of the table below.

The host program reads a vector and prints what is in it:

```sh
build/fw-host/lpfw-host protocol/golden/job_k_simplex.hex
build/fw-host/lpfw-host --stream protocol/golden/job_k_simplex.hex
```

## The targets

`LP_PLATFORM` says what the firmware is built for:

| `LP_PLATFORM` | What it does |
|---|---|
| `host` | builds the protocol library, the tests and the host program |
| `rp2040` | a documented stub: the Raspberry Pi Pico target is not written yet, and the build stops with a message saying so |

The Pico target will need the SDK (`PICO_SDK_PATH` is set in the development
shell) and a link of `lpw1` against it; the protocol library itself is
freestanding C11 and needs nothing but the C library.

The development shell exports `CC=arm-none-eabi-gcc` for the Pico SDK.  A host
build must not use that, so the CMake project drops a cross compiler from the
environment; an explicit `-DCMAKE_C_COMPILER=...` still wins.

## What is in here

| Path | What |
|---|---|
| `include/lpw1.h` | the protocol: framing, the frame types, the payload layouts, the streaming parser |
| `src/lpw1.c` | the same, in C |
| `src/main_host.c` | the host program: reads a vector, prints the frames |
| `tests/test_lpw1.c` | the unit tests |
| `tests/test_vectors.c` | the golden vectors and the frames that must be refused |
| `tests/crosscheck.py`, `tests/crosscheck_reader.c` | the cross-check against the reference codec |
| `tests/check_gen_vectors.py` | the check of the generator of the golden vectors |
| `tests/gen_vectors.py` | writes the golden vectors as C data |
| `tests/sha256.c` | SHA-256, for the tests only: the vectors describe a raster by its digest |

The library never allocates: every buffer belongs to the caller and every
decoded payload points into the buffer it was handed.

## The protocol in C

The reference codec is `protocol/lpw1.py`; every byte layout here comes from
it.  A frame is

```
+--------+--------+--------+---------+-------------+-----+----------+
| "LPW1" | ver=1  | type   | flags   | length      | ... | checksum |
| 4 bytes| 1 byte | 1 byte | 2 bytes | 4 bytes     |     | 4 bytes  |
+--------+--------+--------+---------+-------------+-----+----------+
```

The checksum is the CRC-32 of zlib, over the header *and* the payload.  The
payload may be at most `LP_MAX_PAYLOAD` (1 << 24, that is 16 MiB) bytes long.

The API in short:

```c
/* one frame */
lp_status_t lp_frame_encode(uint8_t type, uint16_t flags,
                             const uint8_t *payload, uint32_t payload_len,
                             uint8_t *out, size_t cap, size_t *out_len);
lp_status_t lp_frame_decode(const uint8_t *buf, size_t len, lp_direction_t dir,
                             lp_frame_t *out, size_t *consumed);

/* one payload, per frame type */
lp_status_t lp_page_decode(const uint8_t *payload, size_t len, lp_page_t *out);
lp_status_t lp_swath_decode(const uint8_t *payload, size_t len, lp_swath_t *out);
...

/* a byte stream, frame by frame */
void lp_stream_init(lp_stream_t *stream, uint8_t *buf, size_t cap, lp_direction_t dir);
lp_status_t lp_stream_feed(lp_stream_t *stream, const uint8_t *data, size_t len, size_t *consumed);
```

`lp_frame_decode` reports `LP_ERR_TRUNCATED` when the buffer holds only part
of a frame: wait for more bytes and try again.  The streaming parser does
that for you; it hands every complete frame to a callback, reports the damage
it skips and resynchronises on the next `LPW1`, so a transport glitch never
wedges the reader.

## The buffer of the streaming parser

The parser reads into a buffer the caller owns, and the buffer must be able
to hold the largest frame the peer may send, header and checksum included.
That is the whole contract:

* A feed is never refused and never loses bytes.  `lp_stream_feed()` copies
  as many of the bytes as fit, says how many it took through `consumed` and
  reads what it holds.  What does not fit stays with the caller, who feeds
  it again later, so the stream is never short of a byte.
* A frame that will never fit in the buffer — the length field announces
  more than the buffer can hold — is refused with `LP_ERR_BUFFER` and
  skipped, and the parser looks for the next magic.
* The places the parser reports are the places in the stream, counted from
  the first byte, whatever the sizes of the feeds: the offset of a frame and
  the offset of a piece of damage are both absolute.
* The parser reports the version of a frame before it looks at its
  checksum: it refuses a frame of another version and skips it whole when
  the checksum is good, and drops one byte otherwise.  The frame decoder
  refuses another version before it looks at the length or the checksum, as
  `docs/PROTOCOL.md` says of the reference.

## The rules the C adds

The reference codec is permissive on purpose: it is the yardstick the host
software is measured against.  The firmware is not.  Every rule the C
follows that `docs/PROTOCOL.md` does not state is here, with the place of
the code and what the document says:

| Rule | Where | What the document says |
|---|---|---|
| an unknown frame type is refused (`LP_ERR_TYPE`) | `src/lpw1.c:319-320`, `src/lpw1.c:939-942` | `:424-428`: "nothing in lpw1.py refuses an unknown type at all"; open question 15 (`:1112`) |
| a frame in the wrong direction is refused (`LP_ERR_DIRECTION`) | `src/lpw1.c:322-323`, `src/lpw1.c:944-947` | the direction sets are given (`:90-103`) but no rule; open question 3 (`:1088`) |
| the stream parser checks the version and drops the frame | `src/lpw1.c:902-917` | `:421`: "The stream decoder does not check the version"; open question 16 (`:1114`) |
| the frame decoder applies MAX_PAYLOAD | `src/lpw1.c:308-310` | `:54`: "`decode` does not apply the limit"; open question 18 (`:1118`) |
| the stream parser refuses a frame that can never fit in its buffer | `src/lpw1.c:924-929` | the document has no buffer at all: `:453`, the reference grows without limit |
| the stream parser keeps the flags of a frame | `src/lpw1.c:953` | `:463`: "every frame comes back with flags 0"; open question 17 (`:1116`) |
| the error callback gets the place of the damage in the stream | `include/lpw1.h:322-325` | `:1130`: the offsets of the reference are relative to the buffer of the call, "a caller that feeds the stream in pieces cannot locate the damage from these numbers" |
| the error code of a refusal: `LP_ERR_TYPE` is E_UNSUPPORTED and `LP_ERR_OVERSIZE` is E_OVERFLOW | `src/lpw1.c:165-173` | `:458`: the reference reports an oversize frame in a stream as E_PROTOCOL |
| the buffer of the parser is fixed, and a feed that does not fit is taken in part | `include/lpw1.h:339-362`, `src/lpw1.c:964-1000` | `:453`: "It never raises ProtocolError"; `:461`: "everything is kept until more bytes arrive" |

The refusals are the printer's: it refuses what it does not implement.  The
cross-check says where they make the two readers differ: the C refused 8
frames of another version, 72 that do not fit, 8 of an unknown type and 4 of
the wrong direction in the run of the commit that added it, and nowhere else.

Two rules of the reference the C follows to the letter, and that the
document does not state as rules either, are worth naming here: the
checksum of a frame covers the header *and* the payload (`:49`), and a
`row_bytes` of 0 that the caller passes is a `row_bytes` of 0 on the wire
(`:263`).

## Known limits

* The streaming parser holds a whole frame in the caller's buffer, so the
  buffer has to be as large as the largest frame the peer may send.  A swath
  of 50 rows of four planes is 124 kB, more than a Pico has; the parser will
  need a version that hands the payload out in pieces when the printer side
  is written.
* The capabilities document of a `HELLO` frame is handled as the bytes it
  is: the library checks its length and hands it over, but it does not parse
  the JSON.  The printer needs a JSON reader of its own for that.
* `validate_capabilities()`, `validate_page()` and `validate_swath()` of the
  reference have no C counterpart yet: they need the capabilities document
  and belong with the printer side.
