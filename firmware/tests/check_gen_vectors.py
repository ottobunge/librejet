#!/usr/bin/env python3
"""The check of the generator of the golden vectors.

firmware/tests/gen_vectors.py must write nothing when the bytes of the
vectors and protocol/golden/expected.json disagree: the build then fails
with the message of the disagreement, and no half written file is left
behind.

    python3 firmware/tests/check_gen_vectors.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
GENERATOR = HERE / "gen_vectors.py"
GOLDEN = ROOT / "protocol" / "golden"


def run_generator(golden: Path, source: Path, header: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(GENERATOR), "--golden", str(golden),
         "--source", str(source), "--header", str(header)],
        capture_output=True, text=True)


def main() -> int:
    problems = []

    with tempfile.TemporaryDirectory() as work:
        place = Path(work)

        # the vectors that agree: the generator writes both files
        good = place / "good"
        good.mkdir()
        for path in GOLDEN.iterdir():
            (good / path.name).write_bytes(path.read_bytes())
        source = place / "good.c"
        header = place / "good.h"
        result = run_generator(good, source, header)
        if result.returncode != 0:
            problems.append(f"the generator failed on the vectors that agree: {result.stderr.strip()}")
        if not source.exists() or not header.exists():
            problems.append("the generator wrote no file for the vectors that agree")

        # the vectors that disagree: the generator writes nothing
        broken = place / "broken"
        broken.mkdir()
        for path in GOLDEN.iterdir():
            (broken / path.name).write_bytes(path.read_bytes())
        expected = json.loads((broken / "expected.json").read_text(encoding="utf-8"))
        # a job id that is not the one the bytes carry
        expected["job_k_simplex.hex"]["frames"][0]["body"]["job_id"] += 1
        (broken / "expected.json").write_text(json.dumps(expected, indent=1), encoding="utf-8")

        source = place / "broken.c"
        header = place / "broken.h"
        result = run_generator(broken, source, header)
        if result.returncode == 0:
            problems.append("the generator wrote the vectors of a JSON that does not agree")
        if source.exists():
            problems.append(f"the generator wrote {source} for a JSON that does not agree")
        if header.exists():
            problems.append(f"the generator wrote {header} for a JSON that does not agree")
        if "job_id" not in (result.stderr + result.stdout):
            problems.append("the generator did not say what disagrees")

    if problems:
        for problem in problems:
            print(f"check_gen_vectors: {problem}")
        return 1
    print("check_gen_vectors: the generator writes only what agrees with the JSON")
    return 0


if __name__ == "__main__":
    sys.exit(main())
