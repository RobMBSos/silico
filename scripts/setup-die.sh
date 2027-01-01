#!/usr/bin/env bash
# Fetch the wafer.space GF180MCU project template for `chip die` into the ignored runs directory.
# It is Apache-2.0 and stays separate: nothing of it is bundled in this repository.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p runs/deps
cd runs/deps
repo=wafer-space/gf180mcu-project-template
rev=64d27127cdd64d12468e866a831aa6714f2be50a
dir="${repo#*/}"
if [[ ! -e "$dir" ]]; then
    git init -q "$dir"
    git -C "$dir" fetch --depth 1 "https://github.com/$repo.git" "$rev"
    git -C "$dir" checkout -q --detach FETCH_HEAD
fi
cd ../..
"${SILICO_PYTHON:-python3}" -B -S - <<'PY'
from harness import die
try:
    die.template()
except (OSError, ValueError) as error:
    raise SystemExit(str(error))
PY
echo "Chip template ready in runs/deps/$dir"
echo "Try: uv run chip die mul16 --plan"
