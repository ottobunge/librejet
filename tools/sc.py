"""Helpers for driving solidcraft-cli headlessly.  Standard library only.

The command line contract used here (solidcraft-cli 0.58.0):

  run - --save D.design.json --out X.step --out X.stl --results --json-out R.json
      reads a command script as JSON from stdin, saves the design and exports
      files by extension; on a failed step nothing is written and the results
      document is {results: [...], error: {step, command, error}}.
  eval D.design.json --quiet --json-out E.json
      measures bodies: bounding boxes, volume, mass.
  snapshot D.design.json --out P.png --width W --height H --view NAME
      renders one picture (also --camera JSON, --section AXIS=N[,flip], --transparent).
      --section takes a number, never a parameter of the design.
      --body NAME:opacity=0.3 is accepted but draws nothing at all in this build
      (checked on eight pictures), so it is not used; a cut-away is a --section.
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path
from typing import Any, Iterable, Sequence

_CANDIDATES = (
    "/nix/store/*-solidcraft-*/bin/solidcraft-cli",
    "/nix/store/*-solidcraft-*/usr/bin/solidcraft-cli",
)


class CadError(RuntimeError):
    """A Solidcraft run that failed.  `results` is the document `--results` wrote."""

    def __init__(self, label: str, results: Any, stderr: str) -> None:
        self.label = label
        self.results = results
        self.stderr = stderr
        error = results.get("error") if isinstance(results, dict) else None
        if error:
            where = f"step {error.get('step')} ({error.get('command')})"
            detail = error.get("error")
            if not isinstance(detail, str):
                detail = json.dumps(detail, ensure_ascii=False)
            message = f"{label}: {where} failed: {detail}"
        elif results is not None:
            message = f"{label}: solidcraft-cli exited with an error: {stderr.strip()[-800:]}"
        else:  # the kernel did not report a step failure: the message is the tool's own (a missing build, a bad token)
            message = f"{label}: {stderr.strip()[-800:]}"
        super().__init__(message)


def find_cli() -> str:
    """Locate solidcraft-cli: $SOLIDCRAFT_CLI, then PATH, then the Nix store."""
    env = os.environ.get("SOLIDCRAFT_CLI")
    if env:
        return env
    found = shutil.which("solidcraft-cli")
    if found:
        return found
    hits: list[str] = []
    for pattern in _CANDIDATES:
        hits += glob.glob(pattern)
    if not hits:
        raise RuntimeError(
            "solidcraft-cli not found: run inside `nix develop`, put it on PATH, "
            "or set SOLIDCRAFT_CLI to its path"
        )
    return max(hits, key=os.path.getmtime)


def version() -> str:
    proc = subprocess.run([find_cli(), "--version"], capture_output=True, text=True)
    return proc.stdout.strip()


def _invoke(args: Sequence[str], stdin: bytes | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ, "SOLIDCRAFT_NO_DESKTOP_INTEGRATION": "1"}
    return subprocess.run([find_cli(), *args], input=stdin, capture_output=True, env=env)


def _json_out(args: list[str], stdin: bytes | None = None) -> tuple[subprocess.CompletedProcess, Any]:
    """Run with --json-out through a temporary file and return (process, parsed document)."""
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as handle:
        name = handle.name
    try:
        proc = _invoke([*args, "--json-out", name], stdin=stdin)
        doc: Any = None
        try:
            doc = json.loads(Path(name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = None
        return proc, doc
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass


def run(
    commands: Any,
    *,
    label: str = "script",
    save: Path | str | None = None,
    outs: Iterable[Path | str] = (),
    params: dict[str, str] | None = None,
) -> dict:
    """Run a command script (a list of commands or a dict with a "commands" key).

    Returns the `--results` document on success and raises CadError otherwise.
    Paths given here are made absolute: the script is read from stdin, so no
    path depends on the working directory.
    """
    script = commands if isinstance(commands, dict) else {"commands": list(commands)}
    args = ["run", "-", "--quiet", "--results"]
    for out in outs:
        args += ["--out", str(Path(out).resolve())]
    if save is not None:
        args += ["--save", str(Path(save).resolve())]
    for name, value in (params or {}).items():
        args += ["--param", f"{name}={value}"]
    proc, results = _json_out(args, stdin=json.dumps(script).encode("utf-8"))
    failed = proc.returncode != 0 or (isinstance(results, dict) and results.get("error"))
    if failed:
        raise CadError(label, results, proc.stderr.decode("utf-8", "replace"))
    if isinstance(results, list):  # a script that produced no --results document
        results = {"results": results}
    return results or {}


def eval_design(design: Path | str, params: dict[str, str] | None = None) -> dict:
    """Measure a design: {bodies: [{name, bbox, volume_mm3, mass_g, closed, ...}], total: {...}}."""
    args = ["eval", str(Path(design).resolve()), "--quiet"]
    for name, value in (params or {}).items():
        args += ["--param", f"{name}={value}"]
    proc, doc = _json_out(args)
    if proc.returncode != 0 or not isinstance(doc, dict):
        raise CadError(f"eval {design}", doc, proc.stderr.decode("utf-8", "replace"))
    return doc


def flat_picture(path: Path | str) -> bool:
    """True when every row of an 8-bit PNG is the same, so the renderer drew nothing."""
    data = Path(path).read_bytes()
    width = height = channels = depth = 0
    stream = bytearray()
    pos = 8
    while pos + 12 <= len(data):
        size, kind = struct.unpack(">I4s", data[pos : pos + 8])
        body = data[pos + 8 : pos + 8 + size]
        if kind == b"IHDR":
            width, height, depth, colour = struct.unpack(">IIBB", body[:10])
            channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(colour, 0)
        elif kind == b"IDAT":
            stream += body
        pos += 12 + size
    stride = 1 + width * channels
    if depth != 8 or not channels or width <= 0 or height <= 0:
        return False
    try:
        rows = zlib.decompress(bytes(stream))
    except zlib.error:
        return False
    if len(rows) != stride * height:
        return False
    return len({rows[start : start + stride][1:] for start in range(0, len(rows), stride)}) == 1


def snapshot(
    design: Path | str,
    out: Path | str,
    *,
    width: int = 1280,
    height: int = 960,
    view: str | None = "iso",
    camera: dict | None = None,
    section: str | None = None,
    transparent: bool = False,
) -> dict:
    """Render one picture of a design; a picture with nothing in it is an error, not a picture."""
    out = Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    args = ["snapshot", str(Path(design).resolve()), "--out", str(out), "--width", str(width), "--height", str(height)]
    if camera is not None:
        args += ["--camera", json.dumps(camera)]
    elif view:
        args += ["--view", view]
    args += ["--no-grid", "--no-axes"]
    if transparent:
        args += ["--transparent"]
    if section:
        args += ["--section", section]
    proc = _invoke(args)
    if proc.returncode != 0 or not out.exists():
        raise CadError(f"snapshot {design} -> {out.name}", None, proc.stderr.decode("utf-8", "replace"))
    if flat_picture(out):
        raise CadError(f"snapshot {design} -> {out.name}", None, "the picture is one flat colour: nothing was drawn")
    info: dict = {"path": str(out), "width": width, "height": height, "bytes": out.stat().st_size}
    if camera is not None:
        info["camera"] = camera
    elif view:
        info["view"] = view
    if section:
        info["section"] = section
    return info
