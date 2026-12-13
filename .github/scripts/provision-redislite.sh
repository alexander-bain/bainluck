#!/usr/bin/env bash
set -euo pipefail
dir="$RUNNER_TEMP/redislite"
wheel=redislite-6.2.912183-cp311-cp311-manylinux_2_17_x86_64.manylinux2014_x86_64.whl
pip download --no-deps --only-binary=:all: redislite==6.2.912183 -d "$dir"
echo "d5ed8af4d03225a9b19e279d40f8d8feae872f87a9cd9f017751864fe7b224c6  $dir/$wheel" | sha256sum -c -
python -c "import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extract('redislite/bin/redis-server', sys.argv[2])" "$dir/$wheel" "$dir"
chmod +x "$dir/redislite/bin/redis-server"
echo "EVENT_FRAME_REDIS_SERVER=$dir/redislite/bin/redis-server" >> "$GITHUB_ENV"
echo "EVENT_FRAME_REDIS_REQUIRED=1" >> "$GITHUB_ENV"
