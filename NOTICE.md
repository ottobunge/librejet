# Notice

Material in this repository that comes from other authors, and what it is used for.

## Ytec3D: HP45 information pack

Files, kept verbatim:

- `heads/hp45/upstream/Ytec3D/HP45.STEP`: a simplified model of the HP45 cartridge.
- `heads/hp45/upstream/Ytec3D/HP45 nozzle information.xlsx`: the workbook with the
  contact list, the nozzle address grid and the nozzle locations.

Author: Ytec3D.  Licence: Creative Commons Attribution-ShareAlike 4.0 International
(CC BY-SA 4.0, `LICENSES/CC-BY-SA-4.0.txt`).

Published with the page <https://ytec3d.com/hp45-inkjet-printhead/>, downloaded from
<https://ytec3d.com/wp-content/uploads/2021/05/HP45-information-20210523.zip>.

Derived from them, and so under the same licence:

- `heads/hp45/geometry.json`, written by `tools/gen_hp45_geometry.py` from the model.
- `heads/hp45/contacts.json` and `heads/hp45/nozzles.json`, written by
  `tools/gen_hp45_data.py` from the workbook.  The workbook's two nozzle sheets
  disagree; where the location sheet is in error the tool substitutes a value and
  lists every substitution under `corrections` in `nozzles.json`.

These files have not been checked against a physical cartridge yet.

## Molex 52180-H01 pad positions

`heads/hp45/connector.json` holds the pad positions of the Molex 52180-H01 connector
that mates with the HP45 contacts.  They were transcribed from a footprint that Ytec3D
published for its HP45 Controller V4 (<https://ytec3d.com/wp-content/uploads/2018/10/HP45-connector-20180926.zip>).
The licence of that download is not established, so the footprint file itself is not
redistributed here; only the positions it records for the connector are, as numbers.
They still have to be checked against the Molex drawing before a PCB is made.

## Ghostscript

The host software renders PDF and PostScript pages with Ghostscript
(<https://www.ghostscript.com/>, GNU Affero General Public License, version 3 or
later).  It is not redistributed here and nothing of it is copied into this
repository: `software/src/librejet/render.py` runs the program installed on the
machine as a separate process, with a list of arguments.  `flake.nix` names the
package of Nixpkgs for the development environment.

## Solidcraft

The CAD is modelled with Solidcraft CLI (<https://github.com/tangency-labs/solidcraft>,
Apache-2.0).  It is not redistributed here: `nix/solidcraft-cli.nix` fetches a
release binary when the development environment is built.

## Nixpkgs

The development environment (`flake.nix`) builds on Nixpkgs (MIT).

## Ytec3D HP45 Controller V4 (GPL-3.0)

`<https://github.com/yvodehaas/HP45-standalone-controller-V4.02>` is a reference for
how the HP45 is driven.  No file from it is included in this repository.
