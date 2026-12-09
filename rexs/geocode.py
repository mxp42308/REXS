"""Address → lat/lng with on-disk cache. Uses OpenStreetMap Nominatim (1 req/sec)."""
import json
import os
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .registry import normalized

CACHE_PATH = Path(__file__).resolve().parents[1] / 'data' / 'geocode-cache.json'
USER_AGENT = 'REXS/0.1 (apartment search brief; local tool)'
_min_interval = 1.05
_last_call = 0.0
_lock_cache = None


def _load_cache():
    global _lock_cache
    if _lock_cache is not None:
        return _lock_cache
    if CACHE_PATH.exists():
        try:
            _lock_cache = json.loads(CACHE_PATH.read_text())
        except (OSError, json.JSONDecodeError):
            _lock_cache = {}
    else:
        _lock_cache = {}
    return _lock_cache


def _save_cache():
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(json.dumps(_load_cache(), indent=0, sort_keys=True) + '\n')


def geocode_one(address: str):
    """Return {lat, lng, label} or None."""
    if not address or not str(address).strip():
        return None
    key = normalized(address)
    cache = _load_cache()
    if key in cache:
        hit = cache[key]
        return hit if hit else None

    global _last_call
    wait = _min_interval - (time.monotonic() - _last_call)
    if wait > 0:
        time.sleep(wait)

    qs = urlencode({
        'q': address.strip(),
        'format': 'jsonv2',
        'limit': 1,
        'countrycodes': 'us',
    })
    req = Request(
        'https://nominatim.openstreetmap.org/search?' + qs,
        headers={'User-Agent': USER_AGENT, 'Accept': 'application/json'},
        method='GET',
    )
    try:
        _last_call = time.monotonic()
        with urlopen(req, timeout=20) as resp:
            rows = json.loads(resp.read().decode('utf-8'))
    except Exception:
        cache[key] = None
        _save_cache()
        return None

    if not rows:
        cache[key] = None
        _save_cache()
        return None

    row = rows[0]
    out = {
        'lat': float(row['lat']),
        'lng': float(row['lon']),
        'label': row.get('display_name') or address.strip(),
    }
    cache[key] = out
    _save_cache()
    return out


def geocode_many(addresses):
    """Geocode unique addresses; preserve input order of unique keys."""
    seen, ordered = set(), []
    for a in addresses or []:
        if not a or not str(a).strip():
            continue
        k = normalized(a)
        if k in seen:
            continue
        seen.add(k)
        ordered.append(str(a).strip())
    results = {}
    for a in ordered:
        results[a] = geocode_one(a)
    return results
