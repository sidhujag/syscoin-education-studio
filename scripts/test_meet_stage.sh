#!/bin/sh
# Real native codecs, silent audio and synthetic 720p video. No external peers.
set -eu
root=$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)
fonts=${1:-"$root/ops/meet/stage-assets/fonts"}
test -d "$fonts" || { echo 'Stage the reviewed fonts before running this check.' >&2; exit 1; }
cd "$root"
set --
assets="$root/ops/meet/stage-assets"
if [ -d "$assets" ]; then
  set -- --mount "type=bind,src=$assets,dst=/studio/stage-assets,readonly"
fi
docker run --rm -i --pull never --network none --platform linux/amd64 \
  --read-only --user app --cap-drop ALL --security-opt no-new-privileges \
  --memory 1024m --pids-limit 256 --cpus 1 --tmpfs /tmp:rw,nosuid,nodev,size=128m \
  -e HOME=/tmp -e OPENBLAS_NUM_THREADS=1 \
  --mount "type=bind,src=$fonts,dst=/usr/local/share/fonts,readonly" \
  --mount "type=bind,src=$root/ops/meet/renderer.py,dst=/studio/renderer.py,readonly" \
  --mount "type=bind,src=$root/ops/meet/display.py,dst=/studio/display.py,readonly" \
  --mount "type=bind,src=$root/ops/meet/paint.py,dst=/studio/paint.py,readonly" \
  "$@" --entrypoint python3 studio-meet-participant:edcbb5e-1 -IB - < tests/meet_stage_native.py
