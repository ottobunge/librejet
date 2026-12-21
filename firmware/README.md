# The librejet firmware

The firmware of a librejet printer, and the LPW-1 wire protocol in C.

This is the skeleton: the protocol library, its tests against the golden
vectors, and a small host program that reads a vector and prints the frames
it holds.  The printer itself — the motion, the head, the paper path — is
still to come; see the [roadmap](../docs/ROADMAP.md).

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

Two tests are registered with ctest:

| Test | What it checks |
|---|---|
| `lpw1_unit` | the framing, the payload layouts and the streaming parser |
| `lpw1_golden_vectors` | every vector of `protocol/golden/` against `protocol/golden/expected.json` |

The golden vectors are generated from the JSON at build time by
`firmware/tests/gen_vectors.py`, so the JSON stays the authority: the
generator refuses to write anything when the bytes and the JSON disagree.
Python 3 is needed for that, which the development shell has.

The host program reads a vector and prints what is in it:

```sh
build/fw-host/lpfw-host protocol/golden/job_k_simplex.hex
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
lp_status_t lp_stream_feed(lp_stream_t *stream, const uint8_t *data, size_t len);
```

`lp_frame_decode` reports `LP_ERR_TRUNCATED` when the buffer holds only part
of a frame: wait for more bytes and try again.  The streaming parser does
that for you; it hands every complete frame to a callback, reports the damage
it skips and resynchronises on the next `LPW1`, so a transport glitch never
wedges the reader.

## Where this is stricter than the reference

The reference codec is permissive on purpose: it is the yardstick the host
software is measured against.  The firmware is not:

| | `protocol/lpw1.py` | this library |
|---|---|---|
| an unknown frame type | handed out as it is | refused (`LP_ERR_TYPE`) |
| a frame in the wrong direction | not looked at | refused (`LP_ERR_DIRECTION`) |
| the flags of a frame read from a stream | dropped | kept |
| the protocol version | not looked at | refused (`LP_ERR_VERSION`) |
| an oversize frame in a stream | reported as `E_PROTOCOL` | reported as `LP_ERR_OVERSIZE`, which is `E_OVERFLOW` |

`lp_status_error_code()` maps a status to the error code the printer sends
in an `ERROR` frame.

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
