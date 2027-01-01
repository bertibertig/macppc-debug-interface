# macdbg client library for Retro68 PowerPC ports:
#   add_subdirectory(/path/to/macppc-debug-interface/client macdbg)
#   target_link_libraries(MyGame macdbg)
# Profiling: add to the game (not to this library)
#   target_compile_options(MyGame PRIVATE -finstrument-functions
#                          -finstrument-functions-exclude-file-list=macdbg)
add_library(macdbg STATIC macdbg.c mdbrec.c)
target_include_directories(macdbg PUBLIC ${CMAKE_CURRENT_SOURCE_DIR})
target_compile_options(macdbg PRIVATE -O2 -Wall -Wno-multichar)
