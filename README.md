# librejet

An inkjet printer that is free and open source from the frame to the wire
protocol.  The mechanics are modelled in
[Solidcraft](https://github.com/tangency-labs/solidcraft) from YAML machine
profiles, the firmware and the host software speak one documented protocol
(LPW-1), and everything checked in is rebuilt from source by one command.

**This is a design in progress.  Nothing has been printed or built yet.**  What
is here today is the toolchain, two machine profiles, the head end of the
machine (carriage, connector board, head data) and the protocol reference.
[The roadmap](docs/ROADMAP.md) lists what is still missing.

## The machines

| | `librejet-a4-mono` | `librejet-a4-cmyk` |
|---|---|---|
| Heads | 1 x HP45 | 4 x HP45 |
| Inks | black | cyan, magenta, yellow, black |
| Resolution | 600 x 600 dpi | 600 x 600 dpi |
| Sheet | A4, rear tray and manual slot | same |
| Paper path | flat and horizontal under the heads | same |
| Duplex | the sheet turns over in a C-guide at the front | same |
| Controller | 1 x Raspberry Pi Pico, USB to the host | same |

The HP45 is a fluid-filled cartridge and prints with its nozzles facing down, so
the sheet lies flat under the carriage instead of wrapping around a vertical
platen.  The first side prints as the sheet feeds forward; the sheet then turns
over in a C-shaped guide at the front and the second side prints on the way
back.

Every figure in a profile carries a `confidence`: `measured`, `datasheet`,
`vendor model`, `estimate` or `assumption`.  A figure that is not an assumption
must name its `source`.  The head and its holder rest on the vendor's model;
the frame, the paper path and the electronics are still assumptions, and the
profiles are corrected as each assembly is modelled.

## The printed carriage

| One head | Four heads |
|---|---|
| ![Mono carriage](docs/renders/librejet-a4-mono/carriage/iso.png) | ![CMYK carriage](docs/renders/librejet-a4-cmyk/carriage/iso.png) |

One script, `cad/parts/motion/carriage.json`, builds both.  Each cartridge drops
into an open slot, contact end first; its underside rests on a shelf, its contact
end stops just short of the bulkhead, and a screw through the tower behind the
slot presses on the cartridge's back-top slope, which drives it forward against
the contacts and down onto the shelf at once.  Neighbouring slots share a wall,
so the head pitch follows from the cartridge width and nothing else.  The
assembly script inserts the cartridges and the connector board and fails when
two bodies share volume.

## How a design is built

```
profiles/<machine>.yaml  +  profiles/includes/*.yaml  +  profiles/standards/*/*.yaml
        |  merged by tools/profile.py
        v
cad/{vendor,parts,assemblies}/**/*.json   Solidcraft command scripts that read "${dotted.key}" tokens
        |  tools/cad_build.py
        v
build/designs/..., build/step/..., build/stl/..., build/cad-report.json
        |  tools/render_check.py
        v
docs/renders/...
```

A script takes every dimension from the machine profile.  A token the profile
does not define stops the build: a missing number never builds a guess.  A
script that reads the profile is built once per machine, into
`build/designs/<machine>/`, so the mono and the CMYK carriage cannot drift
apart unnoticed.  `build/` is ignored by git; the review pictures in
`docs/renders/` are committed.

## Try it

Inside [a Nix installation with flakes enabled](https://nixos.org/download.html):

```sh
nix develop                     # the pinned Solidcraft CLI and the toolchains
task test                       # unit tests
task test:all                   # + every CAD script, both machines, + review renders
task cad                        # build the CAD and write build/cad-report.json
task render                     # re-render the review pictures
python3 tools/profile.py show librejet-a4-cmyk
```

`tools/check.sh fast` is the same gate without Solidcraft, so it runs anywhere
with Python 3, `pytest` and `PyYAML`; the Solidcraft tests are skipped when the
CLI is not found.

## Layout

| Path | What |
|---|---|
| `profiles/` | The machines and the standards they are built from |
| `cad/` | Solidcraft command scripts: `vendor/` envelopes of bought parts, `parts/` printed parts, `assemblies/` |
| `heads/hp45/` | Head data: geometry, contacts, nozzles, connector; `upstream/` the vendor files it is derived from |
| `protocol/` | LPW-1 reference encoder and decoder, golden vectors, tests |
| `tools/` | Profile loader, CAD build, render and check tools, and their tests |
| `docs/` | The protocol document, the decisions the host and the firmware share, the roadmap and the review renders |
| `software/` | The host software: a page, a PDF or a PostScript file to an LPW-1 job ([software/README.md](software/README.md)) |
| `firmware/` | The firmware (written; in review, not on `main` yet) |

## Licence

Free and open source.  Hardware under CERN-OHL-S-2.0, software under
GPL-3.0-or-later, documentation under CC BY-SA 4.0; see [LICENSE](LICENSE).
Third-party material is listed in [NOTICE.md](NOTICE.md).
