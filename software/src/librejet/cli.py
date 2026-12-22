"""The command line: `python3 -m librejet print PAGE.pbm --profile ... --out job.lpw`.

The tool turns a page raster, or a PDF or PostScript file rendered to page
rasters (`render`, `render-print`), into the framed LPW-1 stream a printer
takes.  It writes no USB traffic: it stops at the bytes on the wire, and the
`send`, `status` and `queue` commands are what put those bytes on it.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from .job import build_job
from .lpw1 import lpw1
from .machine import ProfileError, load_machine
from .queue import Queue, QueueError
from .raster import RasterError, load
from .render_cli import RENDER_COMMANDS, add_command as add_render_command
from .render_cli import main as render_main
from .session import Session, SessionError, read_job
from .transport import Link, LinkError, ProcessLink, SerialLink


def build_parser() -> argparse.ArgumentParser:
    """The command line of `python3 -m librejet`."""
    parser = argparse.ArgumentParser(
        prog="python3 -m librejet",
        description="Turn pages into an LPW-1 print job, and send it to a printer.",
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

    link_options = argparse.ArgumentParser(add_help=False)
    link_options.add_argument("--port", help="the serial device the printer is on")
    link_options.add_argument(
        "--program", help="the program that speaks the protocol, the firmware simulator"
    )
    link_options.add_argument(
        "--timeout", type=float, default=10.0, help="how long to wait for the printer, in seconds"
    )

    send = commands.add_parser("send", help="send one job to a printer", parents=[link_options])
    send.add_argument("job", type=Path, help="the framed job to send")
    send.add_argument("--profile", default="librejet-a4-mono", help="the machine profile")

    status = commands.add_parser("status", help="ask a printer what it is", parents=[link_options])

    queue = commands.add_parser("queue", help="the print queue")
    queue.add_argument("--dir", dest="queue_dir", type=Path, default=None, help="the queue's directory")
    queue_commands = queue.add_subparsers(dest="queue_command", required=True)

    queue_add = queue_commands.add_parser("add", help="put a job in the queue")
    queue_add.add_argument("job", type=Path, help="the framed job to queue")
    queue_add.add_argument("--profile", default="librejet-a4-mono", help="the machine profile")
    queue_add.add_argument("--dir", type=Path, default=None, help="the queue's directory")

    queue_list = queue_commands.add_parser("list", help="the jobs of the queue")
    queue_list.add_argument("--dir", type=Path, default=None, help="the queue's directory")

    queue_run = queue_commands.add_parser(
        "run", help="serve the queue", parents=[link_options]
    )
    queue_run.add_argument("--dir", type=Path, default=None, help="the queue's directory")
    queue_run.add_argument(
        "--forever", action="store_true", help="keep serving, and wait for new jobs"
    )
    queue_run.add_argument(
        "--poll", type=float, default=0.5, help="how often the queue looks for a new job, in seconds"
    )

    queue_cancel = queue_commands.add_parser("cancel", help="cancel a job of the queue")
    queue_cancel.add_argument("id", type=int, help="the number of the job")
    queue_cancel.add_argument("--dir", type=Path, default=None, help="the queue's directory")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the command line; returns the exit status."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command in RENDER_COMMANDS:
        # The render commands parse and run their own arguments.
        return render_main(argv)
    try:
        if args.command == "print":
            return _print(args, parser)
        if args.command == "send":
            return _send(args)
        if args.command == "status":
            return _status(args)
        if args.command == "queue":
            return _queue(args, parser)
    except (
        RasterError,
        ProfileError,
        QueueError,
        SessionError,
        LinkError,
        ValueError,
        OSError,
    ) as error:
        print(f"librejet: {error}", file=sys.stderr)
        return 1
    parser.error(f"unknown command {args.command}")
    return 2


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


# -- reaching the printer ----------------------------------------------------


def open_link(args: argparse.Namespace) -> Link:
    """The link the printer is reached over.

    A `--port` names a serial device, a `--program` names the program that
    speaks the protocol, which is the firmware simulator.  The link waits for
    the printer as long as `--timeout` says, so that a printer that stops
    reading cannot hold the host for ever.
    """
    timeout = getattr(args, "timeout", 1.0)
    if getattr(args, "program", None):
        return ProcessLink(args.program, timeout=timeout)
    port = getattr(args, "port", None)
    if not port:
        raise LinkError("a --port or a --program is needed to reach the printer")
    return SerialLink(port, timeout=timeout)


def _close(link: Link) -> None:
    closer = getattr(link, "close", None)
    if closer is not None:
        closer()


def _check_profile(plan, machine) -> None:
    """Refuse a job the machine of the profile cannot print."""
    for page in plan.pages:
        if (page["width_px"], page["height_px"]) != (
            machine.page_width_px,
            machine.page_height_px,
        ):
            raise ValueError(
                f"the job prints {page['width_px']}x{page['height_px']}, "
                f"{machine.name} prints {machine.page_width_px}x{machine.page_height_px}"
            )
        inks = lpw1.PLANE_SETS.get(page["plane_set"])
        if inks is None:
            raise ValueError(f"the job uses the unknown plane set {page['plane_set']}")
        if machine.plane_set(inks) != page["plane_set"]:
            raise ValueError(f"{machine.name} cannot print the planes {list(inks)}")
        tray = page["tray"]
        if tray != 0 and tray not in machine.trays:
            raise ValueError(
                f"{machine.name} takes the trays {list(machine.trays)}, and 0 to leave "
                f"the choice to the printer, not {tray}"
            )
    for swath in plan.swaths:
        if swath["rows"] > machine.swath_rows:
            raise ValueError(
                f"the job has a swath of {swath['rows']} rows, {machine.name} fires "
                f"{machine.swath_rows} rows in a pass"
            )


def _send(args: argparse.Namespace) -> int:
    try:
        data = args.job.read_bytes()
    except OSError as error:
        raise ValueError(f"{args.job}: {error}") from error
    plan = read_job(data)
    machine = load_machine(args.profile)
    _check_profile(plan, machine)

    link = open_link(args)
    try:
        session = Session(link, timeout=args.timeout)
        result = session.run(plan)
    finally:
        _close(link)
    print(f"the job {result.job_id} is {result.state}")
    for error in result.errors:
        print(f"the job {result.job_id} reported {error['code']}: {error['message']}")
    for warning in result.warnings:
        print(f"the job {result.job_id}: {warning}")
    return 0


def _status(args: argparse.Namespace) -> int:
    link = open_link(args)
    try:
        session = Session(link, timeout=args.timeout)
        capabilities = session.handshake()
        state = session.read_state(min(args.timeout, 1.0))
    finally:
        _close(link)
    _print_capabilities(capabilities, state)
    return 0


def _print_capabilities(capabilities: dict, state: dict | None) -> None:
    """What the printer says about itself."""
    firmware = capabilities.get("firmware") or {}
    page = capabilities.get("page") or {}
    swath = capabilities.get("swath") or {}
    trays = ", ".join(str(tray.get("id")) for tray in capabilities.get("trays") or [])
    colours = " / ".join(" ".join(str(ink) for ink in entry) for entry in capabilities.get("colors") or [])
    print(
        f"model {capabilities.get('model')}, serial {capabilities.get('serial')}, "
        f"firmware {firmware.get('name', '?')} {firmware.get('version', '?')}"
    )
    print(f"page {page.get('width_px')}x{page.get('height_px')} px, swath {swath.get('rows')} rows")
    print(f"planes {' '.join(str(plane) for plane in capabilities.get('planes') or [])}")
    print(f"colours {colours}")
    print(f"trays {trays}")
    if state is not None:
        name = lpw1.STATE_NAMES.get(state.get("state"), str(state.get("state")))
        print(f"state {name}")


# -- the queue ---------------------------------------------------------------


def _queue_dir() -> Path:
    """Where the queue keeps its jobs when no directory is named."""
    base = os.environ.get("XDG_STATE_HOME")
    if base:
        return Path(base) / "librejet" / "queue"
    return Path.home() / ".local" / "state" / "librejet" / "queue"


def _queue(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    args.dir = args.dir or args.queue_dir or _queue_dir()
    if args.queue_command == "add":
        return _queue_add(args)
    if args.queue_command == "list":
        return _queue_list(args)
    if args.queue_command == "run":
        return _queue_run(args)
    if args.queue_command == "cancel":
        return _queue_cancel(args)
    parser.error(f"unknown queue command {args.queue_command}")
    return 2


def _queue_add(args: argparse.Namespace) -> int:
    try:
        data = args.job.read_bytes()
    except OSError as error:
        raise ValueError(f"{args.job}: {error}") from error
    plan = read_job(data)
    machine = load_machine(args.profile)
    _check_profile(plan, machine)
    queue = Queue(args.dir)
    record = queue.add(args.job, args.profile)
    print(f"the job {record.id} waits in {queue.directory}")
    return 0


def _queue_list(args: argparse.Namespace) -> int:
    queue = Queue(args.dir)
    records = queue.records()
    if not records:
        print(f"the queue in {queue.directory} is empty")
        return 0
    for record in records:
        print(record.describe())
    return 0


def _queue_cancel(args: argparse.Namespace) -> int:
    queue = Queue(args.dir)
    record = queue.cancel(args.id)
    print(f"the job {record.id} is {record.state}")
    return 0


def _queue_run(args: argparse.Namespace) -> int:
    queue = Queue(args.dir)
    failures = 0
    while True:
        record = queue.next_waiting()
        if record is None:
            if not args.forever:
                break
            time.sleep(max(0.05, args.poll))
            continue
        queue.set_state(record.id, "sending")

        def cancelled(job_id: int = record.id) -> bool:
            try:
                return queue.get(job_id).state == "cancelled"
            except QueueError:
                return False

        # The job is checked against the profile of its record before it goes
        # out: the profile in the record is not a label.
        try:
            plan = read_job(queue.job_path(record.id).read_bytes())
            _check_profile(plan, load_machine(record.profile))
        except (SessionError, ProfileError, ValueError, OSError) as error:
            failures += 1
            queue.set_state(record.id, "failed")
            print(
                f"librejet: the job {record.id} does not match its profile: {error}",
                file=sys.stderr,
            )
            continue

        # The link is opened for every job: a printer that was unplugged
        # while the queue was running is found again when the next job
        # starts.
        try:
            link = open_link(args)
        except LinkError as error:
            failures += 1
            queue.set_state(record.id, "failed")
            print(f"librejet: the job {record.id} failed: {error}", file=sys.stderr)
            continue
        try:
            session = Session(
                link,
                timeout=args.timeout,
                cancel_check=cancelled,
            )
            result = session.run(plan)
        except SessionError as error:
            failures += 1
            if queue.get(record.id).state == "cancelled":
                # The operator cancelled the job: the record says so, and it
                # stays that way.
                print(f"librejet: the job {record.id} was cancelled: {error}", file=sys.stderr)
            else:
                queue.set_state(record.id, "failed")
                print(f"librejet: the job {record.id} failed: {error}", file=sys.stderr)
            continue
        finally:
            _close(link)
        state = "cancelled" if result.state == "cancelled" else "done"
        queue.set_state(record.id, state)
        print(f"the job {record.id} is {state}")
    return 1 if failures else 0
