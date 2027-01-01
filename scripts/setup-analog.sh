#!/usr/bin/env bash
# Send only the recipe to the builder. Workspace designs stay on the host.
set -euo pipefail
cd "$(dirname "$0")/.."
docker buildx build --resource cpu-quota=400000 --load -t silico-analog:1 - <docker/analog.Dockerfile
