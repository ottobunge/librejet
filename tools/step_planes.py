#!/usr/bin/env python3
"""Planar faces of every solid in a STEP file, with axis-aligned bounds.

Standard library only.  Written for vendor models that ship as STEP (the HP45
cartridge) so that a CAD envelope or a pad table is read from the vendor's own
geometry instead of being typed in.

What is read

  MANIFOLD_SOLID_BREP / BREP_WITH_VOIDS   one record per solid (outer shell)
  ADVANCED_FACE(name,(bounds),surface,.)  one record per face; the surface
                                          type tells a PLANE from anything else
  POLY_LOOP                               vertices listed directly
  EDGE_LOOP / ORIENTED_EDGE               the EDGE_CURVE reference is the LAST
                                          argument of an ORIENTED_EDGE and its
                                          first two arguments are the vertices

Only straight edges are followed (a loop made of B-spline edges is skipped, so
a face bounded by curves reports fewer vertices than it has).  A face counts as
planar when its vertices are coplanar within `TOL`; its normal axis is the axis
in which it has no extent.

Usage

  tools/step_planes.py FILE.STEP [--solid NAME] [--top N] [--json OUT]

prints, per solid, the largest planes first:

  <solid> <axis or -> lo=(x y z) hi=(x y z) size=(x y z) v=<vertices>

Library use: `load`, `points`, `faces`, `planes`, `bounds`.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

TOL = 1e-6
SOLID_TYPES = ("MANIFOLD_SOLID_BREP", "BREP_WITH_VOIDS")
NUM = re.compile(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?")
ENTITY = re.compile(r"#(\d+)\s*=\s*([A-Z0-9_]+)\s*\((.*?)\)\s*;", re.S)
REF = re.compile(r"#(\d+)")


def load(path: str | Path) -> dict[int, tuple[str, str]]:
    """Every simple entity record of the file as {id: (type, arguments)}."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    return {int(m.group(1)): (m.group(2), m.group(3)) for m in ENTITY.finditer(text)}


def refs(args: str) -> list[int]:
    return [int(x) for x in REF.findall(args)]


def _numbers(args: str) -> list[float]:
    return [float(x) for x in NUM.findall(args)]


@dataclass(frozen=True)
class Face:
    solid: str
    surface: str
    lo: tuple[float, float, float]
    hi: tuple[float, float, float]
    vertices: int
    face_id: int

    @property
    def size(self) -> tuple[float, float, float]:
        return tuple(round(self.hi[i] - self.lo[i], 6) for i in range(3))

    @property
    def area(self) -> float:
        s = self.size
        return max(s[0] * s[1], s[0] * s[2], s[1] * s[2])

    @property
    def axis(self) -> str:
        """The normal axis of a plane ("X", "Y", "Z"), or "-" when not planar."""
        s = self.size
        if max(s) < TOL:
            return "-"
        flat = [i for i in range(3) if s[i] < TOL]
        return "XYZ"[flat[0]] if flat else "-"


def _point(entities: dict[int, tuple[str, str]], point_id: int) -> list[float]:
    return _numbers(entities[point_id][1])[-3:]


def _vertex(entities: dict[int, tuple[str, str]], ref: int) -> list[float] | None:
    kind, args = entities[ref]
    if kind == "VERTEX_POINT":
        inner = refs(args)
        return _point(entities, inner[0]) if inner else None
    return _point(entities, ref)


def _walk(ends: list[list[list[float]]]) -> list[list[float]]:
    """The same points as `ends` holds, each two-ended item followed by one that shares a point."""
    todo = ends[:]
    out: list[list[float]] = []
    here: list[float] | None = None
    while todo:
        index = 0 if here is None else next((k for k, e in enumerate(todo) if here in e), 0)
        e = todo.pop(index)
        if len(e) == 2:
            here = e[0] if here == e[1] else e[1]
        elif e:
            here = None
        out.extend(e)
    return out


def points(entities: dict[int, tuple[str, str]], face_id: int) -> list[list[float]]:
    """The corner points of one face, bound by bound, each loop walked edge by edge.

    Every straight edge of an EDGE_LOOP contributes both its ends, so the count
    of points does not depend on the walk, and following them in order goes
    round a closed loop: Newell's method over the result gives its normal.
    """
    face_refs = refs(entities[face_id][1])
    if len(face_refs) < 2:
        return []
    ends: list[list[list[float]]] = []
    for bound in face_refs[:-1]:
        for loop_id in refs(entities[bound][1]):
            loop_kind, loop_args = entities[loop_id]
            if loop_kind == "POLY_LOOP":
                ends.extend([p] for v in refs(loop_args) if (p := _vertex(entities, v)))
                continue
            for oriented in refs(loop_args):
                edge_kind, edge_args = entities[oriented]
                edge_refs = refs(edge_args)
                edge = entities[edge_refs[-1]] if edge_kind == "ORIENTED_EDGE" else entities[oriented]
                if edge[0] != "EDGE_CURVE":
                    continue
                ends.append([p for v in refs(edge[1])[:2] if (p := _vertex(entities, v))])
    return _walk(ends)


def faces(entities: dict[int, tuple[str, str]], solid: str | None = None) -> list[Face]:
    """Every face of the outer shell of each solid that has readable vertices."""
    out: list[Face] = []
    for _id, (kind, args) in entities.items():
        if kind not in SOLID_TYPES:
            continue
        name = args.split(",")[0].strip().strip("'")
        if solid is not None and name != solid:
            continue
        shells = refs(args)
        if not shells:
            continue
        for face_id in refs(entities[shells[0]][1]):
            face_refs = refs(entities[face_id][1])
            if len(face_refs) < 2:
                continue
            surface = entities[face_refs[-1]][0]
            pts = points(entities, face_id)
            if not pts:
                continue
            lo = tuple(min(p[i] for p in pts) for i in range(3))
            hi = tuple(max(p[i] for p in pts) for i in range(3))
            out.append(Face(name, surface, lo, hi, len(pts), face_id))  # type: ignore[arg-type]
    out.sort(key=lambda f: (f.solid, -f.area, f.face_id))
    return out


def planes(rows: list[Face], axis: str | None = None) -> list[Face]:
    """The planar faces among `rows`, optionally only those normal to `axis`."""
    return [f for f in rows if f.surface == "PLANE" and f.axis != "-" and (axis is None or f.axis == axis)]


def bounds(rows: list[Face]) -> tuple[list[float], list[float]]:
    lo = [min(f.lo[i] for f in rows) for i in range(3)]
    hi = [max(f.hi[i] for f in rows) for i in range(3)]
    return lo, hi


def _rounded(row: Face) -> dict:
    data = asdict(row)
    data["lo"] = [round(v, 4) for v in row.lo]
    data["hi"] = [round(v, 4) for v in row.hi]
    data["size"] = list(row.size)
    data["axis"] = row.axis
    return data


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("file")
    parser.add_argument("--solid", help="only this solid")
    parser.add_argument("--top", type=int, default=40, help="planes per solid to print")
    parser.add_argument("--json", help="also write every face to this file")
    args = parser.parse_args()
    rows = faces(load(args.file), args.solid)
    if not rows:
        print("no solid with readable faces", file=sys.stderr)
        return 1
    names = list(dict.fromkeys(f.solid for f in rows))
    lo, hi = bounds(rows)
    print(f"{len(names)} solids, {len(rows)} faces, size {hi[0] - lo[0]:.2f} x {hi[1] - lo[1]:.2f} x {hi[2] - lo[2]:.2f}")
    for name in names:
        mine = [f for f in rows if f.solid == name]
        slo, shi = bounds(mine)
        print(f"== {name}: {len(mine)} faces, size {shi[0] - slo[0]:.2f} x {shi[1] - slo[1]:.2f} x {shi[2] - slo[2]:.2f}")
        for f in [f for f in mine if f.axis != "-"][: args.top]:
            level = {"X": f.lo[0], "Y": f.lo[1], "Z": f.lo[2]}[f.axis]
            print(f"  {f.axis} at {level:8.3f} size=({f.size[0]:7.3f} {f.size[1]:7.3f} {f.size[2]:7.3f})"
                  f" lo=({f.lo[0]:.2f} {f.lo[1]:.2f} {f.lo[2]:.2f}) hi=({f.hi[0]:.2f} {f.hi[1]:.2f} {f.hi[2]:.2f}) v={f.vertices}")
    if args.json:
        Path(args.json).write_text(json.dumps([_rounded(f) for f in rows], indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
