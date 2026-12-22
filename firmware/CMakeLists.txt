cmake_minimum_required(VERSION 3.16)

# The platform the firmware is built for.  Only the host build exists yet:
# the RP2040 target is a documented stub, see firmware/README.md.
if(NOT DEFINED LP_PLATFORM)
  set(LP_PLATFORM "host" CACHE STRING "Target platform: host or rp2040")
endif()
set_property(CACHE LP_PLATFORM PROPERTY STRINGS host rp2040)

if(LP_PLATFORM STREQUAL "rp2040")
  message(FATAL_ERROR
    "LP_PLATFORM=rp2040 is a documented stub: the Raspberry Pi Pico target is "
    "not implemented yet.  Build the host version with -DLP_PLATFORM=host and "
    "read firmware/README.md.")
elseif(NOT LP_PLATFORM STREQUAL "host")
  message(FATAL_ERROR "unknown LP_PLATFORM '${LP_PLATFORM}': use host or rp2040")
endif()

# The development shell exports CC=arm-none-eabi-gcc for the Pico SDK.  A host
# build has to use the host compiler, so a cross compiler in the environment is
# dropped.  An explicit -DCMAKE_C_COMPILER=... still wins.
if(LP_PLATFORM STREQUAL "host")
  foreach(lp_lang IN ITEMS CC CXX)
    if(DEFINED ENV{${lp_lang}} AND "$ENV{${lp_lang}}" MATCHES "(arm-none-eabi|aarch64|riscv|mingw|wasm)")
      message(STATUS "firmware: ignoring ${lp_lang}=$ENV{${lp_lang}} for the host build")
      unset(ENV{${lp_lang}})
    endif()
  endforeach()
endif()

project(librejet_firmware
  VERSION 0.1.0
  DESCRIPTION "The librejet firmware: LPW-1 in C"
  LANGUAGES C)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_C_EXTENSIONS OFF)

# The warnings the whole project is built with.
function(lp_warnings target)
  if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(${target} PRIVATE -Wall -Wextra -Wpedantic -Wshadow -Werror)
  endif()
endfunction()

# The protocol library: no allocation, no dependency but the C library.
add_library(lpw1 STATIC src/lpw1.c)
target_include_directories(lpw1 PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)
target_compile_features(lpw1 PUBLIC c_std_11)
lp_warnings(lpw1)

# A host build of the firmware skeleton: it reads a vector and prints the
# frames it holds.
add_executable(lpfw-host src/main_host.c)
target_link_libraries(lpfw-host PRIVATE lpw1)
lp_warnings(lpfw-host)

# The firmware simulator: the printer's end of the wire, for the tests of the
# host software.  It is built from the protocol library, so the frames it
# reads and the frames it writes are the frames of LPW-1.  It links the
# SHA-256 of the tests (tests/sha256.c) to write the digest of the pages it
# prints; the protocol library itself has no use for one.
add_executable(lpw1-sim
  sim/main_sim.c
  sim/printer.c
  sim/json.c
  tests/sha256.c)
target_link_libraries(lpw1-sim PRIVATE lpw1)
target_include_directories(lpw1-sim PRIVATE
  ${CMAKE_CURRENT_SOURCE_DIR}/sim
  ${CMAKE_CURRENT_SOURCE_DIR}/tests)
lp_warnings(lpw1-sim)

enable_testing()
add_subdirectory(tests)
