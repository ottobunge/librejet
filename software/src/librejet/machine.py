"""The machine profile: what the host has to know about the printer.

The profile is the machine's own description (`profiles/*.yaml`, merged by
`tools/profile.py`).  The page size, the heads, the plane sets and the height
of a swath all come from it, so the host never carries a number of its own.
"""
from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Iterable

from .lpw1 import lpw1
from .nozzles import NozzleMap, load_nozzle_map
from .repo import repo_root


class ProfileError(RuntimeError):
    """A machine profile that cannot be used."""


@dataclass(frozen=True)
class Head:
    """One head of the carriage."""

    index: int
    ink: str


@dataclass(frozen=True)
class Machine:
    """What the host needs to know about one machine."""

    name: str
    kind: str
    dpi: tuple[int, int]
    page_width_px: int
    page_height_px: int
    heads: tuple[Head, ...]
    colour_sets: tuple[tuple[str, ...], ...]
    swath_rows: int
    nozzles: NozzleMap
    trays: tuple[int, ...]

    @property
    def inks(self) -> tuple[str, ...]:
        """The inks of the machine, in the order of the heads."""
        return tuple(head.ink for head in self.heads)

    def plane_set(self, inks: Iterable[str]) -> int:
        """The protocol's plane set for these inks.

        The inks have to be one of the machine's colour sets, and the protocol
        has to know the set too.
        """
        wanted = frozenset(inks)
        if not any(frozenset(colours) == wanted for colours in self.colour_sets):
            raise ProfileError(f"{self.name} cannot print the planes {sorted(wanted)}")
        for number, planes in lpw1.PLANE_SETS.items():
            if frozenset(planes) == wanted:
                return number
        raise ProfileError(f"the protocol has no plane set for {sorted(wanted)}")

    def plane_order(self, plane_set: int) -> tuple[str, ...]:
        """The order the planes of a plane set are packed in."""
        return tuple(lpw1.PLANE_SETS[plane_set])


def load_profile_tool(root: Path | None = None) -> ModuleType:
    """The checkout's profile loader (`tools/profile.py`), loaded by path."""
    root = root or repo_root()
    path = root / "tools" / "profile.py"
    spec = importlib.util.spec_from_file_location("librejet_profile_tool", path)
    if spec is None or spec.loader is None:
        raise ProfileError(f"the profile loader cannot be loaded from {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def load_machine(name: str, root: Path | None = None) -> Machine:
    """Read a machine profile and everything the host derives from it."""
    root = root or repo_root()
    tool = load_profile_tool(root)
    try:
        profile = tool.load(name)
    except SystemExit as error:  # the tool reports a bad profile by exiting
        raise ProfileError(f"{name}: {error}") from error

    try:
        dpi = tuple(int(value) for value in profile["machine"]["resolution_dpi"])
        size_mm = profile["media"]["size_mm"]
        head_doc = profile["heads"]
        nozzle_doc = profile["standards"]["hp45"]["nozzles"]
    except (KeyError, TypeError) as error:
        raise ProfileError(f"{name}: the profile is missing {error}") from error
    if len(dpi) != 2:
        raise ProfileError(f"{name}: the resolution is {dpi}, it should be [xdpi, ydpi]")

    width_px = _pixels(size_mm[0], dpi[0])
    height_px = _pixels(size_mm[1], dpi[1])

    nozzles = load_nozzle_map(root / nozzle_doc["map"])
    swath_rows = nozzles.swath_rows
    swath_mm = nozzle_doc.get("swath_mm")
    if swath_mm is not None:
        rows = _pixels(float(swath_mm), dpi[1])
        if rows != swath_rows:
            raise ProfileError(
                f"{name}: the head covers {rows} raster rows over {swath_mm} mm, "
                f"but its nozzle map has {swath_rows}"
            )

    inks = [str(ink) for ink in head_doc.get("inks", [])]
    count = int(head_doc.get("count", len(inks)))
    if count != len(inks):
        raise ProfileError(f"{name}: {count} heads but {len(inks)} inks")
    heads = tuple(Head(index=index, ink=ink) for index, ink in enumerate(inks))
    colour_sets = tuple(tuple(str(ink) for ink in colours) for colours in head_doc.get("colors", []))

    trays = tuple(
        int(tray["id"])
        for tray in profile.get("media", {}).get("capabilities", {}).get("trays", [])
        if "id" in tray
    )

    return Machine(
        name=name,
        kind=str(profile["machine"].get("kind", "inkjet")),
        dpi=(dpi[0], dpi[1]),
        page_width_px=width_px,
        page_height_px=height_px,
        heads=heads,
        colour_sets=colour_sets,
        swath_rows=swath_rows,
        nozzles=nozzles,
        trays=trays,
    )


def _pixels(millimetres: float, dpi: int) -> int:
    """The size of a length in millimetres in pixels at this resolution."""
    if dpi <= 0:
        raise ProfileError(f"the resolution {dpi} is not a resolution")
    return round(millimetres * dpi / 25.4)
