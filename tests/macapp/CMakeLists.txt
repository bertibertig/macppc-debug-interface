# Tiny PPC test app for macdbg's end-to-end tests (QEMU or a real Mac):
# writes "MacDbgTest.log" and "out" beside itself, waits a few seconds, quits.
cmake_minimum_required(VERSION 3.10)
project(MacDbgTest C)
add_application(MacDbgTest TYPE APPL CREATOR MDbT main.c)
target_compile_options(MacDbgTest PRIVATE -Os -Wall -Wno-multichar)
