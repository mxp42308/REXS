#!/usr/bin/env bash
set -euo pipefail
cd /workspace/REXS
exec .venv/bin/python -m uvicorn rexs.app:app --host 127.0.0.1 --port 8000
