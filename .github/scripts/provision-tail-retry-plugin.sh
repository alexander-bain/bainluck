#!/usr/bin/env bash
set -euo pipefail
dir="$RUNNER_TEMP/rerunfailures"
wheel=pytest_rerunfailures-16.7-py3-none-any.whl
pip download --no-deps --only-binary=:all: pytest-rerunfailures==16.7 -d "$dir"
echo "edf1886209c2b7dafe35b5bf1708d6ec40ccf6c6b357f0f02807efcec0204c99  $dir/$wheel" | sha256sum -c -
pip install --no-deps "$dir/$wheel"
python -c "import pytest_rerunfailures; print('retry-once plugin', pytest_rerunfailures.__file__)"
