#!/usr/bin/env bash
# Install optional, separately licensed tools into the ignored runs directory.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p runs/deps/bin
cd runs/deps
checkout() {
    local repo="$1" rev="$2" dir="${1#*/}"
    if [[ ! -e "$dir" ]]; then
        git init -q "$dir"
        git -C "$dir" fetch --depth 1 "https://github.com/$repo.git" "$rev"
        git -C "$dir" checkout -q --detach FETCH_HEAD
    fi
    if [[ "$(git -C "$dir" rev-parse HEAD)" != "$rev" ]] || ! git -C "$dir" diff --quiet HEAD; then
        echo "Unexpected source revision or local changes in $dir. Preserve them before reinstalling." >&2
        exit 1
    fi
}
checkout znah/tiny_explorer ccb2b282bf64bcfd2522192d9a52385aafb5845d
checkout danieltyukov/chipleap b2898e0b6aca929bc5003bf3b7bfd90603ec8ed0
checkout PundarikakshNTripathi/silicon-forge 280ac748097c22c37554253d8fc5172d8c3b7cee
if [[ ! -x sf-env/bin/siliconforge ]]; then
    uv venv --python 3.12 sf-env
    uv pip install --python sf-env/bin/python ./silicon-forge
fi
# LithoView draws a finished layout as a die shot, a cut through its layers and a 3D page.
# Only its command line program and its licences are kept.
case "$(uname -s)-$(uname -m)" in
    Darwin-*) litho=macos-universal; sha=b2516637f2d645fed3c04d9951ce225d3babb3675339c1b157d4528fcd099f50 ;;
    Linux-x86_64) litho=linux-x64; sha=ab8ca706ca5b8c364ae74cd738a2f611fbd786813e92584922cbaa8569408861 ;;
    *) litho= ;;
esac
mkdir -p lithoview
if [[ -z "$litho" ]]; then
    echo "LithoView has no release for this computer. The die shot, the cut and the 3D page stay off."
elif [[ ! -x lithoview/lithoview ]]; then
    archive="lithoview-$litho.tar.gz"
    if [[ ! -f "$archive" ]]; then
        curl -fsSL "https://github.com/AuroralDiffraction/LithoView-GDS-Renderer/releases/download/v0.2.0/$archive" -o "$archive.part"
        mv "$archive.part" "$archive"
    fi
    echo "$sha  $archive" | shasum -a 256 -c -
    tar -xzf "$archive" -C lithoview --strip-components 1 \
        "lithoview-$litho/lithoview" "lithoview-$litho/LICENSE" "lithoview-$litho/NOTICE" "lithoview-$litho/THIRD-PARTY-LICENSES.txt"
    lithoview/lithoview --version
fi
case "$(uname -s)-$(uname -m)" in
    Darwin-*) platform=universal-macos; sha=2a2f9b7d512322b21831ed4d55cb7723332a3353ed3fd11464ead72e22769b05 ;;
    Linux-x86_64) platform=x86_64-linux; sha=66035c6eaa2eeed59ace2b95edca7c5ed7289938838d4cf3fa4bed4e9b8a4438 ;;
    *) echo "Install the aispice CLI manually under runs/deps/bin/aispice"; exit 0 ;;
esac
archive="aispice-cli-$platform.tar.gz"
if [[ ! -f "$archive" ]]; then
    curl -fsSL "https://github.com/danieltyukov/aispice/releases/download/v0.3.0/$archive" -o "$archive"
fi
echo "$sha  $archive" | shasum -a 256 -c -
tar -xzf "$archive" -C bin aispice
bin/aispice --version
