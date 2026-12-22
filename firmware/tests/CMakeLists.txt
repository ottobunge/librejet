# The tests of the firmware library.
#
# The golden vectors are generated from protocol/golden/expected.json, which
# needs Python 3.  The development shell (nix develop) has it.

find_package(Python3 COMPONENTS Interpreter QUIET)
if(NOT Python3_Interpreter_FOUND)
  message(FATAL_ERROR
    "The firmware tests generate their golden vectors from "
    "protocol/golden/expected.json, which needs Python 3.  Build inside the "
    "development shell (nix develop) or install Python 3.")
endif()

set(GOLDEN_DIR ${CMAKE_CURRENT_SOURCE_DIR}/../../protocol/golden)
set(GENERATED_DIR ${CMAKE_CURRENT_BINARY_DIR}/generated)
set(GENERATED_SOURCE ${GENERATED_DIR}/lpw1_vectors.c)
set(GENERATED_HEADER ${GENERATED_DIR}/lpw1_vectors.h)

file(GLOB GOLDEN_VECTORS CONFIGURE_DEPENDS ${GOLDEN_DIR}/*.hex)

add_custom_command(
  OUTPUT ${GENERATED_SOURCE} ${GENERATED_HEADER}
  COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/gen_vectors.py
          --golden ${GOLDEN_DIR}
          --source ${GENERATED_SOURCE}
          --header ${GENERATED_HEADER}
  DEPENDS ${CMAKE_CURRENT_SOURCE_DIR}/gen_vectors.py
          ${GOLDEN_DIR}/expected.json
          ${GOLDEN_VECTORS}
  COMMENT "Generating the golden vectors of protocol/golden/ as C data"
  VERBATIM)

add_library(lpw1_vectors STATIC ${GENERATED_SOURCE})
target_include_directories(lpw1_vectors PUBLIC ${GENERATED_DIR})
lp_warnings(lpw1_vectors)

# The unit tests: the framing, the payload layouts, the streaming parser.
add_executable(test_lpw1 test_lpw1.c sha256.c)
target_link_libraries(test_lpw1 PRIVATE lpw1)
target_include_directories(test_lpw1 PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
lp_warnings(test_lpw1)

# The golden vectors, checked against protocol/golden/expected.json.
add_executable(test_vectors test_vectors.c sha256.c)
target_link_libraries(test_vectors PRIVATE lpw1 lpw1_vectors)
target_include_directories(test_vectors PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
lp_warnings(test_vectors)

# The reader the cross-check uses: it prints what the library makes of the
# bytes of a file, so that crosscheck.py can compare it with the reference.
add_executable(crosscheck_reader crosscheck_reader.c)
target_link_libraries(crosscheck_reader PRIVATE lpw1)
lp_warnings(crosscheck_reader)

add_test(NAME lpw1_unit COMMAND test_lpw1)
add_test(NAME lpw1_golden_vectors COMMAND test_vectors)
add_test(NAME lpw1_crosscheck
         COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/crosscheck.py
                 --reader $<TARGET_FILE:crosscheck_reader>)
add_test(NAME lpw1_gen_vectors
         COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/check_gen_vectors.py)
