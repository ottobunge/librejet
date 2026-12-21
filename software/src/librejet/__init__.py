"""librejet: the host side of the LibreJet printer.

The pipeline: a page raster (`librejet.raster`) becomes swaths
(`librejet.swath`) and an LPW-1 job (`librejet.job`) that a printer takes.
The machine it prints for comes from its profile (`librejet.machine`) and the
head's nozzle map (`librejet.nozzles`).

Free and open source, GPL-3.0-or-later; see the LICENSE file of the project.
"""
from __future__ import annotations

from .job import Job, build_job
from .machine import Machine, load_machine
from .nozzles import Nozzle, NozzleMap, load_nozzle_map
from .raster import Raster, RasterError, load, load_pbm, load_pgm
from .swath import Swath, cut, pack_band

__all__ = [
    "Job",
    "Machine",
    "Nozzle",
    "NozzleMap",
    "Raster",
    "RasterError",
    "Swath",
    "build_job",
    "cut",
    "load",
    "load_machine",
    "load_nozzle_map",
    "load_pbm",
    "load_pgm",
    "pack_band",
]

__version__ = "0.1.0"
