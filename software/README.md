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
