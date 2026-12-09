#!/usr/bin/env python3
"""Import Chicago Property Map.kml → overlay + property-coords sidecar."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from rexs.property_map_kml import DEFAULT_KML, OVERLAY_PATH, build_overlay  # noqa: E402


def main():
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_KML
    if not src.exists():
        raise SystemExit(f'KML not found: {src}')
    overlay = build_overlay(kml_path=src)
    mc = overlay['match_counts']
    print(
        f"imported {overlay['source']['placemarks']} placemarks → "
        f"{overlay['matched_properties']} registry matches "
        f"(exact={mc['exact']} fuzzy={mc['fuzzy']} unmatched={mc['none']})"
    )
    print(f'overlay: {OVERLAY_PATH}')
    print(f"coords updated: {overlay['coords_updated']}")


if __name__ == '__main__':
    main()
