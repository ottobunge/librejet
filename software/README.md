# The host software

The host side of LibreJet: it turns a page raster into the framed LPW-1 stream
a printer takes.  It writes no USB traffic and no PDF; it stops at the bytes on
the wire.

```sh
export PYTHONPATH="$PWD/software/src"
python3 -m librejet print PAGE.pbm --profile librejet-a4-mono --out job.lpw
python3 -m librejet print --cmyk C.pbm M.pbm Y.pbm K.pbm --profile librejet-a4-cmyk --out job.lpw
python3 -m librejet print PAGE.pbm --profile librejet-a4-mono --dry-run
```

The page is a binary PBM (P4) or a binary PGM (P5, thresholded) of the size the
machine prints: 4961 by 7016 pixels for A4 at 600 dpi.  The size comes from the
machine profile, never from the file, and a file of another size is refused
rather than scaled or padded.

What a job carries is checked against the machine before anything is framed.
`--tray` must be 0, which leaves the choice to the printer, or a tray of the
profile.  `--job-id` must fit the protocol's 32 bits.  `--swath-rows` cannot
exceed the rows the head fires in one pass; the default is the head's own.

| Module | What it does |
|---|---|
| `librejet.raster` | reads PBM and PGM into rows of packed bits, one bit per pixel |
| `librejet.nozzles` | the nozzle map of the HP45 head: the nozzle behind every row of a swath |
| `librejet.swath` | cuts a page into swaths and packs the planes of a band |
| `librejet.machine` | the machine profile: page size, heads, plane sets, swath height |
| `librejet.job` | the frames of a job: `JOB_START`, `PAGE`, `SWATH`..., `JOB_END`, `COMMIT` |
| `librejet.cli` | the command line |

The payloads are built by the reference codec in `protocol/lpw1.py`, which is
loaded from the checkout, so the host and the printer cannot drift apart.

Run the tests with `tools/check.sh fast`, or on their own:

```sh
PYTHONPATH="$PWD/software/src" python3 -m pytest software/tests -q
```

Free and open source, GPL-3.0-or-later; see the LICENSE file of the project.

## Sending a job: the transport, the session and the queue

The `print` command above writes the job to a file.  Three more commands put
it on a printer:

```sh
python3 -m librejet send job.lpw --profile librejet-a4-mono --port /dev/ttyACM0
python3 -m librejet status --port /dev/ttyACM0
python3 -m librejet queue --dir ~/.local/state/librejet/queue add job.lpw --profile librejet-a4-mono
python3 -m librejet queue --dir ~/.local/state/librejet/queue list
python3 -m librejet queue --dir ~/.local/state/librejet/queue run --port /dev/ttyACM0
python3 -m librejet queue --dir ~/.local/state/librejet/queue cancel 3
```

`--port` names a serial device.  `--program` names a program that speaks the
protocol, which is how the firmware simulator is driven:
`--program "python3 simulator.py"`.  `queue run` serves the waiting jobs one
after the other until the queue is empty, or keeps serving when `--forever`
is given.

### The modules

| Module | What it does |
|---|---|
| `librejet.transport` | the links: a serial device, a program, two memory buffers |
| `librejet.session` | the host side of one job, from the probe to the idle printer |
| `librejet.queue` | a directory of waiting jobs, first in first out |

### The links

A link is an object with `send(data)` and `recv(timeout)`, and `recv` returns
empty bytes when the timeout passes without a byte arriving.

`SerialLink` opens the device raw and **sets no baud rate**: the firmware
runs on a Raspberry Pi Pico over USB CDC, which has no baud rate, so the
speed the driver chooses is the one that is used.  The raw mode clears the
line discipline and leaves the speed alone.

`ProcessLink` runs a program and speaks to it over its standard input and
standard output.  `MemoryLink` is two in-memory byte buffers, for the tests.

### The session

One session drives one job over one link:

1. it probes the printer with an empty `HELLO` frame and reads the
   capabilities the printer answers with;
2. it checks the job against those capabilities -- the page size, the plane
   set and the height of a swath -- and refuses the job **before** anything
   of it is sent;
3. it sends the frames of the job in the order the job holds them, and never
   has more than `WINDOW_SWATHS` swaths outstanding;
4. it follows the `PROGRESS` and `STATE` frames the printer sends, stops on
   an error that aborts the job, and stops when it is asked to cancel;
5. it closes the job with `JOB_END` and `COMMIT` and waits for the printer
   to say that it is idle again.

Every timeout, every damaged frame and every error of the printer becomes
one exception, `librejet.session.SessionError`, and its message names the
frame or the condition that caused it.

When the host gives up on a job that is still open -- a timeout, a checksum
that does not match, a link that fails -- it tells the printer to stop with
a `CANCEL` before it raises, once, best effort.  When the `CANCEL` cannot go
out either, the message says both.

### The queue

The queue is a directory.  Every job in it has a record `<id>.json` -- the
version of the record, the id, the profile, the file it came from, the time
and the state -- and its framed stream `<id>.lpw`.  The jobs are served first
in first out, one printer at a time, and the states are `waiting`, `sending`,
`done`, `failed` and `cancelled`.  The ids are never repeated: the last id
that was handed out is kept in `last-id` in the queue's directory, and the
next id is one more than the highest id in use, so a queue that is opened
again does not give a job an id that was used before.  A `last-id` that
exists and cannot be read is an error, not a reason to start again at one.
A record of another version, or with a state this software does not know, is
refused.  A record is written in one step, so that a reader never sees half
of it.  The copy of the job in the queue carries the id the queue gave it,
so the id on the wire and the id of the record are the same.

`queue run` opens the link for every job, so a printer that was unplugged
while the queue was running is found again when the next job starts.

A job that was left in `sending` -- the queue was killed, or the machine
lost its power while the job was on its way -- is **not** printed again:
`queue run` only serves the jobs that wait.  The operator looks at
`queue list`, and either waits for the printer to be free and puts the job
back with `queue add`, or cancels it with `queue cancel ID`.

### What this host reads where the protocol leaves a rule open

`docs/PROTOCOL.md` lists what LPW-1 does not settle.  Where a rule was
needed, this host took the reading that sends less:

- **Flow control.**  A `DATA_ACK` carries a job id and nothing else, so it
  says neither which swaths nor how many it acknowledges.  The host reads
  it as freeing every swath that went out since the last `DATA_ACK`, and it
  waits for a `DATA_ACK` when the window is full.  The window counts the
  swaths of the whole job, not of a page.  The wait has a deadline of its
  own: frames that arrive while the host waits do not make it wait longer.
- **The swath height.**  The document does not say that the host has to cut
  the page into the swaths the printer announces.  The host refuses a job
  whose swath is taller than the swath the printer announces, and accepts a
  smaller one.
- **The end of a job.**  The vectors show `JOB_END` before `COMMIT` and a
  `STATE` that says the printer is idle after the `COMMIT`; the host sends
  them in that order and waits for that `STATE`.  A `PROGRESS` frame may
  come before or after the `JOB_END`, the vectors differ, so the host takes
  it wherever it comes.
- **An error that aborts the job.**  The host stops the session, tells the
  printer to stop with a `CANCEL` for that job, and reports the code and the
  message.  The golden vector `errors.hex` shows the host cancelling after
  an error that aborts a job.
- **The states.**  The host waits for the state `idle`.  A state `error` or
  `offline` stops the session.
- **Unknown frames.**  A frame of a type the host does not know, and a
  `DEBUG` frame, are left alone.  Bytes that were skipped before the next
  magic are a warning: the stream is still readable and the job goes on.  A
  frame with a wrong checksum stops the session: the stream cannot be
  trusted after that.
- **The capabilities document.**  The host runs `validate_capabilities` on
  the answer of the printer, and `validate_page` and `validate_swath` on the
  job, before it sends anything of the job.

