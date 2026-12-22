# The host software

The host side of LibreJet: it turns a page raster, or the pages of a PDF or a
PostScript file, into the framed LPW-1 stream a printer takes.  It writes no USB
traffic; it stops at the bytes on the wire.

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
| `librejet.render` | renders the pages of a PDF or a PostScript file with Ghostscript, run as a separate program, and separates the colours into one page per ink |
| `librejet.render_cli` | the `render` and `render-print` commands |
| `librejet.cli` | the command line |

The payloads are built by the reference codec in `protocol/lpw1.py`, which is
loaded from the checkout, so the host and the printer cannot drift apart.

Run the tests with `tools/check.sh fast`, or on their own:

```sh
PYTHONPATH="$PWD/software/src" python3 -m pytest software/tests -q
```

Free and open source, GPL-3.0-or-later; see the LICENSE file of the project.

## Pages from PDF and PostScript

A page can also come from a PDF or a PostScript file.  The pages are
rasterised by **Ghostscript**, which is run as a program and never linked or
bundled: the licence of the package in the Nix shell (`nixpkgs.ghostscript`,
10.08.0) is the **GNU Affero General Public License, version 3 or later
(AGPL-3.0-or-later)**, and its home page is <https://www.ghostscript.com/>.
Nothing of it is copied into this project; it is called with a list of
arguments, so no shell is involved.

```sh
export PYTHONPATH="$PWD/software/src"
python3 -m librejet render PAGE.pdf --out-dir pages/
python3 -m librejet render PAGE.pdf --out-dir pages/ --cmyk
python3 -m librejet render-print PAGE.pdf --profile librejet-a4-mono --out job.lpw
python3 -m librejet render-print PAGE.pdf --profile librejet-a4-cmyk --out job.lpw \
    --registration C=+2,M=-1
```

The two commands are on the command line of `librejet`, next to `print`:
`librejet/cli.py` adds them to its parser with `add_command` and hands their
arguments to `render_cli.main`, which parses and runs them. They also run on
their own, through `python3 -m librejet.render_cli`.

| Module | What it does |
|---|---|
| `librejet.render` | renders the pages with Ghostscript, reads its separations, shifts a plane |
| `librejet.render_cli` | the `render` and `render-print` commands |

### What Ghostscript is asked for

The mono page is written by the `pbmraw` device and read back as a binary
PBM, the same file the `print` command takes:

```sh
gs -q -dNOPAUSE -dBATCH -sDEVICE=pbmraw -r600 -sOutputFile=DIR/page-%03d.pbm FILE
```

The colour planes are written by the `tiffsep1` device, one file per ink:
`base-1(Cyan).tif`, `base-1(Magenta).tif`, `base-1(Yellow).tif` and
`base-1(Black).tif`.  The `1` is what matters: it writes one bit per
sample, where `tiffsep` without it writes eight.

```sh
gs -q -dNOPAUSE -dBATCH -sDEVICE=tiffsep1 -r600 -sCompression=none \
    -sOutputFile=DIR/base-%d.tif FILE
```

Ghostscript is given a time out, its error output is kept in the error the
host reports, and the directory it works in is removed afterwards.  A file
it cannot read is an error: a broken file makes it fail, and an encrypted
one makes it say that it needs a password and write no page at all.

### What was measured

The measurements below are of Ghostscript 10.08.0, the version in the Nix
shell, on an A4 page at 600 dpi, over the 834 by 833 pixels of a rectangle
of 100 by 100 points at 72, 72.

| | |
|---|---|
| the size of an A4 page at 600 dpi | 4961 by 7016 pixels |
| the TIFF of a separation | 1 bit per sample, 1 sample, uncompressed, 13 rows per strip, 540 strips |
| the bytes of that TIFF | little endian (`II`), and the reader takes either order |
| the ink of a separation | a 0 bit, because the file is black-is-zero (tag 262 is 1) |

The colour separation is the one Ghostscript makes.  It converts the colours
of the page into its own CMYK before it screens them, and that conversion is
made for offset printing, where a black is a mixture of the four inks.  This
is what it makes of the pure inks of a page:

| the rectangle | C | M | Y | K |
|---|---|---|---|---|
| cyan | 0.432 | 0.000 | 0.083 | 0.000 |
| magenta | 0.216 | 0.757 | 0.000 | 0.000 |
| yellow | 0.027 | 0.000 | 0.945 | 0.000 |
| black | 0.649 | 0.595 | 0.584 | 0.844 |
| a grey of 50% | 0.432 | 0.351 | 0.362 | 0.062 |

The host does not change what Ghostscript decides about the colours: these
are the numbers the tests hold, with bands that are wide because they are
Ghostscript's colour management and not the host's.  A page that is already
in CMYK is separated exactly: a page that is set with `0 0 0 0.5 setcmykcolor`
gives 0.438 in the black plane and nothing in the other three.

The bands are wide enough for two versions: the continuous integration runs
Ubuntu's Ghostscript 10.06.0, and the tests hold there as well.

The separation stays Ghostscript's, and that has a consequence: the black of
an RGB page is a rich black, so the black text of such a page is separated
into all four inks and not into the black one alone (measured on 10.08.0 at
150 dpi: one line of Helvetica 36 gives 1926 cyan, 1754 magenta, 1763 yellow
and 2490 black ink pixels).  Text in the default grey of a PDF stays in the
black plane.  `-dBlackText=true` is no way out of it: it turns a 50% or a 25%
grey text into solid black (measured: 1318 black ink pixels become 2982).
The host gives the neutral colours of the page to the black ink alone; see
"The black generation" below.

### The page size

A page is printed at its own size.  It is neither scaled nor placed on
another one, so a Letter file for an A4 machine is refused, and the error
names both sizes:

```
librejet: the page is 215.9 x 279.4 mm (5100x6600 pixels at 600 dpi),
librejet-a4-mono prints 210.0 x 297.0 mm (4961x7016 pixels)
```

A file with several pages gives one job per page, each with its own
`JOB_START` and `COMMIT` and its own page number, and they are written in
order into the same file.  A job that holds several pages would need a
change in `librejet/job.py`, which builds one page into one job.

### The registration

The heads of the CMYK carriage do not print in one column, so every plane
may need a shift of whole pixels before the job is built.  The shift is
given in pixels at the print resolution, and the job is built from the planes
that were shifted:

```sh
python3 -m librejet render-print PAGE.pdf --profile librejet-a4-cmyk \
    --out job.lpw --registration C=+2,M=-1,Y=0,K=0
```

An ink may also be given a shift down as well as to the right, as
`C=+2 -1`.  The ink that falls off the page is lost: a plane is shifted, it
is never made larger.  Without the option no plane is shifted, and the
command says so:

```
registration: C=0,0 M=0,0 Y=0,0 K=0,0 (no --registration given, so no plane
is shifted; the head spacing in profiles/ is an assumption)
```

The head spacing of the CMYK profile is an assumption today: the `spacing_mm`
entry of `profiles/librejet-a4-cmyk.yaml` is 0 and says so.  Until the CAD
build has fixed the real pitch and the firmware has set the offset, the
registration is what the operator measures and tells the host.

### The black generation

Ghostscript builds the black and the greys of a page from all four inks: the
black of an RGB page comes out as a rich black, a mixture of cyan, magenta,
yellow and black.  On an inkjet printer that is a defect, because the black
ink and the colour inks are different heads and a black made of four inks is
not the black the black head prints.  The host gives the neutral colours of
the page to the black ink alone:

- a pixel is **neutral** when its largest and its smallest RGB sample differ
  by at most 2 of 255;
- a neutral pixel that **carries colour ink** (any of its C, M, Y is not zero)
  is given to the black ink alone: C = M = Y = 0 and

  ```
  K = the larger of its K and round(255 * (1 - lin(V)) / (1 - BLACK_REFLECTANCE))
  ```

  where V is its lightest RGB sample over 255 and `lin` is the sRGB transfer
  function of IEC 61966-2-1 (printed as `lin_sRGB` in the W3C "CSS Color
  Module Level 4", section 19 "Sample code for Color Conversions");
- every other pixel is left exactly as it was, so a grey the page authored in
  CMYK keeps the coverage its author asked for.

The neutrality is tested in RGB and not in CMYK, because in CMYK the two
overlap and cannot be told apart: Ghostscript gives a neutral pixel a CMYK
whose inks differ by 13 to 19 (a black comes out as C 184, M 173, Y 171,
K 226), while a real slight tint (5% magenta and yellow) differs by 7.

The option is **on by default**.  It is turned off with
`--no-black-generation`, on both commands:

```sh
python3 -m librejet render PAGE.pdf --out-dir pages/ --cmyk --no-black-generation
python3 -m librejet render-print PAGE.pdf --profile librejet-a4-cmyk --out job.lpw \
    --no-black-generation
```

The command says which way the page was separated:

```
black generation: on (the neutral colours of the page are given to the black ink alone)
```

#### What the rule does not do

- **The black of a grey is not calibrated.**  `BLACK_REFLECTANCE`, the light a
  solid black returns next to the paper, is 0.0 and is an **assumption**: no
  part has been printed, so it has not been measured.  The rule prints the
  lightness of a grey, not a measured density.
- **A grey authored in CMYK with a little colour ink** is printed by the
  lightness of its grey and not by the coverage its author gave it: a grey
  whose RGB is within the tolerance of neutral cannot be told from a neutral
  one.  A grey with no colour ink at all keeps the coverage its author asked
  for.
- **The screen of Ghostscript is not corrected.**  The default screen prints
  a continuous-tone value v as about 0.94 * v - 0.03 of coverage (measured
  at 150 and 600 dpi: a black of 200 of 255 is printed as 72% of coverage,
  and a black of 128 of 255 as 44%), and the host does not correct that.
- **The cost.**  The page is rasterised twice more, in RGB and in CMYK, the
  neutral pixels are changed, and the changed raster is separated again.  An
  A4 page at 600 dpi takes about 20 seconds against 0.2 seconds: the two
  continuous-tone passes 0.4 s, reading both rasters 0.8 s, the change 5.0 s
  and the separation of the changed raster 16 s.  The host needs about
  0.6 GB of memory for it.  At 150 dpi the same page takes about 1.6
  seconds against 0.1 seconds.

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

No link waits for ever.  A device or a program that does not take the bytes
within `--timeout` gives up with an error, so a printer that stops reading
cannot hold the host for ever.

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

