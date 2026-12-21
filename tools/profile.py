#!/usr/bin/env python3
"""Read and check the machine profiles under profiles/.

A profile is YAML.  It may pull in shared documents:

    includes: [frame-a4]           # merged first, from profiles/includes/<name>.yaml
    standards: [hp45, nema17]      # each becomes standards.<id>, from profiles/standards/*/<id>.yaml

Later keys win over earlier ones (includes first, then the file itself);
nested mappings are merged key by key and lists are replaced.

Usage:
  tools/profile.py list                      names of the machine profiles
  tools/profile.py show [NAME] [--json]      merged profile (default: the name in profiles/default)
  tools/profile.py get PATH [NAME]           one value, e.g. get standards.hp45.nozzles.rows
  tools/profile.py validate [NAME]           structural checks; exit 1 on a problem
  tools/profile.py mm NAME WIDTH_PX HEIGHT_PX     pixels to millimetres at the profile's resolution
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(os.environ.get("LP_REPO_ROOT", Path(__file__).resolve().parent.parent))
PROFILES = ROOT / "profiles"
STANDARDS = PROFILES / "standards"
INCLUDES = PROFILES / "includes"
CONFIDENCE = ("measured", "datasheet", "vendor model", "estimate", "assumption")


def _load_yaml(path: Path) -> dict:
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise SystemExit(f"{path}: a profile must be a mapping")
    return doc


def _merge(base: dict, overlay: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _find_standard(standard_id: str) -> Path:
    hits = sorted(STANDARDS.glob(f"*/{standard_id}.yaml"))
    if len(hits) != 1:
        raise SystemExit(f"standard {standard_id!r}: {len(hits)} files match under {STANDARDS}")
    return hits[0]


def default_name() -> str:
    marker = PROFILES / "default"
    if marker.exists():
        return marker.read_text(encoding="utf-8").strip()
    profiles = sorted(p.stem for p in PROFILES.glob("*.yaml") if p.stem != "default")
    if not profiles:
        raise SystemExit(f"no profiles under {PROFILES}")
    return profiles[0]


def names() -> list[str]:
    return sorted(p.stem for p in PROFILES.glob("*.yaml"))


def load(name: str) -> dict:
    """Return the fully merged profile: includes resolved, standards attached under `standards`."""
    path = PROFILES / f"{name}.yaml"
    if not path.exists():
        raise SystemExit(f"no profile {path}")
    doc = _load_yaml(path)
    merged: dict = {}
    for include in doc.pop("includes", []) or []:
        merged = _merge(merged, _load_yaml(INCLUDES / f"{include}.yaml"))
    merged = _merge(merged, doc)
    wanted = merged.pop("standards", []) or []
    resolved: dict = {}
    for standard_id in wanted:
        resolved[standard_id] = _load_yaml(_find_standard(standard_id))
    merged["standards"] = resolved
    merged["profile"] = name
    return merged


def get(profile: dict, dotted: str):
    """The value at a dotted path; a list is indexed in square brackets, as in heads.inks[0]."""
    node: object = profile
    for part in dotted.split("."):
        name, index = _PART.fullmatch(part).groups()
        if isinstance(node, dict) and name in node:
            node = node[name]
        else:
            raise SystemExit(f"profile has no key {dotted!r} (stuck at {part!r})")
        if index is not None:
            if isinstance(node, list) and 0 <= int(index) < len(node):
                node = node[int(index)]
            else:
                raise SystemExit(f"profile has no key {dotted!r} (stuck at {part!r})")
    return node


def _walk(node, path: str = ""):
    """Yield (path, node) for every mapping in the document, outermost first."""
    if isinstance(node, dict):
        if path:
            yield path, node
        for key, value in node.items():
            yield from _walk(value, f"{path}.{key}" if path else str(key))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _walk(value, f"{path}[{index}]")


_PART = re.compile(r"([^.\[\]]+)(?:\[(\d+)\])?")


def validate(profile: dict) -> list[str]:
    problems: list[str] = []
    for key in ("machine", "frame", "media", "kinematics"):
        if key not in profile:
            problems.append(f"missing top-level key {key!r}")
    machine = profile.get("machine", {})
    for key in ("name", "variant"):
        if key not in machine:
            problems.append(f"missing machine.{key}")
    if not profile.get("standards"):
        problems.append("no standards attached (standards: [...])")
    for path, node in _walk(profile):
        if isinstance(node, dict):
            if "confidence" in node and node["confidence"] not in CONFIDENCE:
                problems.append(f"{path}: confidence {node['confidence']!r} is not one of {CONFIDENCE}")
            if "confidence" in node and node["confidence"] != "assumption" and not node.get("source"):
                problems.append(f"{path}: confidence {node['confidence']!r} needs a source")
    return problems


def px_to_mm(pixels: float, dpi: float) -> float:
    return round(pixels * 25.4 / dpi, 4)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    show = sub.add_parser("show")
    show.add_argument("name", nargs="?")
    show.add_argument("--json", action="store_true")
    getp = sub.add_parser("get")
    getp.add_argument("path")
    getp.add_argument("name", nargs="?")
    val = sub.add_parser("validate")
    val.add_argument("name", nargs="?")
    mm = sub.add_parser("mm")
    mm.add_argument("name")
    mm.add_argument("width_px", type=float)
    mm.add_argument("height_px", type=float)
    args = parser.parse_args()

    if args.command == "list":
        print("\n".join(names()))
        return 0
    name = args.name or default_name()
    profile = load(name)
    if args.command == "show":
        if args.json:
            print(json.dumps(profile, indent=1, ensure_ascii=False, default=str))
        else:
            print(yaml.safe_dump(profile, sort_keys=False, allow_unicode=True, default_flow_style=None))
        return 0
    if args.command == "get":
        value = get(profile, args.path)
        print(value if isinstance(value, (str, int, float, bool)) or value is None else json.dumps(value, default=str))
        return 0
    if args.command == "validate":
        problems = validate(profile)
        for problem in problems:
            print(f"{name}: {problem}")
        print(f"{name}: {'OK' if not problems else str(len(problems)) + ' problem(s)'}")
        return 1 if problems else 0
    if args.command == "mm":
        dpi = profile["machine"]["resolution_dpi"]
        print(json.dumps({"width_mm": px_to_mm(args.width_px, dpi[0]), "height_mm": px_to_mm(args.height_px, dpi[1])}))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
