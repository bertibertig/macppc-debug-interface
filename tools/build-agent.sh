#!/usr/bin/env bash
# Builds MacDbgAgent with Retro68's PowerPC toolchain.
#   RETRO68_TOOLCHAIN=~/Retro68-build/toolchain tools/build-agent.sh
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
TOOLCHAIN=${RETRO68_TOOLCHAIN:-$HOME/Retro68-build/toolchain}
FILE="$TOOLCHAIN/powerpc-apple-macos/cmake/retroppc.toolchain.cmake"
[[ -f "$FILE" ]] || { echo "Retro68 PPC toolchain not found at $TOOLCHAIN (set RETRO68_TOOLCHAIN)" >&2; exit 1; }
cmake -S "$ROOT/agent" -B "$ROOT/agent/build" -DCMAKE_TOOLCHAIN_FILE="$FILE" >/dev/null
cmake --build "$ROOT/agent/build"
echo "$ROOT/agent/build/MacDbgAgent.bin"
