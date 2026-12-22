#!/usr/bin/env python3
"""Build every Solidcraft design in this repository, headless.

Source layout (command scripts: JSON {"commands": [...]}, one design each):

  cad/vendor/<id>.json             envelope of a bought part (cartridge, motor, bearing)
  cad/parts/<module>/<part>.json   one printed part per script
  cad/assemblies/<name>.json       an assembly of built designs

An assembly references built designs by the token "$BUILD", which this tool
replaces with the absolute build/designs directory:

  {"command": "component.insert_design",
   "params": {"path": "$BUILD/parts/head/carriage.json", "translate": [0, 0, 0]}}

The same script serves a mono machine and a CMYK one, so a design that reads
the profile is built into its own directory, build/designs/<profile>/, and one
that does not (a vendor envelope) into the shared build/designs/.  "$BUILD"
names the profile's build when there is one and the shared build otherwise.

A file kept in the repository, such as a vendor model, is reached with the
token "$ROOT", the repository root, in the same position:

  {"command": "file.insert_step",
   "params": {"path": "$ROOT/heads/hp45/upstream/Ytec3D/HP45.STEP", "flatten": true}}

A script takes its dimensions from the machine profile (profiles/, see
tools/profile.py) through "${dotted.key}" tokens, so the same script serves
every machine that keeps the standard:

  {"command": "parameters.add",
   "params": {"name": "PILOT", "expression": "${standards.nema17.pilot_diameter} mm"}}

The profile is the one named in profiles/default, or --profile NAME.  A token
that the profile does not define fails the script: a missing number must stop
the build, never build a guess.

Outputs (all ignored by git, rebuilt from source):

  build/designs/<kind>/<rel>.design.json       a saved design (what assemblies import); under
  build/designs/<profile>/<kind>/...           build/designs/<profile>/ when the script reads the profile
  build/step/..., build/stl/...                STEP and STL exports, the same rule
  build/cad-report.json                        an index of every design built so far, all profiles

Usage:

  tools/cad_build.py [all|vendor|parts|assemblies] [--only TEXT] [--list] [--report FILE] [--profile NAME]

Without --profile every machine profile under profiles/ is built in turn, so a
script that reads the profile is built once per machine and none of the
machines is left to go stale.  With --profile NAME only that machine is built.

The exit status is 1 when any script fails; each failure names its step.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import profile as profile_tool  # noqa: E402
import sc  # noqa: E402

# LP_REPO_ROOT lets the tests point the tool at a small temporary repository.
ROOT = Path(os.environ.get("LP_REPO_ROOT", Path(__file__).resolve().parent.parent))
BUILD = ROOT / "build"
DESIGNS = BUILD / "designs"
KINDS = ("vendor", "parts", "assemblies")
# The design directory of the script being built: build/designs/<profile> for a script that reads
# the machine profile, build/designs for one that does not.  The "$BUILD" token resolves against it.
OUT = DESIGNS


def reads_profile(commands: Any) -> bool:
    """True when a command list carries a "${...}" token: its design then depends on the machine profile."""
    return "${" in json.dumps(commands)


def output_dir(top: str, profile_name: str, dependent: bool) -> Path:
    """build/<top>/<profile> for a script that reads the profile, build/<top> for one that does not.

    Two machines that share a script must not overwrite each other's output: a mono and a CMYK
    carriage differ, while a vendor envelope is the same for every machine and is built once.
    """
    return BUILD / top / profile_name if dependent and profile_name != "none" else BUILD / top


def report_key(kind: str, script: Path, profile_name: str) -> str:
    """The key of a design in build/cad-report.json: its path under build/designs."""
    return (output_dir("designs", profile_name, reads_profile(sidecar(script)["commands"])) / design_rel(kind, script)).relative_to(DESIGNS).as_posix()
BUILD_TOKEN = "$BUILD"
ROOT_TOKEN = "$ROOT"


def scripts(kind: str) -> list[Path]:
    folder = ROOT / "cad" / kind
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.rglob("*.json") if p.is_file())


def rel(path: Path) -> str:
    return path.resolve().relative_to(ROOT).as_posix()


def design_rel(kind: str, script: Path) -> str:
    stem = script.relative_to(ROOT / "cad" / kind).with_suffix("").as_posix()
    return f"{kind}/{stem}.design.json"


PROFILE_TOKEN = re.compile(r"\$\{([A-Za-z0-9_][A-Za-z0-9_.\-\[\]]*)\}")  # a dotted path; a list is reached as name[2]


def all_profiles(selected: str | None = None) -> list[tuple[str, dict]]:
    """Every machine profile a run builds for: (name, merged document) for each.

    Without a name every profile under profiles/ is listed, so a script that reads the profile is built once per
    machine; with one, only that machine.  "x", "profiles/x" and "profiles/x.yaml" all name the machine x: the name
    also names its build directory.  (none, {}) when the repository has no profiles.
    """
    if not (ROOT / "profiles").is_dir():
        return [("none", {})]
    if selected:
        name = Path(selected).name.removesuffix(".yaml")
        return [(name, profile_tool.load(name))]
    names = profile_tool.names()
    if not names:
        return [("none", {})]
    return [(name, profile_tool.load(name)) for name in names]


def build_plan(todo: list[tuple[str, Path]], profiles: list[tuple[str, dict]]) -> list[tuple[str, str, Path]]:
    """(profile, kind, script) for every build one run needs, in build order.

    Each machine profile gets its own build of every script that reads the profile; a script that does not is
    built once, with the first profile, because its design is the same for every machine.
    """
    plan: list[tuple[str, str, Path]] = []
    shared: set[Path] = set()
    for profile_name, _ in profiles:
        for kind, script in todo:
            if reads_profile(sidecar(script)["commands"]):
                plan.append((profile_name, kind, script))
            elif script not in shared:
                shared.add(script)
                plan.append((profile_name, kind, script))
    return plan


def lookup(values: dict, dotted: str):
    """The value at a dotted path; a list is indexed in square brackets, as in heads.inks[0]."""
    node: object = values
    for part in dotted.split("."):
        name, index = _PART.fullmatch(part).groups()
        if not isinstance(node, dict) or name not in node:
            raise KeyError(dotted)
        node = node[name]
        if index is not None:
            if not isinstance(node, list) or not 0 <= int(index) < len(node):
                raise KeyError(dotted)
            node = node[int(index)]
    return node


_PART = re.compile(r"([^.\[\]]+)(?:\[(\d+)\])?")


def _text(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return repr(value)
    return str(value)


def expand(node: Any, values: dict, label: str = "script") -> Any:
    """Replace every "${dotted.key}" in a command script with its value from the machine profile."""
    if isinstance(node, str):
        if "${" not in node:
            return node

        def replace(match: re.Match) -> str:
            key = match.group(1)
            try:
                value = lookup(values, key)
            except KeyError:
                raise sc.CadError(f"{label}: ${{{key}}}", None, f"the machine profile does not define {key!r}") from None
            if isinstance(value, (dict, list)):
                raise sc.CadError(f"{label}: ${{{key}}}", None, f"{key!r} is a {type(value).__name__}, not a value")
            return _text(value)

        return PROFILE_TOKEN.sub(replace, node)
    if isinstance(node, list):
        return [expand(item, values, label) for item in node]
    if isinstance(node, dict):
        return {key: expand(value, values, label) for key, value in node.items()}
    return node


def unroll(item: dict, values: dict | None, label: str) -> list:
    """Expand {"repeat": {"count": n, "var": "i", "commands": [...]}} into n copies of its commands.

    The count is a whole number or a ${profile} token that gives one.  In each copy every string
    that contains ${i} (the var's name, "i" by default) gets the copy's index, 0 first, so one
    assembly script serves every head count the profiles ask for.
    """
    spec = item["repeat"]
    if not isinstance(spec, dict) or "count" not in spec or "commands" not in spec:
        raise sc.CadError(f"{label}: repeat", None, "a repeat needs a count and commands")
    count = spec["count"]
    if isinstance(count, str):
        if values is None:
            return [item]
        count = expand(count, values, label)
    try:
        copies = int(str(count).strip())
    except ValueError:
        raise sc.CadError(f"{label}: repeat.count", None, f"{count!r} is not a whole number") from None
    if copies < 0:
        raise sc.CadError(f"{label}: repeat.count", None, "a repeat cannot go a negative number of times")
    var = spec.get("var", "i")
    out: list = []
    for index in range(copies):
        out.extend(replace_var(command, var, index) for command in spec["commands"])
    return out


def replace_var(node: Any, var: str, value: int) -> Any:
    """Put a repeat copy's index where its var's token is, in every string."""
    token = "${" + var + "}"
    if isinstance(node, str):
        return node.replace(token, str(value))
    if isinstance(node, list):
        return [replace_var(item, var, value) for item in node]
    if isinstance(node, dict):
        return {key: replace_var(item, var, value) for key, item in node.items()}
    return node


def substitute(
    node: Any, values: dict | None = None, label: str = "script", found: list[Path] | None = None
) -> Any:
    """Replace the $BUILD and $ROOT tokens at the start of any string in a command script, then the ${profile} tokens.

    A "$BUILD" names a design built earlier; the path chosen is appended to `found` when one is passed,
    so the build can check that every referenced design exists before the kernel is run.
    """
    if isinstance(node, str):
        if node.startswith(BUILD_TOKEN + "/"):
            rest = node[len(BUILD_TOKEN) + 1 :]
            mine, shared = OUT / rest, DESIGNS / rest  # a profile's build shadows a shared build of the same path
            if values is not None and not mine.exists() and shared.exists():
                mine = shared
            if found is not None:
                found.append(mine)
            return str(mine)
        if node.startswith(ROOT_TOKEN + "/"):
            node = str(ROOT) + node[len(ROOT_TOKEN) :]
        return expand(node, values, label) if values is not None else node
    if isinstance(node, list):
        out: list = []
        for item in node:
            if isinstance(item, dict) and values is not None and set(item) == {"repeat"}:
                out.extend(substitute(unroll(item, values, label), values, label, found))  # the copies lie flat in their parent's place
            else:
                out.append(substitute(item, values, label, found))
        return out
    if isinstance(node, dict):
        return {key: substitute(value, values, label, found) for key, value in node.items()}
    return node


def read_checks(commands: list, results: dict, allowed: list) -> dict:
    """What a script asked the kernel to report, kept with the design: the parameters' values
    (from parameters.list) and the touching pairs of bodies (from inspect.interference).

    `allowed` lists pairs that may touch, by body name without the " (2)" a copy carries;
    a vendor model's own bodies touching is not an assembly error.  A script may inspect one
    design in several poses; the pairs are collected over all of them and each carries the
    number of the inspection that found it, counted from the first.
    """
    checks: dict = {"parameters": None, "interference": None, "aligned": True}
    entries = [entry for entry in results.get("results", [])]
    if len(entries) != len(commands):
        checks["aligned"] = False  # the replies do not line up with the commands one to one: nothing can be attributed
        return checks
    permitted = {tuple(sorted(pair)) for pair in allowed}
    found: dict = {"count": 0, "inspections": 0, "budget_exceeded": False, "pairs": []}
    for command, entry in zip(commands, entries):
        if not isinstance(entry, dict):
            continue
        name = command.get("command", "")
        if name == "parameters.list":
            checks["parameters"] = {p["name"]: [p.get("value"), p.get("unit")] for p in entry.get("parameters", [])}
        elif name == "inspect.interference":
            # A script may inspect one design in several poses (a moved carriage, a let-down
            # carrier...). Every pair that is not allowed is kept, with the number of the
            # inspection that found it, counted from the first, so the failure names the pose.
            found["inspections"] += 1
            found["budget_exceeded"] = found["budget_exceeded"] or bool(entry.get("budget_exceeded"))
            for hit in entry.get("interferences", []):
                bare = tuple(sorted(re.sub(r" \(\d+\)$", "", hit[side]) for side in ("a", "b")))
                if bare in permitted:
                    continue
                found["pairs"].append({"check": found["inspections"], "a": hit["a"], "b": hit["b"], "volume_mm3": round(hit["volume_mm3"], 3), "bbox": hit["bbox"]})
    if found["inspections"]:
        found["count"] = len(found["pairs"])
        checks["interference"] = found
    return checks


def sidecar(script: Path) -> dict:
    """Everything in a script file except the command list (title, views, notes...)."""
    doc = json.loads(script.read_text(encoding="utf-8"))
    if isinstance(doc, list):
        return {"commands": doc}
    return doc


def build_one(kind: str, script: Path, report: dict, values: dict, profile_name: str) -> None:
    global OUT
    key = design_rel(kind, script)
    started = time.time()
    doc = sidecar(script)
    dependent = reads_profile(doc["commands"])
    OUT = output_dir("designs", profile_name, dependent)
    referenced: list[Path] = []
    commands = substitute(doc["commands"], values, rel(script), referenced)
    for path in referenced:  # an assembly names designs built earlier: build those first
        if not path.exists():
            raise sc.CadError(f"{rel(script)}", None, f"not built: {rel(path)}; build the designs it references first")
    design = OUT / key
    step = output_dir("step", profile_name, dependent) / f"{key.removeprefix(f'{kind}/').replace('.design.json', '')}.step"
    outs = [step]
    stl = None
    if kind == "parts":
        stl = output_dir("stl", profile_name, dependent) / script.relative_to(ROOT / "cad").with_suffix(".stl")
        outs.append(stl)
    for path in [design, *outs]:
        path.parent.mkdir(parents=True, exist_ok=True)
    results = sc.run(commands, label=rel(script), save=design, outs=outs)
    if os.environ.get("CAD_BUILD_DEBUG_RESULTS"):
        Path(os.environ["CAD_BUILD_DEBUG_RESULTS"]).write_text(json.dumps(results, indent=1), encoding="utf-8")
    measured = sc.eval_design(design)
    bodies = measured.get("bodies", [])
    xs = [b["bbox"]["min"][0] for b in bodies] + [b["bbox"]["max"][0] for b in bodies]
    ys = [b["bbox"]["min"][1] for b in bodies] + [b["bbox"]["max"][1] for b in bodies]
    zs = [b["bbox"]["min"][2] for b in bodies] + [b["bbox"]["max"][2] for b in bodies]
    warnings = sorted({str(w) for entry in results.get("results", []) if isinstance(entry, dict) for w in entry.get("warnings", [])})
    checks = read_checks(commands, results, doc.get("interference_allowed", []))
    key = design.relative_to(DESIGNS).as_posix()  # under the profile's directory when the design depends on it
    report["designs"][key] = {
        "kind": kind,
        "checks": checks,
        "script": rel(script),
        "profile": profile_name if dependent else None,
        "design": rel(design),
        "step": rel(step),
        "stl": rel(stl) if stl else None,
        "title": doc.get("title", script.stem),
        "part_number": doc.get("part_number"),
        "body_count": measured.get("body_count", len(bodies)),
        "bodies": [b["name"] for b in bodies],
        "closed": all(b.get("closed") for b in bodies),
        "bbox": {"min": [min(xs), min(ys), min(zs)], "max": [max(xs), max(ys), max(zs)]},
        "size_mm": [max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)],
        "volume_cm3": round(measured["total"]["volume_mm3"] / 1000.0, 3),
        "mass_g": round(measured["total"]["mass_g"], 2),
        "warnings": warnings,
        "seconds": round(time.time() - started, 2),
    }
    clash = checks["interference"]
    if clash and (clash["count"] or clash["budget_exceeded"]):
        first = clash["pairs"][0] if clash["pairs"] else None
        raise sc.CadError(
            f"{rel(script)}: inspect.interference",
            None,
            f"{clash['count']} pairs of bodies touch"
            + (f" over {clash.get('inspections', 1)} inspections" if clash.get("inspections", 1) > 1 else "")
            + (f", first {first['a']} and {first['b']} ({first['volume_mm3']} mm3)" if first else "")
            + (f" in inspection {first['check']}" if first and "check" in first else "")
            + ("; the check ran out of budget" if clash["budget_exceeded"] else ""),
        )
    print(f"ok   {key}  {report['designs'][key]['size_mm']} mm  {report['designs'][key]['mass_g']} g")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("what", nargs="?", default="all", choices=["all", *KINDS])
    parser.add_argument("--only", default="", help="build scripts whose path contains this text")
    parser.add_argument("--list", action="store_true", help="list what would be built and exit")
    parser.add_argument("--profile", default=None, help="machine profile for ${...} tokens (default: profiles/default)")
    parser.add_argument("--report", default=str(BUILD / "cad-report.json"))
    args = parser.parse_args()
    kinds = KINDS if args.what == "all" else [args.what]
    todo = [(kind, s) for kind in kinds for s in scripts(kind) if args.only in rel(s)]
    profiles = all_profiles(args.profile)
    plan = build_plan(todo, profiles)
    if args.list:
        for profile_name, kind, script in plan:
            print(f"{profile_name:20} {kind:10} {rel(script)}")
        return 0
    values_by_name = dict(profiles)
    report_path = Path(args.report)
    # The report is one index of everything built so far: this run replaces the entries of the
    # scripts it builds, and entries whose script has been deleted or renamed are dropped.
    previous: dict = {}
    if report_path.exists():
        try:
            previous = json.loads(report_path.read_text(encoding="utf-8"))
        except ValueError:
            previous = {}
        previous = previous.get("designs", {}) if previous.get("tool") == sc.find_cli() else {}
    todo_keys = [report_key(kind, script, profile_name) for profile_name, kind, script in plan]
    kept = {
        key: entry
        for key, entry in previous.items()
        if key not in todo_keys and (ROOT / entry["script"]).exists() and (ROOT / entry["design"]).exists()
    }
    report: dict = {"tool": sc.find_cli(), "version": sc.version(), "designs": kept, "errors": []}
    failures = 0
    for (profile_name, kind, script), key in zip(plan, todo_keys):
        try:
            build_one(kind, script, report, values_by_name[profile_name], profile_name)
        except sc.CadError as error:
            failures += 1
            report["errors"].append({"script": rel(script), "error": str(error)})
            print(f"FAIL {rel(script)}\n     {error}", file=sys.stderr)
    report["failures"] = failures
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(f"{len(report['designs'])} designs in {report_path}, {failures} failed this run")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
