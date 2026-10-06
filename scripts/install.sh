#!/usr/bin/env bash
set -euo pipefail
cd /workspace/REXS
UV_CACHE_DIR=/workspace/.cache/uv uv sync --locked
.venv/bin/python scripts/import_properties.py
