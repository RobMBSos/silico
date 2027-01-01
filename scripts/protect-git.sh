#!/bin/sh
# Install local checks without modifying the user's global hooks.
set -eu
cd "$(git rev-parse --show-toplevel)"
scanner=$(command -v gitleaks) || { echo 'Install Gitleaks v8.24+ first.' >&2; exit 1; }
dest=$(git rev-parse --path-format=absolute --git-common-dir)/chip-hooks
old=$(git rev-parse --path-format=absolute --git-path hooks)
mkdir -p "$dest"
if [ "$old" != "$dest" ]; then
    for hook in "$old"/*; do
        [ -f "$hook" ] && [ -x "$hook" ] || continue
        case "${hook##*/}" in
            *.sample) continue ;;
            pre-commit|pre-push) echo "Preserve your existing $hook before installation." >&2; exit 1 ;;
        esac
        ln -sf "$hook" "$dest/"
    done
fi
ln -sf "$scanner" "$dest/gitleaks"
cat > "$dest/pre-commit" <<'HOOK'
#!/bin/sh
set -eu
"$(dirname "$0")/gitleaks" git --staged --redact=100 --no-banner
HOOK
cat > "$dest/pre-push" <<'HOOK'
#!/bin/sh
set -eu
while read -r local_ref local_sha remote_ref remote_sha; do
    case "$local_sha" in *[!0]*) ;; *) continue ;; esac
    # Scan all ancestors for a new ref or an unknown remote tip.
    range=$local_sha
    if git cat-file -e "$remote_sha^{commit}" 2>/dev/null; then
        range=$remote_sha..$local_sha
    fi
    "$(dirname "$0")/gitleaks" git --log-opts="$range" --redact=100 --no-banner
done
HOOK
chmod 700 "$dest/pre-commit" "$dest/pre-push"
git config --local core.hooksPath "$dest"
echo "Local staged and outgoing history checks enabled in $dest"
