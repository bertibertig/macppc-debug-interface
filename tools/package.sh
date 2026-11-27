#!/usr/bin/env bash
# Builds the Mac-side package: dist/MacDbgAgent-<version>.bin (MacBinary II,
# both forks + Finder info). Copy it to the Mac (LaunchAPPL, FTP, floppy/CD,
# or `macdbg agent_deploy`), decode it with StuffIt Expander if your transfer
# did not already, and open MacDbgAgent.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
"$ROOT/tools/build-agent.sh" >/dev/null
VERSION=$(sed -n 's/^#define AGENT_VERSION "\(.*\)"/\1/p' "$ROOT/agent/src/agent.h")
mkdir -p "$ROOT/dist"
OUT="$ROOT/dist/MacDbgAgent-$VERSION.bin"
cp "$ROOT/agent/build/MacDbgAgent.bin" "$OUT"
cp "$ROOT/agent/build/MacDbgAgent.build" "${OUT%.bin}.build"
PYTHONPATH="$ROOT" python3 - "$OUT" <<'PY'
import sys
from macdbg import macbinary
f = macbinary.decode(open(sys.argv[1], "rb").read())
assert f.type == b"APPL" and f.creator == b"MDbA", (f.type, f.creator)
print(f"{sys.argv[1]}: MacBinary II, {f.name!r} {f.type_str}/{f.creator_str}, "
      f"data {len(f.data)} B, rsrc {len(f.rsrc)} B")
PY
