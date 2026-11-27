# PPC test app for macdbg's end-to-end tests (QEMU or a real Mac). Uses the
# client library: logs, checkpoints, variables, commands, profiling, and
# reports every key and click it receives (input replay tests).
cmake_minimum_required(VERSION 3.10)
project(MacDbgTest C)
add_subdirectory(../../client macdbg)
add_application(MacDbgTest TYPE APPL CREATOR MDbT main.c)
target_link_libraries(MacDbgTest macdbg)
target_compile_options(MacDbgTest PRIVATE -O1 -Wall -Wno-multichar -Wno-format-truncation
                       -finstrument-functions -finstrument-functions-exclude-file-list=macdbg)
