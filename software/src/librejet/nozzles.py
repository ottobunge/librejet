"""The HP45 nozzle map: the nozzle that fires for every row of a swath.

`heads/hp45/nozzles.json` is the vendor's data (Ytec3D, CC BY-SA 4.0) as
corrected by `tools/gen_hp45_data.py`.  The head has 300 nozzles in two rows
that alternate; every nozzle fires one row of the head's swath, so a swath of
the head is exactly as tall as its nozzle array.

The map is what the swath layout needs: the height of a swath in raster rows,
the nozzle behind every row of it, and where that nozzle sits on the head.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


class NozzleMapError(ValueError):
    """Head data that cannot be read."""


@dataclass(frozen=True)
class Nozzle:
    """One nozzle of the head."""

    nozzle: int  # the vendor's numbering, 1..300
    address: int  # 1..22: the column the nozzle is fired in
    primitive: int  # 1..14: the group the nozzle is fired in
    row: str  # "x_pos" or "x_neg": the row of the head the nozzle sits in
    x_um: float  # across the head, in micrometres
    y_um: float  # along the head, in micrometres
    raster_row: int  # the row of the swath the nozzle fires


@dataclass(frozen=True)
class NozzleMap:
    """The nozzles of a head, in the order of the raster rows they fire."""

    path: Path
    nozzles: tuple[Nozzle, ...]
    addresses: int
    primitives: int

    @property
    def count(self) -> int:
        """The number of nozzles on the head."""
        return len(self.nozzles)

    @property
    def raster_rows(self) -> int:
        """The number of raster rows one pass of the head covers."""
        return len(self.nozzles)

    @property
    def swath_rows(self) -> int:
        """The height of a swath in raster rows: one pass of the head."""
        return len(self.nozzles)

    def nozzle_at(self, raster_row: int) -> Nozzle:
        """The nozzle that fires for a row of a swath."""
        if not 0 <= raster_row < len(self.nozzles):
            raise IndexError(f"row {raster_row} is outside the {len(self.nozzles)} rows of the head")
        return self.nozzles[raster_row]

    def x_offset_um(self, raster_row: int) -> float:
        """Where the nozzle of a row sits across the head, in micrometres."""
        return self.nozzle_at(raster_row).x_um

    def row_offset_um(self, raster_row: int) -> float:
        """Where the nozzle of a row sits along the head, in micrometres."""
        return self.nozzle_at(raster_row).y_um


def load_nozzle_map(path: str | Path) -> NozzleMap:
    """Read the nozzle map of a head from its JSON file."""
    path = Path(path)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise NozzleMapError(f"{path}: {error}") from error
    except json.JSONDecodeError as error:
        raise NozzleMapError(f"{path}: {error}") from error
    if not isinstance(doc, dict):
        raise NozzleMapError(f"{path}: the file is not a nozzle map")
    entries = doc.get("nozzles")
    if not isinstance(entries, list) or not entries:
        raise NozzleMapError(f"{path}: the file holds no nozzles")
    summary = doc.get("summary") or {}
    count = int(summary.get("count", len(entries)))
    if count != len(entries):
        raise NozzleMapError(f"{path}: the summary says {count} nozzles, the file holds {len(entries)}")
    nozzles: list[Nozzle] = []
    for entry in entries:
        try:
            nozzles.append(
                Nozzle(
                    nozzle=int(entry["nozzle"]),
                    address=int(entry["address"]),
                    primitive=int(entry["primitive"]),
                    row=str(entry["row"]),
                    x_um=float(entry["x_um"]),
                    y_um=float(entry["y_um"]),
                    raster_row=int(entry["raster_row"]),
                )
            )
        except (KeyError, TypeError, ValueError) as error:
            raise NozzleMapError(f"{path}: a nozzle is not described: {error}") from error
    nozzles.sort(key=lambda nozzle: nozzle.raster_row)
    if [nozzle.raster_row for nozzle in nozzles] != list(range(len(nozzles))):
        raise NozzleMapError(f"{path}: the raster rows are not 0..{len(nozzles) - 1}")
    addresses = int(summary.get("addresses", max(nozzle.address for nozzle in nozzles)))
    primitives = int(summary.get("primitives", max(nozzle.primitive for nozzle in nozzles)))
    for nozzle in nozzles:
        if not 1 <= nozzle.address <= addresses:
            raise NozzleMapError(f"{path}: nozzle {nozzle.nozzle} has the address {nozzle.address}")
        if not 1 <= nozzle.primitive <= primitives:
            raise NozzleMapError(f"{path}: nozzle {nozzle.nozzle} has the primitive {nozzle.primitive}")
    return NozzleMap(path=path, nozzles=tuple(nozzles), addresses=addresses, primitives=primitives)
