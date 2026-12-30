#!/usr/bin/env bash
# Boots Mac OS 9 in QEMU (mac99, G3) with MacDbgAgent in Startup Items and
# the agent's ports forwarded to the host, for testing macdbg without a Mac.
#
#   EMU_BASE_IMAGE=/path/to/macos922.img tools/emu-os9.sh [prepare|run|start|shot FILE|stop|cycle]
#
# start runs QEMU detached (log: $WORK_DIR/qemu.log); stop pulls the plug
# (monitor quit, like a power-off); cycle = stop + start, the power cycle
# stand-in for tests: {"power": {"type": "command", "off": "tools/emu-os9.sh stop",
# "on": "tools/emu-os9.sh start"}}. (mac99's system_reset hangs in OpenBIOS.)
#
# EMU_PCAP=file writes all network packets of the guest there (tcpdump -r).
#
# EMU_ADDR=127.0.0.2 (with its own EMU_WORK_DIR) runs a second one beside another.
#
# Agent: 127.0.0.1:12121, passive ports 2122-2129 (same numbers on the host,
# because PASV announces them), LaunchAPPLServer: 127.0.0.1:11984.
# Target entry: {"host": "127.0.0.1", "agent": {"port": 12121}, "launchappl": {"port": 11984}}
# Note: QEMU's user network accepts forwarded ports even when nothing listens
# in the guest, so `status` shows them open; the agent version check is real.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
BASE=${EMU_BASE_IMAGE:-$HOME/VMs/ja2-emu/base/macos922.img}
WORK_DIR=${EMU_WORK_DIR:-$HOME/.cache/macdbg-emu}
WORK=$WORK_DIR/os9-work.img
ADDR=${EMU_ADDR:-127.0.0.1}
MON=/tmp/macdbg-qemu-$USER${EMU_ADDR:+-$EMU_ADDR}.sock    # unix socket paths must stay < 108 bytes
HFS=${RETRO68_TOOLCHAIN:-$HOME/Retro68-build/toolchain}/bin
AGENT=${AGENT_BIN:-$ROOT/agent/build/MacDbgAgent.bin}
export HOME_HFS=$WORK_DIR/.hfs
hfs() { local tool=$1; shift; HOME="$HOME_HFS" "$HFS/$tool" "$@"; }

prepare() {
    [[ -f "$BASE" ]] || { echo "base image not found: $BASE (set EMU_BASE_IMAGE)" >&2; exit 1; }
    [[ -f "$AGENT" ]] || "$ROOT/tools/build-agent.sh" >/dev/null
    mkdir -p "$WORK_DIR" "$HOME_HFS"
    cp --sparse=always "$BASE" "$WORK"
    hfs hmount "$WORK" >/dev/null
    local folder=""
    for system in "System Folder" "Systemordner"; do
        for items in "Startup Items" "Startobjekte"; do
            [[ -n "$(hfs hls -d ":$system:$items" 2>/dev/null)" ]] && folder=":$system:$items"
        done
    done
    [[ -n "$folder" ]] || { hfs humount; echo "no Startup Items folder in image" >&2; exit 1; }
    hfs hcopy -m "$AGENT" "$folder:MacDbgAgent"
    hfs humount
    echo "prepared $WORK (agent in $folder)"
}

run() {
    [[ -f "$WORK" ]] || prepare
    local fwd="hostfwd=tcp:$ADDR:12121-:2121,hostfwd=tcp:$ADDR:11984-:1984"
    for port in 2122 2123 2124 2125 2126 2127 2128 2129; do fwd="$fwd,hostfwd=tcp:$ADDR:$port-:$port"; done
    rm -f "$MON"
    exec qemu-system-ppc -M mac99,via=pmu -cpu 750 -m 384 -g 1024x768x16 \
        -device usb-kbd -device usb-mouse -boot c \
        -drive "file=$WORK,format=raw,media=disk" \
        -netdev "user,id=n0,$fwd" -device sungem,netdev=n0 \
        ${EMU_PCAP:+-object "filter-dump,id=dump,netdev=n0,file=$EMU_PCAP"} \
        -display "${QEMU_DISPLAY:-none}" -monitor "unix:$MON,server,nowait"
}

monitor() {
    python3 -I -c 'import socket,sys,time
s=socket.socket(socket.AF_UNIX); s.connect(sys.argv[1]); s.settimeout(2)
try: s.recv(4096)
except OSError: pass
s.sendall((sys.argv[2]+"\n").encode()); time.sleep(1.5)' "$MON" "$1"
}

case "${1:-run}" in
    prepare) prepare ;;
    run) run ;;
    shot) monitor "screendump ${2:?file.ppm}" ;;    # QEMU's own view, independent of the agent
    start) [[ -f "$WORK" ]] || prepare
           setsid "$0" run >"$WORK_DIR/qemu.log" 2>&1 < /dev/null &
           echo "qemu started (pid $!)" ;;
    stop) [[ -S "$MON" ]] && monitor "quit" || echo "not running" ;;
    cycle) "$0" stop; sleep 3; "$0" start ;;
    *) echo "usage: $0 [prepare|run|start|shot FILE.ppm|stop|cycle]" >&2; exit 2 ;;
esac
