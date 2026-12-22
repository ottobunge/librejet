"""The command line: `python3 -m librejet print PAGE.pbm --profile ... --out job.lpw`.

The tool turns a page raster, or a PDF or PostScript file rendered to page
rasters (`render`, `render-print`), into the framed LPW-1 stream a printer
takes.  It writes no USB traffic: it stops at the bytes on the wire.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .job import build_job
from .machine import ProfileError, load_machine
from .raster import RasterError, load
from .render_cli import RENDER_COMMANDS, add_command as add_render_command
from .render_cli import main as render_main


def build_parser() -> argparse.ArgumentParser:
    """The command line of `python3 -m librejet`."""
    parser = argparse.ArgumentParser(
        prog="python3 -m librejet",
        description="Turn pages into an LPW-1 print job.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    add_render_command(commands)
    printer = commands.add_parser("print", help="write a print job")
    printer.add_argument(
        "page",
        type=Path,
        nargs="?",
        help="the page raster, a binary PBM (P4) or PGM (P5); not needed with --cmyk",
    )
    printer.add_argument(
        "--cmyk",
        nargs=4,
        type=Path,
        metavar=("C", "M", "Y", "K"),
        help="the four colour planes of the page, in that order",
    )
    printer.add_argument("--profile", default="librejet-a4-mono", help="the machine profile")
    printer.add_argument("--out", type=Path, help="where to write the framed stream")
    printer.add_argument(
        "--dry-run", action="store_true", help="print the frames instead of writing them"
    )
    printer.add_argument("--job-id", type=int, default=1, help="the number of the job")
    printer.add_argument(
        "--tray",
        type=int,
        default=1,
        help="the tray the sheet comes from: 0 leaves the choice to the printer",
    )
    printer.add_argument(
        "--side",
        choices=("front", "back"),
        default="front",
        help="the side of the sheet; the printer mirrors the back itself",
    )
    printer.add_argument(
        "--swath-rows", type=int, default=None, help="the rows in one swath (default: the head's)"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the command line; returns the exit status."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command in RENDER_COMMANDS:
        # The render commands parse and run their own arguments.
        return render_main(argv)
    try:
        return _print(args, parser)
    except (RasterError, ProfileError, ValueError, OSError) as error:
        print(f"librejet: {error}", file=sys.stderr)
        return 1


def _print(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    if args.cmyk:
        inks = ("C", "M", "Y", "K")
        files = args.cmyk
    else:
        if args.page is None:
            parser.error("a page is needed, unless --cmyk gives the four colour planes")
        inks = ("K",)
        files = (args.page,)
    planes = {ink: load(path) for ink, path in zip(inks, files)}

    machine = load_machine(args.profile)
    side = 1 if args.side == "back" else 0
    job = build_job(
        machine,
        planes,
        job_id=args.job_id,
        side=side,
        tray=args.tray,
        swath_rows=args.swath_rows,
    )
    if args.dry_run:
        for line in job.describe():
            print(line)
        return 0
    if not args.out:
        parser.error("--out is needed unless --dry-run is given")
    args.out.write_bytes(job.stream())
    return 0
