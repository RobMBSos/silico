set -eu
cd /out
exec python3 /recipes/geometry.py "$1"
