# Decisions where the protocol states no rule

`docs/PROTOCOL.md` says what the reference codec (`protocol/lpw1.py`) does and, under Open questions, lists what it leaves open. It invents no rule. This file holds the rules that the host and the firmware must share, so that both are written to one reading and a test can hold each to it. An entry is in force when its status names both sides. Each entry names its evidence; a measurement names who made it and with what.

## D1. After an error that aborts a job, the host sends CANCEL

Status: decided 2026-12-22. Host: implemented in the transport, session and queue change (PR #6, in review). Firmware: the codec is in review (PR #2); the part of the firmware that holds a job is not written, and it must follow this entry when it is.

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

Status: decided 2026-12-22. Host: PR #6, in review. Firmware: as D1.

Evidence:

- `docs/PROTOCOL.md`, Decoding: `StreamDecoder` never raises ProtocolError. Bytes before a magic are reported as `skipped N byte(s) before magic` and dropped; a frame with another checksum is reported as `crc mismatch at stream offset N` and skipped from one byte after.
- The same section: the reader takes frames out of a byte stream as it arrives, and passes each case of damage to a callback instead of stopping.
- `protocol/lpw1.py:229-231`: damaged input is reported through `on_error` and skipped, re-synchronising on the next magic, "so a transport glitch never wedges the reader".

Rule:

1. A report of skipped bytes is a warning. The host session records it and goes on with the job.
2. A report of a checksum failure ends the session: the host stops, sends CANCEL under D1, and reports the offset.

Why: one stray byte, a boot message or a debug line on the same port must not end a job; the document's reader was written to survive exactly that. A wrong checksum is not line noise on a USB link: it means a frame was built or read wrongly, and stopping is the safe reading.

## D3. The wait for an acknowledgement has one deadline

Status: decided 2026-12-22. Host: PR #6, in review. Firmware: no duty beyond sending DATA_ACK.

Evidence:

- `docs/PROTOCOL.md`, Flow control: `WINDOW_SWATHS` is the number of swaths the host may have outstanding before a DATA_ACK; what the host does on receiving one is not defined (Open questions 5).
- `protocol/golden/job_cmyk_duplex.hex`: a STATE frame and PROGRESS frames arrive between the SWATH frames of a job.
- Measured in the review of PR #6 (2026-12-22): with the deadline recomputed on every arriving frame, a printer that sent a STATE frame every 100 ms and no DATA_ACK kept the session running past 6 s with `--timeout 1.0`.

Rule: the host starts one clock when it first waits for a DATA_ACK. Other frames that arrive meanwhile are handled and do not restart the clock. When the clock runs out, the session fails with the timeout error and follows D1.

## D4. How to change an entry

Change it here first, with the new evidence, then both sides. A side that does not follow an entry in force is a defect, not a reading.
