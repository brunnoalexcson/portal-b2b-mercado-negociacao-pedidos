#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose -f compose.demo.yml up -d --build --wait gateway console
docker compose -f compose.demo.yml run --build --rm --no-deps popular python demo/apresentar.py "$@"
