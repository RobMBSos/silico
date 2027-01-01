#!/usr/bin/env bash
# Send only the recipe to the builder. Workspace designs stay on the host.
set -euo pipefail
cd "$(dirname "$0")/.."
docker build -t silico-photonics:1 - <docker/photonic.Dockerfile
