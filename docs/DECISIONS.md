# Decisions where the protocol states no rule

`docs/PROTOCOL.md` says what the reference codec (`protocol/lpw1.py`) does and, under Open questions, lists what it leaves open. It invents no rule. This file holds the rules that the host and the firmware must share, so that both are written to one reading and a test can hold each to it. An entry is in force when its status names both sides. Each entry names its evidence; a measurement names who made it and with what.

## D1. After an error that aborts a job, the host sends CANCEL

Status: decided 2026-12-22. Host: implemented in the transport, session and queue change (PR #6, merged). Firmware: the codec and the stream reader are merged (PR #2), with two places still open, noted under D4 and D5; the part of the firmware that holds a job is not written, and it must follow this entry when it is.

Evidence:

- `protocol/golden/errors.hex`: JOB_START, ERROR, CANCEL, ERROR, DEBUG, ERROR (`docs/PROTOCOL.md`, Flow control). The host cancels after the first error, and the printer sends two more ERROR frames for the same job id.
- `docs/PROTOCOL.md`, Flow control: "The host cancels after the first error".
- `docs/PROTOCOL.md`, Open questions 7: whether the host must send CANCEL after such an error is not defined.
- The ten codes that abort a job: `JOB_ABORTING_ERRORS` (`protocol/lpw1.py:95`).

Rule:

1. When an ERROR whose code is in `JOB_ABORTING_ERRORS` arrives, the host stops sending frames of that job and sends CANCEL for it.
2. When the host gives up on a job the printer still holds, for any other reason (a timeout, a checksum failure), and the link still works, it sends CANCEL once before it reports the failure. The send is a best attempt with a short timeout: when it fails too, the report names both failures.
3. The printer accepts CANCEL at any time while it holds that job, and after it does not report that job again. What it does with the sheet and the carriage is the firmware's to design.

Why: the vector is the only evidence, and it shows the cancel. Without it the printer may hold the job and the sheet, and answer the next job with E_BUSY.

## D2. Skipped bytes do not end a host session; a checksum failure does

Status: decided 2026-12-22. Host: PR #6, merged. Firmware: as D1.

Evidence:

- `docs/PROTOCOL.md`, Decoding: `StreamDecoder` never raises ProtocolError. Bytes before a magic are reported as `skipped N byte(s) before magic` and dropped; a frame with another checksum is reported as `crc mismatch at stream offset N` and skipped from one byte after.
- The same section: the reader takes frames out of a byte stream as it arrives, and passes each case of damage to a callback instead of stopping.
- `protocol/lpw1.py:229-231`: damaged input is reported through `on_error` and skipped, re-synchronising on the next magic, "so a transport glitch never wedges the reader".

Rule:

1. A report of skipped bytes is a warning. The host session records it and goes on with the job.
2. A report of a checksum failure ends the session: the host stops, sends CANCEL under D1, and reports the offset.

Why: one stray byte, a boot message or a debug line on the same port must not end a job; the document's reader was written to survive exactly that. A wrong checksum is not line noise on a USB link: it means a frame was built or read wrongly, and stopping is the safe reading.

## D3. The wait for an acknowledgement has one deadline

Status: decided 2026-12-22. Host: PR #6, merged. Firmware: no duty beyond sending DATA_ACK.

Evidence:

- `docs/PROTOCOL.md`, Flow control: `WINDOW_SWATHS` is the number of swaths the host may have outstanding before a DATA_ACK; what the host does on receiving one is not defined (Open questions 5).
- `protocol/golden/job_cmyk_duplex.hex`: a STATE frame and PROGRESS frames arrive between the SWATH frames of a job.
- Measured in the review of PR #6 (2026-12-22): with the deadline recomputed on every arriving frame, a printer that sent a STATE frame every 100 ms and no DATA_ACK kept the session running past 6 s with `--timeout 1.0`.

Rule: the host starts one clock when it first waits for a DATA_ACK. Other frames that arrive meanwhile are handled and do not restart the clock. When the clock runs out, the session fails with the timeout error and follows D1.

## D4. A feed never loses bytes, and an offset is a place in the stream

Status: decided 2026-12-22. Host: nothing to change; the host sends. Firmware: the stream reader follows it (PR #2, merged), but `lp_stream_feed` still accepts a NULL `consumed`, against rule 1: open, with the author.

Evidence:

- `docs/PROTOCOL.md:461`: "everything is kept until more bytes arrive".
- `docs/PROTOCOL.md`, Open questions 24: "A caller that feeds the stream in pieces cannot locate the damage from these numbers."
- Second review of PR #2, finding 2 (2026-12-22): at head `59ace29`, `lp_stream_feed` answered a feed longer than the free room with LP_ERR_BUFFER and copied nothing (`firmware/src/lpw1.c:949-950`), and reported offset 0 in that error whenever its buffer was empty.
- Third review of PR #2, finding 2 (2026-12-22): at head `ffc71ec`, `lp_stream_feed` accepts a NULL `consumed` (`firmware/include/lpw1.h:347`) and then tells nobody how many bytes it took (`firmware/src/lpw1.c:996`); a feed longer than the free room loses the part that did not fit.

Rule:

1. `lp_stream_feed` copies as many of the fed bytes as fit, tells the caller how many it took, processes what it holds and returns LP_OK. The caller feeds the rest later. A feed that is too long is not an error. `consumed` is never NULL: a call without a place for the count is refused with LP_ERR_RANGE and feeds nothing, because a caller that cannot learn how many bytes were taken cannot feed the rest.
2. LP_ERR_BUFFER is for a frame that can never fit the buffer.
3. Every offset given to the error callback is counted from the first byte the stream was fed, whatever the sizes of the feeds.

Why: a USB link hands the firmware bytes in pieces of a size the firmware does not choose. A feed that refuses bytes loses them, or leaves the caller to keep them without a way to ask how much room there is. An offset the host can compare with what it sent is the only one it can act on.

## D5. The firmware's stream reader refuses what it does not implement, and says so

Status: decided 2026-12-22. Host: nothing to change; the host sends frames of version 1 and of known types only. Firmware: the stream reader follows it (PR #2, merged).

Evidence:

- `docs/PROTOCOL.md:419`: `decode` refuses another version "before it looks at the length or the checksum".
- `docs/PROTOCOL.md:449`: "The checks run in the order of the table, so a frame with a wrong version and a bad checksum is reported as the version error."
- `docs/PROTOCOL.md:460`: "| no magic in the rest | none | the last three bytes are kept, since a magic may begin in them |".
- `docs/PROTOCOL.md`, Open questions 15: "Whether a printer skips a frame of an unknown type in silence or answers with E_UNSUPPORTED is not defined."
- Open questions 16: "nothing says whether a printer may keep reading after a frame of another version."
- Second review of PR #2, findings 3 and 11 (2026-12-22): the stream reader reported a checksum error before a version error (`firmware/src/lpw1.c:895-901` at head `59ace29`), and reported LP_ERR_MAGIC when it found no magic at all.
- `docs/PROTOCOL.md:458`: "| length above MAX_PAYLOAD | E_PROTOCOL, `oversized frame (N bytes) dropped` | the 12 header bytes are dropped and the next magic is searched from there |".
- Third review of PR #2, finding 3 (2026-12-22): at head `ffc71ec` the stream reader dropped the 12 header bytes of a frame above MAX_PAYLOAD (`firmware/src/lpw1.c:918-922`) and of one that can never fit its buffer (`firmware/src/lpw1.c:924-929`), where rule 3 said one byte.

Rule:

1. The stream reader refuses a frame of another version, of an unknown type, sent in the wrong direction, or announcing more bytes than the buffer can ever hold. Each refusal is one report through the error callback, and the frame is not delivered.
2. The version is checked before the checksum, as `decode` does.
3. A refused frame is skipped by its length when its checksum is good. Otherwise one byte is dropped and the next magic is searched from there. A frame that announces more bytes than the firmware will ever keep (above MAX_PAYLOAD, or more than its buffer can hold) is refused before its checksum is read: its 12 header bytes are dropped and the next magic is searched from there, as the protocol document says of the oversized frame.
4. Bytes with no magic in them are reported once, when a magic is found after them, and not at all when none is.

Why: the reference's stream reader passes on whatever it can read the shape of. A printer must not print from a frame it did not understand, and must not lose the link over one: it keeps reading, and damage of any kind is skipped.

## Changing an entry

Change it here first, with the new evidence, then both sides. A side that does not follow an entry in force is a defect, not a reading.
