#!/usr/bin/env bash
# Report all prerequisites before installing anything.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
mac=0
case "$(uname -s)" in
    Darwin) mac=1 ;;
    Linux) ;;
    *) echo "Silicø runs on macOS and Linux. On Windows use a Linux distribution in WSL 2, which is not tested yet." >&2; exit 1 ;;
esac
# On a new Mac the git and python3 of the system only open an installer window. Do not count or run them.
have() {
    local path
    path=$(command -v "$1") || return 1
    if (( mac )) && [[ $path == /usr/bin/* ]] && [[ $1 == git || $1 == python3* ]]; then xcode-select -p >/dev/null 2>&1; fi
}
# Silicø itself needs only the standard library, so any recent Python can run it.
find_python() {
    local name path
    for name in python3 python3.15 python3.14 python3.13 python3.12 python3.11; do
        if have "$name" && "$name" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then echo "$name"; return; fi
    done
    have uv && path=$(uv python find --offline --no-project '>=3.11' 2>/dev/null) && [[ -n $path ]] && echo "$path"
}
entry='from harness.cli import main; main()'
# SILICO_PORT picks another port. Another program on the port is reported before anything is installed.
port_for() {
    port="${SILICO_PORT:-$1}"
    if [[ ! $port =~ ^[1-9][0-9]{0,4}$ ]] || (( port > 65535 )); then echo "SILICO_PORT must be a number from 1 to 65535." >&2; exit 2; fi
    if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then
        echo "Port $port is already in use. Silicø may be open there: http://127.0.0.1:$port" >&2
        echo "To open another one, run SILICO_PORT=$(( port < 65000 ? port + 100 : port - 100 )) bash scripts/start.sh${2:+ $2}" >&2
        exit 1
    fi
}
case "${1:-}" in
    ""|--check|--lab|--open|--yes) ;;
    --research)
        export SILICO_RESEARCH=1
        port_for 8766 --research
        python=$(find_python) || python=""
        if [[ -z $python ]] && ! have uv; then echo "Install Python 3.11+ or uv first."; exit 1; fi
        have gitleaks || echo "Local files are available. Install Gitleaks 8.24+ to enable online search and AI."
        echo "Open http://127.0.0.1:$port/#research for literature review."
        if [[ -n $python ]]; then exec "$python" -B -c "$entry" ui --port "$port"; fi
        exec uv run --no-project --python '>=3.11' python -B -c "$entry" ui --port "$port" ;;
    *) echo "Use --research, --check, --open, --lab or --yes." >&2; exit 2 ;;
esac
image="${CHIP_IMAGE:-$(sed -n 's/^IMAGE = os.environ.get("CHIP_IMAGE", "\(.*\)")$/\1/p' harness/cli.py)}"
[[ -n "$image" ]] || { echo "Cannot identify the tool image."; exit 1; }
small="silico-analog:1"
# One line per item, with the exact fix under anything that is not ready.
item() {
    printf '  %-8s %s\n' "$1" "$2"
    if [[ -n ${3:-} ]]; then printf '           Fix: %s\n' "$3"; fi
}
fix_for() {
    case "$1" in
        git) (( mac )) && echo "brew install git" || echo "sudo apt install git, or see https://git-scm.com/downloads" ;;
        uv) (( mac )) && echo "brew install uv" || echo "curl -LsSf https://astral.sh/uv/install.sh | sh" ;;
        docker) (( mac )) && echo "brew install --cask docker, then open Docker Desktop" || echo "see https://docs.docker.com/engine/install/" ;;
        gitleaks) (( mac )) && echo "brew install gitleaks" || echo "see https://github.com/gitleaks/gitleaks#installing (8.24 or newer)" ;;
    esac
}
# Git as the runs see it: they get these variables only, so a name given in GIT_AUTHOR_NAME does not count.
run_git() {
    (cd / && env -i HOME="${HOME:-}" USER="${USER:-}" LOGNAME="${LOGNAME:-}" PATH="$PATH" \
        ${XDG_CONFIG_HOME:+XDG_CONFIG_HOME="$XDG_CONFIG_HOME"} git "$@") >/dev/null 2>&1
}
# A build of Gitleaks from source may not know its version. That one is accepted.
old_gitleaks() {
    [[ $(gitleaks version 2>/dev/null) =~ ^v?([0-9]+)\.([0-9]+) ]] || return 1
    (( BASH_REMATCH[1] < 8 || (BASH_REMATCH[1] == 8 && BASH_REMATCH[2] < 24) ))
}
echo "Checking this computer. Nothing is installed or downloaded by this check."
failed=0
for cmd in git uv docker gitleaks; do
    if have "$cmd"; then
        if [[ $cmd == gitleaks ]] && old_gitleaks; then
            item missing "gitleaks 8.24 or newer (this one is older)" "$( (( mac )) && echo "brew upgrade gitleaks" || fix_for gitleaks )"
            failed=1
            continue
        fi
        item ready "$cmd"
    else
        item missing "$cmd" "$(fix_for "$cmd")"
        failed=1
    fi
done
if have git; then
    identity='git config --global user.name "Your Name" && git config --global user.email you@example.com'
    if run_git -c user.useConfigOnly=true var GIT_AUTHOR_IDENT && run_git -c user.useConfigOnly=true var GIT_COMMITTER_IDENT; then
        item ready "Git name and email"
    elif run_git var GIT_AUTHOR_IDENT && run_git var GIT_COMMITTER_IDENT; then
        item ready "Git name and email (guessed)"
        echo "           Git takes them from the account and name of this computer, and the history of each run keeps them."
        echo "           To choose your own: $identity"
    else
        item missing "Git name and email" "$identity"
        failed=1
    fi
fi
pull=0
if have docker; then
    if ! docker info >/dev/null 2>&1; then
        if (( mac )); then
            item missing "Docker engine" "open Docker Desktop, or the Docker app you use, wait until it reports running, then check again"
        else
            item missing "Docker engine" "sudo systemctl start docker, and add your user to the docker group"
        fi
        failed=1
    else
        item ready "Docker engine"
        read -r cpus memory < <(docker info --format '{{.NCPU}} {{.MemTotal}}' 2>/dev/null) || true
        if [[ ${cpus:-} =~ ^[0-9]+$ ]] && (( cpus > 0 && cpus < 4 )); then
            item missing "4 CPUs for Docker (it has $cpus)" "give Docker 4 CPUs or more in its settings. Each test asks for 4, and Docker refuses to start it with fewer"
            failed=1
        fi
        if [[ ${memory:-} =~ ^[0-9]+$ ]] && (( memory > 0 && memory < 7000000000 )); then
            item note "Docker has $(( memory / 1000000000 )) GB of memory. A test may use up to 8 GB, and a large one can stop without it."
        fi
        # The tools write into private folders of this account. Docker Desktop adapts the owner. With an engine on Linux they run as
        # this account (user_flags in harness/cli.py), which does not help root or an engine that moves the user ids.
        if (( ! mac )); then
            engine=$(docker info --format '{{.OperatingSystem}} {{.SecurityOptions}}' 2>/dev/null) || engine=""
            moved=""
            if [[ $engine == *rootless* ]]; then moved="a rootless Docker"; elif [[ $engine == *name=userns* ]]; then moved="a Docker that remaps user ids"; fi
            if [[ $engine != *"Docker Desktop"* ]] && [[ $(id -u) == 0 || -n $moved || ( -z $engine && $(id -u) != 1000 ) ]]; then
                item note "The tool containers run as user 1000 and this account is $(id -u)${moved:+, with $moved}. Tests probably cannot write their results."
                echo "           Use a normal account, not root, and a Docker that is not rootless and does not remap user ids. See docs/release/INSTALLATION_MATRIX.md"
            fi
        fi
        if docker image inspect "$image" >/dev/null 2>&1 || docker image inspect "$small" >/dev/null 2>&1; then
            item ready "Simulation image"
        else
            item missing "Simulation image" "bash scripts/start.sh"
            echo "           It asks first: all chip tools (11.5 GB), circuit simulation only (0.5 GB), or later."
            pull=1
        fi
    fi
fi
if command -v pdftotext >/dev/null; then
    item ready "pdftotext (optional)"
else
    item optional "pdftotext" "$( (( mac )) && echo "brew install poppler" || echo "sudo apt install poppler-utils" )"
    echo "           Only PDF import needs it. Text and Markdown work without it."
fi
echo
if (( failed )); then
    echo "Not ready. Apply each Fix above, then run bash scripts/start.sh --check again."
    if (( mac )) && ! have brew; then
        echo "The fixes with brew need Homebrew, which is not installed. Get it from https://brew.sh, or use the installer of each tool."
    fi
    echo "For papers only, use bash scripts/start.sh --research. It skips Git, Docker and the image."
    exit 1
fi
if [[ ${1:-} == --check ]]; then
    if (( pull )); then
        echo "Almost ready. Only the simulation image is missing. Run bash scripts/start.sh to choose the tools and start Studio."
        exit 1
    fi
    echo "Ready. Run bash scripts/start.sh to start Studio."
    exit 0
fi
# --open takes a free port. The others use a fixed one.
if [[ ${1:-} != --open || -n ${SILICO_PORT:-} ]]; then port_for 8765 "${1:-}"; else port=0; fi
if (( pull )) && [[ ${1:-} != --yes ]]; then
    echo "Setup will install the Python environment. Choose the simulation tools:"
    echo "  1  All chip tools: analog, RF, digital and layout. 11.5 GB, downloaded."
    echo "  2  Circuit simulation only: analog and RF, without layout. 0.5 GB, built here in a few minutes."
    echo "  3  Later. Studio opens now, and Tools, Packages installs them when you need them."
    if ! read -r -p "Choose 1, 2 or 3 (anything else stops): " answer; then
        echo
        echo "No answer, so nothing was installed. Without a keyboard use bash scripts/start.sh --yes, which downloads all chip tools."
        exit 1
    fi
    if [[ "$answer" != [123] ]]; then echo "Stopped. Nothing was installed."; exit 1; fi
fi
if uv sync; then
    run=(uv run --no-sync python)
else
    python=$(find_python) || python=""
    echo
    if [[ -z $python ]]; then
        echo "The Python environment was not installed. The lines above say why."
        echo "Connect to the Internet and try again, or install Python 3.11 or newer."
        exit 1
    fi
    echo "The Python environment was not installed. The lines above say why. Studio starts without it."
    echo "For the optional database log, run uv run --extra postgres chip loop with --postgres."
    run=("$python" -B)
fi
if (( pull )); then
    fetched=1
    case "${answer:-1}" in
        1) docker pull "$image" || fetched=0 ;;
        2) bash scripts/setup-analog.sh || fetched=0 ;;
    esac
    if (( ! fetched )); then
        echo "The simulation tools were not installed. The lines above say why."
        echo "Run bash scripts/start.sh again to retry, or choose 3 there to open Studio without them."
        exit 1
    fi
fi
# Without simulation tools the check reports them missing, which is what was chosen.
"${run[@]}" -m harness.doctor || [[ "${answer:-}" == 3 ]]
if [[ ${1:-} == --lab ]]; then bash scripts/setup-lab.sh; fi
if [[ ${1:-} == --open ]]; then
    export SILICO_OPEN=1
else
    echo "Open http://127.0.0.1:$port/#welcome to start."
fi
exec "${run[@]}" -c "$entry" ui --port "$port"
