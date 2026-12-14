#!/usr/bin/env bash
# Build the three images (democo-services:dev, democo-web:dev,) and save them to .build/democo-images.tar.gz,
# for a cluster without a registry (import it with `k3s ctr -n k8s.io images import`).
# DOCKER="sudo docker" when your user may not use the Docker socket.
set -euo pipefail
cd "$(dirname "$0")/.."
DOCKER=${DOCKER:-docker}
python3 scripts/render_services.py
$DOCKER build -q -t democo-services:dev services
$DOCKER build -q -t democo-web:dev web
mkdir -p .build
$DOCKER save democo-services:dev democo-web:dev | gzip -1 > .build/democo-images.tar.gz
ls -lh .build/democo-images.tar.gz
