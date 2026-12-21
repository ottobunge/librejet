"""`python3 -m librejet`: the command line of the host software."""
from __future__ import annotations

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
