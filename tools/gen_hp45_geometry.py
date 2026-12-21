#!/usr/bin/env python3
"""Envelope, mounting features and contact-pad geometry of the HP45 cartridge.

Everything is read from two files:

  heads/hp45/upstream/Ytec3D/HP45.STEP  Ytec3D's simplified cartridge model,
                                        kept verbatim (CC BY-SA 4.0)
  heads/hp45/connector.json             the pads of the Molex 52180-H01 connector
                                        that mates with the contacts, transcribed

and written to heads/hp45/geometry.json.  The numbers are never typed in: each
is picked from the model by a rule, and a rule that no longer finds what it
expects stops the run.  Replace a vendor file, re-run, and `--check` tells
whether the JSON on disk is stale.

  tools/gen_hp45_geometry.py            (re)write the file
  tools/gen_hp45_geometry.py --check    exit 1 when the file on disk differs

Frame.  The cartridge frame is the vendor model's own: x across the 18.8 mm
thickness, y from the feet up to the top, z from the contact end along the
body.  On a printer that stands the cartridge nozzle-down, x is the paper feed
axis, y is vertical and z is the scan axis.  The numbered pads come from the
connector data; the rule maps connector (x, y) to cartridge (x, -y + o), with o
chosen so the connector's pads sit as close as possible to the model's own pad
field (the two disagree by about 2 % along y; see open_questions).

A KiCad footprint for the same connector may be given with --kicad instead of
the transcribed file; the generator reads the pad positions the same way.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import step_planes as sp  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
UPSTREAM = ROOT / "heads/hp45/upstream/Ytec3D"
DEFAULT_STEP = UPSTREAM / "HP45.STEP"
DEFAULT_CONNECTOR = ROOT / "heads/hp45/connector.json"
DEFAULT_CONTACTS = ROOT / "heads/hp45/contacts.json"
DEFAULT_OUT = ROOT / "heads/hp45/geometry.json"

PAD_COUNT = 52
PAD_SIZE = (1.6, 1.9)
AXIS = {"X": 0, "Y": 1, "Z": 2}
ANCHOR = (7.05, 15.85)

SOURCE = {
    "author": "Ytec3D",
    "license": "CC-BY-SA-4.0",
    "page": "https://ytec3d.com/hp45-inkjet-printhead/",
    "model": "heads/hp45/upstream/Ytec3D/HP45.STEP",
    "model_from": "https://ytec3d.com/wp-content/uploads/2021/05/HP45-information-20210523.zip",
    "connector_data": "heads/hp45/connector.json",
    "connector_data_from": "transcribed from Ytec3D's footprint for the Molex 52180-H01; the footprint file itself is not redistributed",
    "connector": "Molex 52180-H01",
}

FRAME = {
    "units": "mm",
    "name": "cartridge",
    "origin": "middle of the contact end, on the level of the feet",
    "x": "across the 18.8 mm thickness; on a printer this is the paper-feed axis",
    "y": "from the feet up to the top of the cartridge; vertical on a printer, up is positive",
    "z": "from the contact end along the body; the scan axis on a printer",
    "pads_face": "-z, on the contact end",
}


class GeometryError(ValueError):
    """A selection rule did not find what it expects in the vendor files."""


def _r(values: Any, digits: int = 3) -> Any:
    if isinstance(values, (list, tuple)):
        return [_r(v, digits) for v in values]
    return round(float(values), digits) + 0.0


def _box(face: sp.Face) -> dict[str, Any]:
    return {"min": _r(face.lo), "max": _r(face.hi), "size": _r(face.size)}


def _near(a: float, b: float, tol: float) -> bool:
    return abs(a - b) <= tol


def pick(rows: list[sp.Face], what: str, axis: str, level: float, tol: float = 0.05, **want: float) -> list[sp.Face]:
    """Planes normal to `axis` at `level`; `want` (size_0, lo_2, hi_1, ...) bounds the result."""
    out = []
    for face in rows:
        if face.axis != axis or not _near(face.lo[AXIS[axis]], level, tol):
            continue
        places = {"size": face.size, "lo": face.lo, "hi": face.hi}
        if all(_near(places[key.split("_")[0]][int(key.split("_")[1])], value, tol) for key, value in want.items()):
            out.append(face)
    if not out:
        raise GeometryError(f"{what}: no {axis} plane at {level} matching {want}")
    return out


def _largest(rows: list[sp.Face]) -> sp.Face:
    return max(rows, key=lambda f: f.area)


def _extent(faces: list[sp.Face]) -> dict[str, Any]:
    lo, hi = sp.bounds(faces)
    return {"min": _r(lo), "max": _r(hi)}


def _normal(points: Sequence[Sequence[float]]) -> tuple[float, float, float]:
    """The unit normal of a flat loop of points in walking order, by Newell's method."""
    n = [0.0, 0.0, 0.0]
    for a, b in zip(points, list(points[1:]) + [points[0]]):
        n[0] += (a[1] - b[1]) * (a[2] + b[2])
        n[1] += (a[2] - b[2]) * (a[0] + b[0])
        n[2] += (a[0] - b[0]) * (a[1] + b[1])
    length = math.sqrt(sum(c * c for c in n))
    if length < 1e-9:
        raise GeometryError("holder: the corners of the bevel do not span a plane")
    return (n[0] / length, n[1] / length, n[2] / length)


def holder(
    body: list[sp.Face],
    other: list[sp.Face] | None = None,
    corners: Callable[[sp.Face], Sequence[Sequence[float]]] | None = None,
) -> dict[str, Any]:
    """The planes a carriage rests a cartridge on, stops it against and cages it with.

    Each is picked by what a face is and where it looks, in the cartridge frame
    (y up from the feet, z from the contact end along the body).  `body` holds
    the faces that lie flat on an axis and `other` the rest, the slanted and the
    curved ones, which count wherever they stand in the way.  `corners` reads
    the corner points of a slanted face; without it no clamp slope is looked for.

      rests_on         the widest face that looks down behind the nose: the underside
      hangs_below      the smaller flat faces that look down, lower than that one, nose first
      shelf_from_z     behind the last face of any kind that lies below the underside
      underside_groove what is cut less than a millimetre up into the underside
      stop_face        the tallest face that looks back along the body, short of the far end
      beyond_the_stop  what stands just behind that face, in bands across the thickness
      stop_window_y    the tallest band of the stop face with nothing behind it
      clamp_slope      the bevel across the top of the back, for a clamp screw to press against
      far_z            the far end of the body
      front_tab        what stands in front of the plane of the contacts
    """

    def box(faces: list[sp.Face]) -> dict[str, Any]:
        lo, hi = sp.bounds(faces)
        return {"x": _r([lo[0], hi[0]]), "y": _r([lo[1], hi[1]]), "z": _r([lo[2], hi[2]])}

    every = body + list(other or [])
    down = [f for f in body if f.axis == "Y" and 5.0 < f.lo[1] < 30.0]
    if not down:
        raise GeometryError("holder: no face of the body looks down behind the nose")
    rest = _largest(down)
    hangs = sorted((f for f in down if f.hi[1] < rest.lo[1] - 0.05), key=lambda f: (f.lo[2], f.lo[0]))
    below = [f for f in every if f.lo[1] > 5.0 and f.hi[1] <= rest.lo[1] + 0.05 and f.lo[1] < rest.lo[1] - 0.05]
    far_end = max(f.hi[2] for f in body)
    far = far_end - 5.0
    stop_z = max(
        (f.lo[2] for f in body if f.axis == "Z" and f.size[1] > 10.0 and 40.0 < f.lo[2] < far), default=None
    )
    if stop_z is None:
        raise GeometryError("holder: no tall face looks back along the body short of its far end")
    stop_faces = [f for f in body if f.axis == "Z" and _near(f.lo[2], stop_z, 0.05)]
    stop_y = (min(f.lo[1] for f in stop_faces), max(f.hi[1] for f in stop_faces))
    bands: list[list[sp.Face]] = []
    just_behind = (
        f
        for f in every
        if f.hi[2] > stop_z + 0.05 and stop_z - 10.0 < f.lo[2] < far and f.size[2] <= 20.0 and f.lo[1] < stop_y[1] - 0.05
    )
    for face in sorted(just_behind, key=lambda f: f.lo[1]):
        if bands and face.lo[1] <= max(f.hi[1] for f in bands[-1]) + 0.05:
            bands[-1].append(face)
        else:
            bands.append([face])
    window, best, cursor = [stop_y[0], stop_y[0]], 0.0, stop_y[0]
    spans = [(min(f.lo[1] for f in band), max(f.hi[1] for f in band)) for band in bands]
    for lo, hi in sorted(spans) + [(stop_y[1], stop_y[1])]:
        lo = min(max(lo, stop_y[0]), stop_y[1])
        if lo - cursor > best:
            window, best = [cursor, lo], lo - cursor
        cursor = max(cursor, hi)
    if best < 1.0:
        raise GeometryError("holder: no band of the stop face is free behind it")
    groove = [f for f in below if f.lo[1] > rest.lo[1] - 1.0]
    slope = None
    if corners:
        width = max(f.hi[0] for f in body) - min(f.lo[0] for f in body)
        bevels = [
            f
            for f in other or []
            if f.surface == "PLANE"
            and f.size[0] > 0.9 * width
            and f.size[1] > 1.0
            and _near(f.hi[2], far_end, 0.05)
            and f.lo[1] > stop_y[1]
        ]
        if not bevels:
            raise GeometryError("holder: no bevel across the full thickness closes the top of the back")
        bevel = _largest(bevels)
        normal = _normal(corners(bevel))
        centre = tuple((bevel.lo[i] + bevel.hi[i]) / 2 for i in range(3))
        middle = tuple((min(f.lo[i] for f in body) + max(f.hi[i] for f in body)) / 2 for i in range(3))
        if sum(normal[i] * (centre[i] - middle[i]) for i in range(3)) < 0.0:
            normal = tuple(-c for c in normal)
        if normal[1] < 0.05 or normal[2] < 0.05:
            raise GeometryError("holder: the bevel at the top of the back does not look back and up")
        slope = {
            "y": _r([bevel.lo[1], bevel.hi[1]]),
            "z": _r([bevel.lo[2], bevel.hi[2]]),
            "normal": _r(normal, 4),
            "tilt_deg": _r(math.degrees(math.atan2(normal[1], normal[2]))),
        }
    front = [f for f in body if f.lo[2] < -0.05]
    if not front:
        raise GeometryError("holder: nothing stands in front of the plane of the contacts")
    return {
        "rests_on": {"y": _r(rest.lo[1]), "z": _r([rest.lo[2], rest.hi[2]])},
        "hangs_below": [box([f]) for f in hangs],
        "shelf_from_z": _r(max(f.hi[2] for f in below)) if below else _r(rest.lo[2]),
        "underside_groove": box(groove) if groove else None,
        "stop_face": {"z": _r(stop_z), "y": _r(list(stop_y))},
        "beyond_the_stop": [box(band) for band in bands],
        "stop_window_y": _r(window),
        "clamp_slope": slope,
        "far_z": _r(far_end),
        "front_tab": box(front),
    }


def model(step: Path) -> dict[str, Any]:
    entities = sp.load(step)
    every = sp.faces(entities)
    rows = sp.planes(every)
    if not rows:
        raise GeometryError("the model has no solid with readable faces")
    small = [f for f in rows if f.axis == "Z" and _near(f.size[0], PAD_SIZE[0], 0.05) and _near(f.size[1], PAD_SIZE[1], 0.05)]
    if len(small) != PAD_COUNT or len({f.solid for f in small}) != 1:
        raise GeometryError(f"expected {PAD_COUNT} contact pads of {PAD_SIZE} in one solid, found {len(small)}")
    nose_name = small[0].solid
    area = {s: sum(f.area for f in rows if f.solid == s) for s in {f.solid for f in rows}}
    body_name = max((s for s in area if s != nose_name), key=area.get, default=None)
    if body_name is None:
        raise GeometryError("the model has only one solid")
    body = [f for f in rows if f.solid == body_name]
    other = [f for f in every if f.solid == body_name and (f.surface != "PLANE" or f.axis == "-")]
    nose = [f for f in rows if f.solid == nose_name]
    lo, hi = sp.bounds(rows)
    nlo, nhi = sp.bounds(nose)
    blo, bhi = sp.bounds(body)
    pad_z = small[0].lo[2]

    walls: dict[float, list[sp.Face]] = {}
    for face in body:
        if face.axis == "X" and _near(face.size[1], 4.0, 0.05) and 9.0 < face.lo[1] < 10.0 and _near(face.lo[2], 19.0, 0.05):
            walls.setdefault(round(abs(face.lo[0]), 2), []).append(face)
    if len(walls) < 2:
        raise GeometryError(f"ink inlet: expected a bore and an outer wall, found {sorted(walls)}")
    half_bore, half_flange = sorted(walls)[:2]
    floor = pick(body, "ink inlet floor", "Y", max(f.hi[1] for f in walls[half_bore]), size_0=2 * half_bore)

    slot = [f for f in body if f.axis == "X" and 4.0 < abs(f.lo[0]) < 7.5 and f.lo[1] > 60]
    if len({round(f.lo[0], 2) for f in slot}) < 2:
        raise GeometryError("side slot: expected at least two wall planes")

    feet = pick(rows, "feet", "Y", lo[1])
    back = _largest(pick(body, "back face", "Z", pad_z + 0.3))
    tab = _largest(pick(body, "back tab", "Z", blo[2]))
    nozzle = pick(nose, "nozzle plate", "Y", nlo[1])
    plate = pick(nose, "contact plate", "Z", pad_z + 0.1)
    return {
        "solids": {"body": body_name, "nozzle_assembly": nose_name, "planes": len(rows)},
        "envelope": {"min": _r(lo), "max": _r(hi), "size": _r([hi[i] - lo[i] for i in range(3)])},
        "body": {"min": _r(blo), "max": _r(bhi), "size": _r([bhi[i] - blo[i] for i in range(3)])},
        "nozzle_assembly": {"min": _r(nlo), "max": _r(nhi), "size": _r([nhi[i] - nlo[i] for i in range(3)])},
        "nozzle_plate": _box(_largest(nozzle)),
        "feet": [_box(f) for f in feet],
        "back_face": _box(back),
        "back_tab": _box(tab),
        "top": _box(_largest(pick(body, "top", "Y", bhi[1]))),
        "contact_plate": _box(_largest(plate)),
        "ink_inlet": {
            "opening_plane_y": _r(walls[half_bore][0].lo[1]),
            "floor_y": _r(floor[0].lo[1]),
            "bore_half_width": _r(half_bore, 2),
            "flange_half_width": _r(half_flange, 2),
            "bore": _extent(walls[half_bore]),
            "flange": _extent(walls[half_flange]),
            "other_walls": [_extent([f]) for d in sorted(walls)[2:] for f in walls[d]],
        },
        "side_slot": {"walls_x": sorted({round(f.lo[0], 2) for f in slot}), **_extent(slot)},
        "pads_model": sorted(
            ({"x": _r((f.lo[0] + f.hi[0]) / 2, 2), "y": _r((f.lo[1] + f.hi[1]) / 2, 2)} for f in small),
            key=lambda p: (p["x"], p["y"]),
        ),
        "pad_plane_z": _r(pad_z),
        "pad_size": list(PAD_SIZE),
        "holder": holder(body, other, lambda f: sp.points(entities, f.face_id)),
    }


PAD = re.compile(
    r'\(pad\s+("[^"]*"|[^\s)]+)\s+(\w+)\s+(\w+)\s+\(at\s+([-\d.]+)\s+([-\d.]+)(?:\s+[-\d.]+)?\)'
    r"\s+\(size\s+([-\d.]+)\s+([-\d.]+)\)(?:\s+\(drill\s+(?:oval\s+)?([-\d.]+)(?:\s+([-\d.]+))?\))?"
    r"\s+\(layers\s+([^)]*)\)"
)
SILK = re.compile(r"\(fp_line\s+\(start\s+([-\d.]+)\s+([-\d.]+)\)\s+\(end\s+([-\d.]+)\s+([-\d.]+)\)")


def footprint(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8", errors="replace")
    pads, holes = [], []
    for token, kind, shape, x, y, w, h, d1, d2, _layers in PAD.findall(text):
        number = token.strip('"')
        if number:
            pads.append({"pad": int(number), "x": float(x), "y": float(y), "size": [float(w), float(h)], "shape": shape})
        else:
            holes.append({"x": float(x), "y": float(y), "size": [float(w), float(h)], "drill": [float(d1), float(d2 or d1)], "shape": shape})
    pads.sort(key=lambda p: p["pad"])
    if [p["pad"] for p in pads] != list(range(1, PAD_COUNT + 1)):
        raise GeometryError(f"the footprint has {len(pads)} numbered pads, expected {PAD_COUNT}")
    lines = [(float(a), float(b), float(c), float(d)) for a, b, c, d in SILK.findall(text)]
    if not lines:
        raise GeometryError("the footprint has no silk outline made of straight lines")
    return {
        "pads": pads,
        "locating_holes": holes,
        "pad_diameter": _r(pads[0]["size"][0], 2),
        "pad_extent": {"x": _r([min(p["x"] for p in pads), max(p["x"] for p in pads)], 2), "y": _r([min(p["y"] for p in pads), max(p["y"] for p in pads)], 2)},
        "silk_outline": {"x": _r([min(l[0] for l in lines), max(l[2] for l in lines)], 2), "y": _r([min(l[1] for l in lines), max(l[3] for l in lines)], 2)},
    }


def connector(path: Path, kicad: Path | None = None) -> dict[str, Any]:
    """The connector's numbered pads, locating holes and outline.

    The transcribed file is the default.  A KiCad footprint given as `kicad` is
    parsed instead, so the transcribed numbers can be re-checked against their
    origin.
    """
    if kicad is not None:
        return footprint(kicad)
    doc = json.loads(path.read_text(encoding="utf-8"))
    foot = {key: doc[key] for key in ("pads", "locating_holes", "pad_diameter", "pad_extent", "silk_outline")}
    if [p["pad"] for p in foot["pads"]] != list(range(1, PAD_COUNT + 1)):
        raise GeometryError(f"the connector data has {len(foot['pads'])} numbered pads, expected {PAD_COUNT}")
    return foot


def numbered(foot: dict[str, Any], geo: dict[str, Any]) -> tuple[list[dict[str, Any]], float, float]:
    """Footprint pads placed in the cartridge frame, the offset used and the worst residual.

    The first pass puts footprint pad 1 on the nearest model pad; the second pass
    recentres the offset so the model's slightly longer pad field spreads its
    error evenly instead of piling it up at the far end.
    """
    targets = geo["pads_model"]
    anchor = min(targets, key=lambda p: abs(p["x"] - ANCHOR[0]) + abs(p["y"] - ANCHOR[1]))
    offset = anchor["y"] + foot["pads"][0]["y"]
    out: list[dict[str, Any]] = []
    for _pass in range(2):
        out = []
        for pad in foot["pads"]:
            x, y = pad["x"], -pad["y"] + offset
            near = min(targets, key=lambda p: (p["x"] - x) ** 2 + (p["y"] - y) ** 2)
            out.append({"pad": pad["pad"], "x": _r(x, 2), "y": _r(y, 2), "model_dx": _r(near["x"] - x, 2), "model_dy": _r(near["y"] - y, 2)})
        offset += sum(p["model_dy"] for p in out) / len(out)
    worst = max((p["model_dx"] ** 2 + p["model_dy"] ** 2) ** 0.5 for p in out)
    return out, _r(offset, 2), _r(worst, 2)


def derive(step: Path, foot: dict[str, Any], contacts: Path) -> dict[str, Any]:
    geo = model(step)
    pads, offset, residual = numbered(foot, geo)
    names = {c["contact"]: c["name"] for c in json.loads(contacts.read_text(encoding="utf-8"))["contacts"]}
    if sorted(names) != [p["pad"] for p in pads]:
        raise GeometryError("the contact map and the footprint number the pads differently")
    for pad in pads:
        pad["name"] = names[pad["pad"]]
    return {
        "schema": "librejet.head-geometry/1",
        "source": SOURCE,
        "frame": FRAME,
        "confidence": "vendor model, not yet checked on a physical cartridge",
        "envelope": geo["envelope"],
        "solids": geo["solids"],
        "body": geo["body"],
        "nozzle_assembly": geo["nozzle_assembly"],
        "nozzle_plate": geo["nozzle_plate"],
        "feet": geo["feet"],
        "back_face": geo["back_face"],
        "back_tab": geo["back_tab"],
        "top": geo["top"],
        "contact_plate": geo["contact_plate"],
        "ink_inlet": geo["ink_inlet"],
        "side_slot": geo["side_slot"],
        "pad_plane_z": geo["pad_plane_z"],
        "pad_size": geo["pad_size"],
        "holder": geo["holder"],
        "connector": {
            "part": SOURCE["connector"],
            "data": SOURCE["connector_data"],
            "pad_diameter": foot["pad_diameter"],
            "pad_extent": foot["pad_extent"],
            "silk_outline": foot["silk_outline"],
            "to_cartridge": {"x": "x", "y": f"-y + {offset}"},
            "worst_pad_offset_from_model": residual,
        },
        "pads": pads,
        "pads_model": geo["pads_model"],
        "connector_locating_holes": foot["locating_holes"],
        "open_questions": [
            f"The model's pads run about 2 % longer than the connector footprint (worst offset {residual} mm). "
            "The footprint follows the connector maker's drawing and is what the PCB must match; "
            "measure a cartridge before tightening the holder.",
            "Ytec3D's model is simplified: curves are not modelled and the spring tab is a block.",
            "Where a carriage may clamp the cartridge is read from the model: a 20 degree bevel closes the top of its back. "
            "Check it on a cartridge before cutting a screw seat to it.",
        ],
    }


def _dump(doc: dict[str, Any]) -> str:
    """JSON with one pad (or hole, foot, question) per line, like the other generated HP45 files."""
    lists = [key for key, value in doc.items() if isinstance(value, list)]
    head = {key: value for key, value in doc.items() if key not in lists}
    text = json.dumps(head, indent=2, ensure_ascii=False).rstrip()[:-1].rstrip()
    for position, key in enumerate(lists):
        items = doc[key]
        text += f',\n  "{key}": ['
        for index, item in enumerate(items):
            text += "\n    " + json.dumps(item, ensure_ascii=False, sort_keys=True) + ("," if index < len(items) - 1 else "")
        text += "\n  ]"
    return text + "\n}\n"


def render(step: Path, connector_path: Path, contacts: Path, kicad: Path | None = None) -> str:
    return _dump(derive(step, connector(connector_path, kicad), contacts))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--step", type=Path, default=DEFAULT_STEP)
    parser.add_argument("--connector", type=Path, default=DEFAULT_CONNECTOR,
                        help="the transcribed connector pads (heads/hp45/connector.json)")
    parser.add_argument("--kicad", type=Path, default=None,
                        help="a KiCad footprint to read the pads from instead of the transcribed file")
    parser.add_argument("--contacts", type=Path, default=DEFAULT_CONTACTS)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--check", action="store_true", help="compare with the file on disk, write nothing")
    args = parser.parse_args(argv)
    try:
        text = render(args.step, args.connector, args.contacts, args.kicad)
        json.loads(text)
    except (OSError, KeyError, ValueError, IndexError) as error:
        print(f"hp45 geometry: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    if args.check:
        current = args.out.read_text(encoding="utf-8") if args.out.exists() else ""
        if current != text:
            print(f"hp45 geometry: {args.out} is out of date; run tools/gen_hp45_geometry.py", file=sys.stderr)
            return 1
        return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    print(f"wrote {args.out} ({len(text.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
