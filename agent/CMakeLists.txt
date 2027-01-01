# MacDbgAgent - build with Retro68's PowerPC toolchain:
#   cmake -S agent -B agent/build \
#     -DCMAKE_TOOLCHAIN_FILE=$RETRO68_TOOLCHAIN/powerpc-apple-macos/cmake/retroppc.toolchain.cmake
#   cmake --build agent/build
cmake_minimum_required(VERSION 3.10)
project(MacDbgAgent C)

add_application(MacDbgAgent
    TYPE "APPL"
    CREATOR "MDbA"
    src/main.c
    src/net.c
    src/fs.c
    src/site.c
    src/log.c
    src/launch.c
    src/dbg.c
    src/access.c
    src/indexing.c
    src/video.c
    ../client/mdbrec.c
    MacDbgAgent.r
)
set(AGENT_BUILD "dev" CACHE STRING "build id (tools/build-agent.sh: hash of the agent sources)")
target_compile_definitions(MacDbgAgent PRIVATE AGENT_BUILD="${AGENT_BUILD}")
set_target_properties(MacDbgAgent PROPERTIES C_STANDARD 99)
target_compile_options(MacDbgAgent PRIVATE -Os -Wall -Wno-multichar -Wno-unused-parameter -Wno-pointer-sign -Wno-array-bounds -Wno-format-truncation -ffunction-sections)
set_source_files_properties(../client/mdbrec.c PROPERTIES COMPILE_OPTIONS "-O2") # the one hot loop
set_target_properties(MacDbgAgent PROPERTIES LINK_FLAGS "-Wl,-gc-sections")
target_link_libraries(MacDbgAgent -lOpenTransportAppPPC -lOpenTransportLib -lOpenTptInternetLib -lNameRegistryLib)
