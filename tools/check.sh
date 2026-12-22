#!/usr/bin/env bash
# Run every check that does not need hardware.  Usage: tools/check.sh [fast|all]
#   fast: unit tests + host builds            all: fast + every CAD script + review renders
set -euo pipefail
cd "$(dirname "$0")/.."
mode="${1:-fast}"
status=0
step() { printf '\n== %s\n' "$*"; }
fail() { printf 'FAILED: %s\n' "$*"; status=1; }

export PYTHONPATH="${PWD}/software/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1

# The simulator test needs the simulator, and the simulator is built below.
# Where there is no simulator the test is skipped, so it is left out of the
# run of the other tests of the host software.
skip_simulator=()
if [ -d firmware/sim ]; then
  skip_simulator=(--ignore software/tests/test_simulator.py)
fi

step "protocol and tools unit tests"
python3 -m pytest protocol/tests tools/tests -q || fail "protocol/tools tests"

if [ -d software/tests ]; then
  step "host software tests"
  python3 -m pytest software/tests -q "${skip_simulator[@]}" || fail "software tests"
fi

if [ -d firmware/sim ] && [ -f software/tests/test_simulator.py ]; then
  step "firmware simulator build"
  python3 software/tests/simulator.py --build || fail "firmware simulator build"
  step "firmware simulator test"
  python3 -m pytest software/tests/test_simulator.py -q || fail "firmware simulator test"
fi

if [ -f firmware/CMakeLists.txt ]; then
  step "firmware host build and tests"
  (
    mkdir -p build &&
      cmake -S firmware -B build/fw-host -DCMAKE_BUILD_TYPE=Debug -DLP_PLATFORM=host >build/fw-host.log 2>&1 &&
      cmake --build build/fw-host >>build/fw-host.log 2>&1 &&
      ctest --test-dir build/fw-host --output-on-failure
  ) || {
    tail -n 40 build/fw-host.log 2>/dev/null || true
    fail "firmware host build"
  }
fi

if [ "$mode" = all ]; then
  step "CAD build"
  python3 tools/cad_build.py all || fail "CAD build"
  step "review renders"
  python3 tools/render_check.py all || fail "review renders"
fi

if [ "$status" -ne 0 ]; then
  printf '\nCHECK FAILED\n'
else
  printf '\nCHECK PASSED (%s)\n' "$mode"
fi
exit "$status"
