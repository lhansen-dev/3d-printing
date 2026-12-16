#!/bin/sh
# Build the ZMK firmware in Docker (colima): out/dactyl_unibody.uf2.
#   sh projects/dactyl_keeb/zmk/build.sh [workspace dir]
# The west workspace (ZMK v0.3 + Zephyr, ~1 GB) is created on first run; pass a durable dir to reuse it.
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
WS=${1:-$HERE/../out/zmkws}
mkdir -p "$WS/config" "$HERE/../out"
cp "$HERE/west.yml" "$WS/config/west.yml"
IMG=zmkfirmware/zmk-build-arm:3.5
docker run --rm -v "$WS":/ws -v "$HERE":/cfg -w /ws $IMG sh -c '
  [ -d zmk ] || { west init -l config && west update --narrow -o=--depth=1; }
  west zephyr-export >/dev/null
  west build -p -s zmk/app -d build -b nice_nano_v2 -- -DSHIELD=dactyl_unibody -DSNIPPET=studio-rpc-usb-uart -DZMK_EXTRA_MODULES=/cfg'
cp "$WS/build/zephyr/zmk.uf2" "$HERE/../out/dactyl_unibody.uf2"
echo "built $HERE/../out/dactyl_unibody.uf2"
