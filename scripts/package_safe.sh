#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
out=${1:-"$root/../REXS-dist-$(date +%Y%m%d).zip"}
case "$out" in
  /*) ;;
  *) out="$PWD/$out" ;;
esac
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT HUP INT TERM
cd "$root"
zip -q -r "$stage/rexs.zip" . \
  -x './.env' './.env.*' './.venv/*' './.git/*' \
  '*/__pycache__/*' './.pytest_cache/*' './.audit/*' \
  './data/scrape-cache/*' './data/property-memory/*' \
  './data/geocode-cache.json' './.playwright-browsers/*' \
  './browsers/*' './artifacts/*' '*.zip' '*.DS_Store'
zip -q "$stage/rexs.zip" .env.example
mv "$stage/rexs.zip" "$out"
echo "$out"
