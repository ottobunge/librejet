"""Render every CAD design to a PNG picture under docs/renders, so that a person can look at what was built.

parts and vendor scripts get one picture each:   docs/renders/[<profile>-]<kind>-<path with slashes as dashes>.png
assemblies get one picture per view:              docs/renders/[<profile>/]<name>/<view>.png
    always iso, front, right, top; a script may add views, or replace one of the four by name:
        "views": [{"name": "cut", "section": "y=0"},
                  {"name": "hero", "camera": {"target": [0, 0, 0], "yaw": 0.5, "pitch": 0.3, "distance": 400}}]
    a section may name the design's parameters in braces, with arithmetic on them:
        "section": "y={Y0}"   or   "section": "z={STOP} + 3 / 2"
    solidcraft-cli's --section takes a number only, so the values come from the build report.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import sc

ROOT = Path(os.environ.get("LP_REPO_ROOT") or Path(sys.argv[0]).resolve().parent.parent).resolve()
REPORT = ROOT / "build" / "cad-report.json"
RENDERS = ROOT / "docs" / "renders"
KINDS = ("parts", "vendor", "assemblies")
VIEWS = ("iso", "front", "right", "top")
STANDARD_VIEWS = ("iso", "front", "back", "top", "bottom", "left", "right")


def _number(expression: str) -> float:
    """Evaluate a text made of numbers and + - * / ( ), nothing else."""

    def walk(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            value = walk(node.operand)
            return -value if isinstance(node.op, ast.USub) else value
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            left, right = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            return left / right
        raise ValueError("not arithmetic")

    try:
        return walk(ast.parse(expression.strip(), mode="eval"))
    except (ValueError, ZeroDivisionError, SyntaxError, TypeError) as error:
        raise sc.CadError("views", None, f"{expression!r} is not a number: {error}") from error


def resolve(text: str, values: dict) -> str:
    """Put the design's parameters into a section text such as 'y={Y0} + 2' or 'z={STOP},flip'."""
    axis, equals, rest = text.partition("=")
    if not equals:
        return text
    expression, comma, modifiers = rest.partition(",")
    named = [name.strip() for name in re.findall(r"\{([^}]+)\}", expression)]
    missing = [name for name in named if name not in values]
    if missing:
        raise sc.CadError("views", None, f"section {text!r} names parameter {missing[0]!r}, which the design does not have")
    filled = re.sub(r"\{([^}]+)\}", lambda match: repr(float(values[match.group(1).strip()])), expression)
    return f"{axis}={_number(filled):.6g}{comma}{modifiers}"


def _parameters(entry: dict) -> dict:
    """{NAME: number} from the build report's entry for a design."""
    values: dict = {}
    for name, value in ((entry.get("checks") or {}).get("parameters") or {}).items():
        if isinstance(value, (list, tuple)) and value:
            value = value[0]
        if isinstance(value, (int, float)):
            values[name] = value
    return values


def render_part(entry: dict, width: int, height: int) -> list:
    """One iso picture of a part or a vendor model."""
    dashed = "-".join(Path(entry["script"]).with_suffix("").parts[1:])
    prefix = f"{entry['profile']}-" if entry.get("profile") else ""
    out = RENDERS / f"{prefix}{dashed}.png"
    return [sc.snapshot(ROOT / entry["design"], out, width=width, height=height, view="iso")]


def render_assembly(entry: dict, width: int, height: int) -> list:
    """One picture per view: the script's own views, else iso/front/right/top."""
    script = json.loads((ROOT / entry["script"]).read_text(encoding="utf-8"))
    name = Path(entry["script"]).stem
    views = [{"name": view} for view in VIEWS]  # the four standard pictures, always
    for extra in script.get("views", []):  # ... and what the script adds, or a standard one seen another way
        views = [view for view in views if view["name"] != extra["name"]] + [extra]
    names = [view["name"] for view in views]
    if len(set(names)) != len(names):
        raise sc.CadError(f"views of {entry['script']}", None, f"two views share a name: {names}")
    folder = RENDERS / entry["profile"] / name if entry.get("profile") else RENDERS / name
    values = _parameters(entry)
    pictures = []
    for view in views:
        kwargs: dict[str, Any] = {}
        if "view" in view:
            kwargs["view"] = view["view"]
        if "camera" in view:
            kwargs["camera"] = view["camera"]
        if "section" in view:
            kwargs["section"] = resolve(view["section"], values)
        elif view["name"] in STANDARD_VIEWS:  # a view named after a standard view is that view
            kwargs["view"] = view["name"]
        kwargs.setdefault("view", "iso")
        pictures.append(sc.snapshot(ROOT / entry["design"], folder / f"{view['name']}.png", width=width, height=height, **kwargs))
    return pictures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("what", nargs="?", default="all", help="all, parts, vendor or assemblies")
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=960)
    args = parser.parse_args(argv)
    kinds = KINDS if args.what == "all" else (args.what,)
    if any(kind not in KINDS for kind in kinds):
        print(f"render_check.py: unknown kind {args.what!r}; use all, parts, vendor or assemblies", file=sys.stderr)
        return 2
    if not REPORT.is_file():
        print(f"render_check.py: {REPORT.relative_to(ROOT)} is missing; run tools/cad_build.py first", file=sys.stderr)
        return 2
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    failed = 0
    for key, entry in sorted(report["designs"].items()):
        if entry["kind"] not in kinds:
            continue
        try:
            pictures = render_assembly(entry, args.width, args.height) if entry["kind"] == "assemblies" else render_part(entry, args.width, args.height)
        except sc.CadError as error:
            failed += 1
            print(f"FAILED  {key}: {error}", file=sys.stderr)
            continue
        for picture in pictures:
            print(f"{entry['kind']:10} {Path(picture['path']).relative_to(ROOT)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
