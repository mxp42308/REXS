"""Disk TTL cache for property scrapes (units vs specials refresh rates)."""
import hashlib
import json
import time
from pathlib import Path

CACHE_DIR = Path(__file__).resolve().parents[1] / 'data' / 'scrape-cache'
# Fresh scrape reuse — skip the browser entirely when still warm.
UNITS_TTL = 24 * 3600
SPECIALS_TTL = 6 * 3600


def _key(property_id: str, url: str) -> str:
    raw = f'{property_id}|{url}'.encode()
    return hashlib.sha256(raw).hexdigest()[:40]


def _path(kind: str, property_id: str, url: str) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR / f'{kind}_{_key(property_id, url)}.json'


def get_cached(kind: str, property_id: str, url: str, ttl: int):
    path = _path(kind, property_id, url)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    if time.time() - float(data.get('cached_at') or 0) > ttl:
        return None
    return data.get('payload')


def set_cached(kind: str, property_id: str, url: str, payload):
    path = _path(kind, property_id, url)
    path.write_text(json.dumps({'cached_at': time.time(), 'payload': payload}, ensure_ascii=False) + '\n')


def get_units(property_id, url):
    return get_cached('units', property_id, url, UNITS_TTL) or None


def set_units(property_id, url, payload):
    set_cached('units', property_id, url, payload)


def get_specials(property_id, url):
    return get_cached('specials', property_id, url, SPECIALS_TTL)


def set_specials(property_id, url, payload):
    set_cached('specials', property_id, url, payload)
