"""Shared fixtures for the host software tests.

The tests run from the checkout: `software/src` holds the package and
`software/tests` holds the helpers, so both are put on the path here.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
for path in (HERE.parent / "src", HERE):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from librejet.machine import load_machine  # noqa: E402
from librejet.nozzles import load_nozzle_map  # noqa: E402
from librejet.repo import repo_root  # noqa: E402


@pytest.fixture(scope="session")
def root() -> Path:
    """The librejet checkout the tests run in."""
    return repo_root()


@pytest.fixture(scope="session")
def mono(root: Path):
    """The mono machine profile."""
    return load_machine("librejet-a4-mono", root)


@pytest.fixture(scope="session")
def cmyk(root: Path):
    """The CMYK machine profile."""
    return load_machine("librejet-a4-cmyk", root)


@pytest.fixture(scope="session")
def nozzle_map(root: Path):
    """The nozzle map of the HP45 head."""
    return load_nozzle_map(root / "heads" / "hp45" / "nozzles.json")
