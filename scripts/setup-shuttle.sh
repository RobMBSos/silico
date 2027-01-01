#!/usr/bin/env bash
# Fetch Tiny Tapeout's project templates and support tools for `chip shuttle` into the ignored runs directory.
# They are Apache-2.0 and stay separate: nothing of them is bundled in this repository.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p runs/deps
cd runs/deps
checkout() {
    local repo="$1" rev="$2" dir="${1#*/}"
    if [[ ! -e "$dir" ]]; then
        git init -q "$dir"
        git -C "$dir" fetch --depth 1 "https://github.com/$repo.git" "$rev"
        git -C "$dir" checkout -q --detach FETCH_HEAD
    fi
}
checkout TinyTapeout/tt-support-tools a329b99ef7e38e8c7953c06e2a02fb94bf67dbdd
checkout TinyTapeout/ttsky-verilog-template 9b7c4c5441c83268b3e53596b471a4e92a3e2ab5
checkout TinyTapeout/ttihp-verilog-template 3b87b05b738e62103995470f655c4d218d6407fb
checkout TinyTapeout/ttgf-verilog-template e0d770f2c5683019858465324f6a4c36e94504db
cd ../..
"${SILICO_PYTHON:-python3}" -B -S - <<'PY'
from harness import shuttle
try:
    shuttle.tools()
    for kit in shuttle.TEMPLATES:
        shuttle.template(kit)
except (OSError, ValueError) as error:
    raise SystemExit(str(error))
PY
echo "Tiny Tapeout templates ready in runs/deps"
echo "Try: uv run chip shuttle popcount32 --plan"
