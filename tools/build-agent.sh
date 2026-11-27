#!/usr/bin/env bash
# Builds MacDbgAgent with Retro68's PowerPC toolchain.
#   RETRO68_TOOLCHAIN=~/Retro68-build/toolchain tools/build-agent.sh
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
TOOLCHAIN=${RETRO68_TOOLCHAIN:-$HOME/Retro68-build/toolchain}
FILE="$TOOLCHAIN/powerpc-apple-macos/cmake/retroppc.toolchain.cmake"
[[ -f "$FILE" ]] || { echo "Retro68 PPC toolchain not found at $TOOLCHAIN (set RETRO68_TOOLCHAIN)" >&2; exit 1; }
# build id = hash of the agent sources (macdbg compares it with SITE VERSION)
BUILD=$(PYTHONPATH="$ROOT" python3 -m macdbg.update hash)
cmake -S "$ROOT/agent" -B "$ROOT/agent/build" -DCMAKE_TOOLCHAIN_FILE="$FILE" -DAGENT_BUILD="$BUILD" >/dev/null
cmake --build "$ROOT/agent/build" >&2
echo "$BUILD" > "$ROOT/agent/build/MacDbgAgent.build"
echo "$ROOT/agent/build/MacDbgAgent.bin"
