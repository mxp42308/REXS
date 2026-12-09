"""Offline batch geocode of registry addresses into a sidecar coords file.

Keeps property-registry.json as a pure workbook import (no lat/lng mutation).
"""
from __future__ import annotations

import json
from pathlib import Path

from .geocode import geocode_one
from .registry import REGISTRY_PATH, load_registry

COORDS_PATH = Path(__file__).resolve().parents[1] / 'data' / 'property-coords.json'
_coords_cache: dict | None = None


def _load_coords() -> dict:
    global _coords_cache
    if _coords_cache is not None:
        return _coords_cache
    if not COORDS_PATH.exists():
        _coords_cache = {}
        return _coords_cache
    try:
        _coords_cache = json.loads(COORDS_PATH.read_text())
    except (OSError, json.JSONDecodeError):
        _coords_cache = {}
    return _coords_cache


def _save_coords(data: dict):
    global _coords_cache
    COORDS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = COORDS_PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=0, sort_keys=True) + '\n')
    tmp.replace(COORDS_PATH)
    _coords_cache = data


def coords_for_property(prop: dict) -> dict | None:
    """Return {lat,lng,label} for a property from the sidecar, if present."""
    data = _load_coords()
    hit = data.get(prop.get('id') or '')
    if hit and hit.get('lat') is not None:
        return hit
    return None


def enrich_registry_coords(*, limit=None, path=REGISTRY_PATH):
    """Geocode addresses missing from the sidecar. Idempotent. Nominatim 1 req/s."""
    registry = load_registry(path)
    coords = _load_coords()
    updated = 0
    skipped = 0
    failed = 0
    props = registry['properties']
    if limit is not None:
        props = props[: int(limit)]
    for p in props:
        pid = p['id']
        if coords.get(pid) and coords[pid].get('lat') is not None:
            skipped += 1
            continue
        addr = p.get('address')
        if not addr:
            failed += 1
            continue
        hit = geocode_one(addr)
        if not hit:
            failed += 1
            continue
        coords[pid] = {
            'lat': hit['lat'],
            'lng': hit['lng'],
            'label': hit.get('label'),
            'address': addr,
        }
        updated += 1
    if updated:
        _save_coords(coords)
    return {'updated': updated, 'skipped': skipped, 'failed': failed, 'total': len(registry['properties']), 'coords_path': str(COORDS_PATH)}
