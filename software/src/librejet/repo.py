"""Where the librejet checkout is.

The host software reads three things from the checkout: the machine profiles
under `profiles/`, the LPW-1 codec in `protocol/lpw1.py` and the head data in
`heads/hp45/`.  They are found relative to this file, so the software runs from
a checkout without being installed.
"""
from __future__ import annotations

import os
from pathlib import Path

MARKER = Path("protocol") / "lpw1.py"


def repo_root() -> Path:
    """The root of the librejet checkout.

    `LP_REPO_ROOT` wins when it is set, the way the tools under `tools/` use it.
    Otherwise the root is found by walking up from this file until a directory
    with `profiles/` and `protocol/lpw1.py` appears.
    """
    env = os.environ.get("LP_REPO_ROOT")
    if env:
        root = Path(env).expanduser().resolve()
        if not (root / MARKER).is_file():
            raise RuntimeError(f"LP_REPO_ROOT={root} holds no protocol/lpw1.py")
        return root
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / MARKER).is_file() and (parent / "profiles").is_dir():
            return parent
    raise RuntimeError(
        "the librejet checkout was not found: set LP_REPO_ROOT to the directory "
        "that holds profiles/ and protocol/lpw1.py"
    )
