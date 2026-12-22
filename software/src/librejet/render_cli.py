"""The `render` and `render-print` commands.

`render` writes the pages of a PDF or PostScript file: the mono page as a
binary PBM, or the four colour planes of the page when `--cmyk` is given.

`render-print` renders such a file, separates it into the inks of the
machine, shifts the planes into registration and writes the LPW-1 job the
printer takes.

Both commands are added to the command line of `librejet` with
`add_command`; the tests run them through `main`.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .job import build_job
from .machine import ProfileError, load_machine
from .raster import RasterError
from .render import RenderError, check_page_size, render_pages, separate_pages, shift

#: The inks a registration can name.
INKS = ("C", "M", "Y", "K")

#: The commands this module adds, by the name the parser gives them.
RENDER_COMMANDS = ("render", "render-print")


def build_parser() -> argparse.ArgumentParser:
    """The command line of the render commands on their own."""
    parser = argparse.ArgumentParser(
        prog="librejet render",
        description="Render the pages of a PDF or PostScript file.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    add_command(commands)
    return parser


def add_command(subparsers: argparse._SubParsersAction) -> None:
    """Add the `render` and `render-print` commands to a command line.

    The coordinator calls this from `librejet.cli` with the subparsers of
    its own parser.
    """
    render = subparsers.add_parser("render", help="write the pages of a PDF or PostScript file")
    render.add_argument("file", type=Path, help="the PDF or PostScript file")
    render.add_argument(
        "--out-dir", type=Path, required=True, help="where to write the pages"
    )
    render.add_argument("--dpi", type=int, default=600, help="the resolution of the pages")
    render.add_argument(
        "--cmyk",
        action="store_true",
        help="write the four colour planes of every page instead of one mono page",
    )
    render.add_argument(
        "--no-black-generation",
        action="store_true",
        help="build the neutral colours of the page from all four inks",
    )

    printing = subparsers.add_parser(
        "render-print", help="render a file and write the print job"
    )
    printing.add_argument("file", type=Path, help="the PDF or PostScript file")
    printing.add_argument("--profile", default="librejet-a4-mono", help="the machine profile")
    printing.add_argument("--out", type=Path, help="where to write the framed stream")
    printing.add_argument(
        "--dry-run", action="store_true", help="print the frames instead of writing them"
    )
    printing.add_argument(
        "--registration",
        type=_registration,
        default=None,
        metavar="C=+2,M=-1",
        help=(
            "the shift of every plane in pixels at the print resolution, "
            "like C=+2,M=-1; a plane may also be given as C=+2 -1"
        ),
    )
    printing.add_argument("--job-id", type=int, default=1, help="the number of the job")
    printing.add_argument(
        "--tray",
        type=int,
        default=1,
        help="the tray the sheet comes from: 0 leaves the choice to the printer",
    )
    printing.add_argument(
        "--side",
        choices=("front", "back"),
        default="front",
        help="the side of the sheet; the printer mirrors the back itself",
    )
    printing.add_argument(
        "--swath-rows", type=int, default=None, help="the rows in one swath (default: the head's)"
    )
    printing.add_argument(
        "--no-black-generation",
        action="store_true",
        help="build the neutral colours of the page from all four inks",
    )


def _registration(text: str) -> dict[str, tuple[int, int]]:
    """Parse a registration: `C=+2,M=-1,Y=0,K=0`.

    Every ink may be given a shift in pixels, to the right and down; an ink
    that is not named is not shifted.
    """
    shifts: dict[str, tuple[int, int]] = {}
    for item in text.split(","):
        item = item.strip()
        if not item:
            continue
        name, separator, value = item.partition("=")
        if not separator:
            raise argparse.ArgumentTypeError(
                f"{item!r} is not an ink and a shift, like C=+2"
            )
        ink = name.strip().upper()
        if ink not in INKS:
            raise argparse.ArgumentTypeError(f"{ink!r} is not one of the inks {', '.join(INKS)}")
        numbers = value.split()
        if len(numbers) == 1:
            moves = (int(numbers[0]), 0)
        elif len(numbers) == 2:
            moves = (int(numbers[0]), int(numbers[1]))
        else:
            raise argparse.ArgumentTypeError(
                f"{item!r} holds {len(numbers)} numbers, a shift is one or two"
            )
        shifts[ink] = moves
    return shifts


def main(argv: list[str] | None = None) -> int:
    """Run the render commands; returns the exit status."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "render":
            return _render(args)
        return _render_print(args, parser)
    except (RenderError, RasterError, ProfileError, ValueError, OSError) as error:
        print(f"librejet: {error}", file=sys.stderr)
        return 1


def _render(args: argparse.Namespace) -> int:
    """Write the pages of a file."""
    args.out_dir.mkdir(parents=True, exist_ok=True)
    if args.cmyk:
        print(_black_generation_line(not args.no_black_generation))
        separate_pages(
            args.file,
            args.dpi,
            args.out_dir,
            black_generation=not args.no_black_generation,
        )
    else:
        render_pages(args.file, args.dpi, args.out_dir)
    return 0


def _render_print(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """Render a file and write the print job of its pages."""
    machine = load_machine(args.profile)
    shifts = args.registration if args.registration is not None else {}
    print(_registration_line(shifts))

    if len(machine.inks) > 1:
        print(_black_generation_line(not args.no_black_generation))
        pages = separate_pages(
            args.file,
            machine.dpi[0],
            black_generation=not args.no_black_generation,
        )
    else:
        pages = [{"K": page} for page in render_pages(args.file, machine.dpi[0])]
    if not pages:
        raise RenderError(f"{args.file}: the file has no page")

    side = 1 if args.side == "back" else 0
    frames: list[bytes] = []
    described: list[str] = []
    for number, planes in enumerate(pages, start=1):
        placed = {
            ink: shift(plane, *shifts.get(ink, (0, 0))) for ink, plane in planes.items()
        }
        first = next(iter(placed.values()))
        check_page_size(machine, first, machine.dpi[0])
        job = build_job(
            machine,
            placed,
            job_id=args.job_id,
            page_no=number,
            side=side,
            tray=args.tray,
            swath_rows=args.swath_rows,
        )
        frames.extend(job.frames)
        described.extend(job.describe())
    if args.dry_run:
        for line in described:
            print(line)
        return 0
    if not args.out:
        parser.error("--out is needed unless --dry-run is given")
    args.out.write_bytes(b"".join(frames))
    return 0


def _registration_line(shifts: dict[str, tuple[int, int]]) -> str:
    """The line that says how every plane is shifted."""
    given = " ".join(
        f"{ink}={shifts.get(ink, (0, 0))[0]},{shifts.get(ink, (0, 0))[1]}" for ink in INKS
    )
    if shifts:
        return f"registration: {given}"
    return (
        f"registration: {given} "
        "(no --registration given, so no plane is shifted; the head spacing "
        "in profiles/ is an assumption)"
    )


def _black_generation_line(on: bool) -> str:
    """The line that says which way the page was separated."""
    if on:
        return (
            "black generation: on "
            "(the neutral colours of the page are given to the black ink alone)"
        )
    return (
        "black generation: off "
        "(the neutral colours of the page are built from all four inks)"
    )


if __name__ == "__main__":
    sys.exit(main())
