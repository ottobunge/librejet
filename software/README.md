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
python3 -m librejet.render_cli render PAGE.pdf --out-dir pages/
python3 -m librejet.render_cli render PAGE.pdf --out-dir pages/ --cmyk
python3 -m librejet.render_cli render-print PAGE.pdf --profile librejet-a4-mono --out job.lpw
python3 -m librejet.render_cli render-print PAGE.pdf --profile librejet-a4-cmyk --out job.lpw \
    --registration C=+2,M=-1
```

The two commands are added to the command line of `librejet` by one line in
`librejet/cli.py`, next to the `print` command:

```python
from .render_cli import add_command as add_render_command
...
add_render_command(commands)
```

That line adds the two commands to the parser, but it does not run them:
`cli.main()` hands every parsed argument to the `print` command, so the two
new commands have to be sent to `render_cli.main` as well.  Until that is
done they are run through their own module, as the examples above show.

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
Moving the separation into the host software is later work; until then this is
what the printer gets.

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
python3 -m librejet.render_cli render-print PAGE.pdf --profile librejet-a4-cmyk \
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

