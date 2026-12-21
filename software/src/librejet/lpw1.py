"""The LPW-1 reference codec, loaded from the checkout's `protocol/lpw1.py`.

`protocol/lpw1.py` is the authority for every payload layout: the host software
uses that module as it is instead of copying it, so there is one implementation
to keep correct.  It sits outside this package, so it is loaded by path.
"""
from __future__ import annotations

import importlib.util
import sys
from types import ModuleType

from .repo import repo_root


def load_lpw1() -> ModuleType:
    """Import `protocol/lpw1.py` from the checkout."""
    path = repo_root() / "protocol" / "lpw1.py"
    spec = importlib.util.spec_from_file_location("librejet_lpw1", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"the LPW-1 codec cannot be loaded from {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


lpw1 = load_lpw1()
