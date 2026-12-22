# Roadmap

What exists and what does not.  Each milestone closes when the named check
passes; "designed" means the CAD builds and is free of unintended
interference, "written" means its tests pass, and "proven" means it has run on
a built machine.  Nothing is proven yet: no part has been printed.

## Where it stands

| Area | State |
|---|---|
| Machine profiles and standards | written, 2 machines |
| CAD build tool with its checks and review renders | written |
| HP45 head data (geometry, contacts, nozzles, connector) | written, derived from the vendor's files, not checked against a cartridge |
| Carriage and HP45 connector board | designed |
| LPW-1 reference encoder and decoder | written, with golden vectors |
| Protocol document (`docs/PROTOCOL.md`) | written, with a test that keeps it true to the reference codec |
| Host software: page raster to LPW-1 job, mono and CMYK | written |
| Host software: transport, print session and queue | in review (PR #6) |
| Host software: pages from PDF and PostScript, colour separation, registration | in review (PR #5) |
| Firmware: the firmware skeleton and LPW-1 in C | in review (PR #2) |
| Rules the host and the firmware share (`docs/DECISIONS.md`) | D1 to D3 decided; the firmware side is not written |
| Everything else | not started |

## Milestones

### M1: Head drive electronics

- `lpd-hp45-a`, the HP45 drive board: one per head on a shared SPI bus with a
  per-board chip select, so the Pico drives one head or four with the same
  firmware.
- The connector board finished as a board: pad positions checked against the
  Molex 52180-H01 drawing, then the copper, the outline and the layer stack.
- The controller carrier: Pico socket, two stepper drivers, encoder and sensor
  inputs, USB and the 12 V inlet.

Check: the boards pass their design-rule checks, the connector footprint agrees
with the Molex drawing, and the drive board's logic is simulated against the
head's pulse timing from `docs/`.

### M2: Frame and motion

- 2020 extrusion frame, X gantry (rail, belt, idler, end stop, encoder strip),
  Y feed (drive rollers, pinch rollers, motor mounts).

Check: the full assembly builds without unintended interference and every
profile figure it depends on carries a confidence.

### M3: Paper path

- Rear tray, manual slot, platen, entry and exit sensors, output tray, the
  C-guide that turns the sheet for the second side.

Check: a sheet's passage is simulated over the whole path for simplex and for
duplex.

### M4: Service station

- Parking, capping and wiping for each head, and the firmware routine that
  uses them.

### M5: Firmware

- RP2040 firmware: the LPW-1 printer side, scan and feed motion with encoder
  feedback, the head fire schedule from `heads/hp45/nozzles.json`, the service
  station routine, and a simulator the host software is tested against.

Check: the host build and its tests pass without hardware
(`tools/check.sh fast`), and the firmware answers the golden vectors.

### M6: Host software

- Page to raster at 600 dpi, swath scheduling, LPW-1 framing, USB transport,
  a print queue and a command line tool; colour separation and head-to-head
  registration for the CMYK machine.

Check: a rendered page round-trips through the reference decoder and the
firmware simulator bit for bit.

### M7: Documentation

- `docs/PROTOCOL.md`, the normative text LPW-1 is tested against.
- Bill of materials, wiring, assembly and calibration guides.
