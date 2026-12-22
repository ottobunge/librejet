"""The firmware simulator: build it, start it, talk to it.

`lpw1-sim` is the printer's end of the LPW-1 wire: it reads the frames of a
host on its standard input and writes the frames of a printer on its standard
output.  It is built from the protocol library of the firmware
(`firmware/src/lpw1.c`), so the host software is tested against the codec of
the firmware and not against a copy of it.

The simulator is built once, with cmake, into `build/fw-sim/` of the checkout,
and started as a program.  Where there is no cmake or no C compiler it cannot
be built: `unavailable_reason()` then says why, and the tests that need it
are skipped with that reason.

Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import select
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

# The host software is loaded from the checkout, so the module works on its
# own and not only under pytest.
_SRC = Path(__file__).resolve().parent.parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from librejet.lpw1 import lpw1  # noqa: E402
from librejet.repo import repo_root  # noqa: E402

__all__ = [
    "Simulator",
    "build_simulator",
    "unavailable_reason",
]

# The name of the program the firmware build produces.
BINARY = "lpw1-sim"

# The directory the simulator is built in, under the `build/` of the checkout.
BUILD_DIR = Path("build") / "fw-sim"

# A compiler of another architecture is of no use for the host build.
CROSS = re.compile(r"arm-none-eabi|aarch64|riscv|mingw|wasm")


def _compiler() -> str | None:
    """The C compiler the simulator can be built with, when there is one."""
    env = os.environ.get("CC", "").strip()
    if env and not CROSS.search(env):
        name = env.split()[0]
        if shutil.which(name):
            return name
    for name in ("cc", "gcc", "clang", "cl"):
        if shutil.which(name):
            return name
    return None


def unavailable_reason() -> str | None:
    """Why the simulator cannot be built here, or None when it can."""
    if shutil.which("cmake") is None:
        return "cmake is not installed: the firmware simulator cannot be built"
    if _compiler() is None:
        return "no C compiler is installed: the firmware simulator cannot be built"
    return None


def build_simulator(root: Path | None = None) -> Path:
    """Build the simulator with cmake and return the path of the program.

    The build tree is `build/fw-sim/` of the checkout.  It is configured once
    and then built again, which is cheap when nothing changed.
    """
    root = root or repo_root()
    build = root / BUILD_DIR
    binary = build / BINARY

    if not (build / "CMakeCache.txt").is_file():
        configure = [
            "cmake",
            "-S",
            str(root / "firmware"),
            "-B",
            str(build),
            "-DCMAKE_BUILD_TYPE=Debug",
            "-DLP_PLATFORM=host",
        ]
        done = subprocess.run(configure, capture_output=True, text=True)
        if done.returncode != 0:
            raise RuntimeError(
                f"the firmware cannot be configured:\n{done.stdout}\n{done.stderr}"
            )

    compile_sim = ["cmake", "--build", str(build), "--target", BINARY]
    done = subprocess.run(compile_sim, capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(
            f"the firmware simulator cannot be built:\n{done.stdout}\n{done.stderr}"
        )
    if not binary.is_file():
        raise RuntimeError(f"the firmware simulator was not built: {binary} is not there")
    return binary


class Simulator:
    """The simulator as a program: the bytes of a host go in, the frames of a
    printer come out.

    The capabilities document is written to a file of its own and given to the
    program, which answers the probe of the host with it, byte for byte.  The
    pages the printer writes on the commit of a job go into `out_dir`.
    """

    def __init__(
        self,
        capabilities: dict,
        out_dir: Path,
        binary: Path | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.capabilities = capabilities
        self.out_dir = Path(out_dir)
        self.binary = binary
        self.timeout = timeout
        self.process: subprocess.Popen[bytes] | None = None
        self.frames: list[Any] = []
        self._decoder = lpw1.StreamDecoder()
        self._work: tempfile.TemporaryDirectory[str] | None = None

    # -- the program ----------------------------------------------------------

    def start(self) -> "Simulator":
        """Start the simulator."""
        if self.binary is None:
            self.binary = build_simulator()
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self._work = tempfile.TemporaryDirectory(prefix="lpw1-sim-")
        document = Path(self._work.name) / "capabilities.json"
        document.write_text(
            json.dumps(self.capabilities, separators=(",", ":"), ensure_ascii=False),
            encoding="utf-8",
        )
        self.process = subprocess.Popen(
            [
                str(self.binary),
                "--capabilities",
                str(document),
                "--out",
                str(self.out_dir),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        return self

    def __enter__(self) -> "Simulator":
        return self.start()

    def __exit__(self, *exc: object) -> bool:
        self.close()
        return False

    # -- the wire -------------------------------------------------------------

    def send(self, data: bytes) -> None:
        """Give the printer some bytes."""
        if self.process is None or self.process.stdin is None:
            raise RuntimeError("the simulator is not running")
        self.process.stdin.write(data)
        self.process.stdin.flush()

    def send_frame(self, type_: int, payload: bytes = b"") -> None:
        """Give the printer one frame."""
        self.send(lpw1.encode(type_, payload))

    def drain(self, timeout: float | None = None) -> list[Any]:
        """The frames the printer has sent so far, without waiting long."""
        if self.process is None or self.process.stdout is None:
            return []
        limit = self.timeout if timeout is None else timeout
        deadline = time.monotonic() + limit
        got: list[Any] = []
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            ready, _, _ = select.select([self.process.stdout], [], [], remaining)
            if not ready:
                break
            chunk = self.process.stdout.read1(65536)
            if not chunk:
                break
            got.extend(self._decoder.feed(chunk))
        self.frames.extend(got)
        return got

    def finish(self, timeout: float | None = None) -> list[Any]:
        """Close the stream and wait for the printer to stop.

        Every frame the printer sent is returned.
        """
        if self.process is None:
            return list(self.frames)
        limit = self.timeout if timeout is None else timeout
        if self.process.stdin is not None:
            try:
                self.process.stdin.close()
            except OSError:
                pass
        deadline = time.monotonic() + limit
        while self.process.stdout is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            ready, _, _ = select.select([self.process.stdout], [], [], remaining)
            if not ready:
                break
            chunk = self.process.stdout.read1(65536)
            if not chunk:
                break
            self.frames.extend(self._decoder.feed(chunk))
        self.process.wait(timeout=limit)
        return list(self.frames)

    def stderr_text(self) -> str:
        """What the simulator wrote on its standard error."""
        if self.process is None or self.process.stderr is None:
            return ""
        return self.process.stderr.read().decode("utf-8", "replace")

    def close(self) -> None:
        """Stop the simulator and give the files back."""
        if self.process is not None:
            try:
                self.finish()
            except (OSError, subprocess.TimeoutExpired):
                pass
            for stream in (self.process.stdout, self.process.stderr, self.process.stdin):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait(timeout=self.timeout)
            self.process = None
        if self._work is not None:
            self._work.cleanup()
            self._work = None


def main(argv: list[str]) -> int:
    """Build the simulator from the command line.

    `--build` builds it and says where it is.  Where it cannot be built the
    reason is printed and nothing is built: the gate that calls this goes on,
    and the tests that need the simulator are skipped with the same reason.
    """
    if argv != ["--build"]:
        print("usage: simulator.py --build", file=sys.stderr)
        return 2
    reason = unavailable_reason()
    if reason is not None:
        print(f"skipped: {reason}")
        return 0
    try:
        print(f"built: {build_simulator()}")
    except (RuntimeError, OSError) as error:
        print(f"failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
