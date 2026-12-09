"""Import Smart City / Chicago Property Map KML for coords + broker-status overlays.

Does not invent unit inventory. Pins and broker folders only.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

from .geocode_registry import COORDS_PATH, _load_coords, _save_coords
from .registry import load_registry, normalized

KML_NS = {'k': 'http://www.opengis.net/kml/2.2'}
DATA_DIR = Path(__file__).resolve().parents[1] / 'data'
DEFAULT_KML = DATA_DIR / 'chicago-property-map.kml'
OVERLAY_PATH = DATA_DIR / 'property-map-overlay.json'

FOLDER_STATUS = {
    'working with brokers': 'works_with_brokers',
    'does not pay (subject to change)': 'does_not_pay',
    'flats* (some work with brokers)': 'flats_partial',
    'group fox (50% - always confirm)': 'group_fox',
    'horizon realty group (100% - always confirm)': 'horizon',
    'mac': 'mac',
    'unconfirmed/changes often': 'unconfirmed',
}

_overlay_cache: dict | None = None


def name_key(s: str) -> str:
    s = (s or '').casefold()
    s = s.replace('*', ' ')
    s = re.sub(r'[^a-z0-9]+', ' ', s)
    s = re.sub(r'\b(apartments?|residences?|residence|the|at|llc|lp|by|managed|pre leasing center)\b', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()


def _strip_html(text: str) -> str:
    if not text:
        return ''
    text = re.sub(r'(?is)<br\s*/?>', '\n', text)
    text = re.sub(r'(?s)<[^>]+>', ' ', text)
    text = re.sub(r'&nbsp;', ' ', text)
    text = re.sub(r'&amp;', '&', text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text[:400]


def parse_kml(path: Path = DEFAULT_KML) -> list[dict]:
    """Return placemarks: name, folder, lat, lng, notes, broker_status."""
    root = ET.parse(path).getroot()
    out = []
    for folder in root.findall('.//k:Folder', KML_NS):
        folder_name = (folder.findtext('k:name', default='', namespaces=KML_NS) or '').strip()
        status = FOLDER_STATUS.get(folder_name.casefold(), 'other')
        for pm in folder.findall('k:Placemark', KML_NS):
            name = (pm.findtext('k:name', default='', namespaces=KML_NS) or '').strip()
            if not name:
                continue
            coords = (pm.findtext('.//k:coordinates', default='', namespaces=KML_NS) or '').strip()
            parts = coords.split(',')
            if len(parts) < 2:
                continue
            try:
                lng, lat = float(parts[0]), float(parts[1])
            except ValueError:
                continue
            desc = pm.findtext('k:description', default='', namespaces=KML_NS) or ''
            out.append({
                'name': name,
                'folder': folder_name,
                'broker_status': status,
                'lat': lat,
                'lng': lng,
                'notes': _strip_html(desc),
                'name_key': name_key(name),
            })
    return out


def _best_registry_match(placemark: dict, by_key: dict[str, list], all_keys: list[str]) -> tuple[dict | None, str]:
    key = placemark['name_key']
    if not key:
        return None, 'none'
    if key in by_key:
        return by_key[key][0], 'exact'
    tokens = set(key.split())
    if len(tokens) < 2:
        return None, 'none'
    best = None
    best_score = 0.0
    for pk in all_keys:
        pt = set(pk.split())
        if not pt:
            continue
        overlap = len(tokens & pt) / max(len(tokens), len(pt))
        if overlap > best_score:
            best_score = overlap
            best = pk
    if best is not None and best_score >= 0.75 and best in by_key:
        return by_key[best][0], f'fuzzy:{best_score:.2f}'
    return None, 'none'


def build_overlay(*, kml_path: Path = DEFAULT_KML, registry=None) -> dict:
    """Match KML placemarks to registry properties; write overlay + merge coords."""
    registry = registry or load_registry()
    placemarks = parse_kml(kml_path)
    by_key: dict[str, list] = {}
    for p in registry['properties']:
        k = name_key(p.get('name') or '')
        if not k:
            continue
        by_key.setdefault(k, []).append(p)
    all_keys = list(by_key.keys())

    by_property_id = {}
    unmatched = []
    match_counts = {'exact': 0, 'fuzzy': 0, 'none': 0}
    for pm in placemarks:
        prop, how = _best_registry_match(pm, by_key, all_keys)
        if not prop:
            match_counts['none'] += 1
            unmatched.append({
                'name': pm['name'],
                'folder': pm['folder'],
                'lat': pm['lat'],
                'lng': pm['lng'],
                'broker_status': pm['broker_status'],
            })
            continue
        kind = 'exact' if how == 'exact' else 'fuzzy'
        match_counts[kind] += 1
        pid = prop['id']
        # Prefer first exact match; allow fuzzy only if slot empty.
        if pid in by_property_id and by_property_id[pid].get('match') == 'exact':
            continue
        by_property_id[pid] = {
            'lat': pm['lat'],
            'lng': pm['lng'],
            'kml_name': pm['name'],
            'folder': pm['folder'],
            'broker_status': pm['broker_status'],
            'notes': pm['notes'],
            'match': kind,
            'registry_name': prop.get('name'),
        }

    # Merge KML coords into property-coords sidecar (fill gaps + refresh from map).
    coords = _load_coords()
    coords_updated = 0
    for pid, row in by_property_id.items():
        prev = coords.get(pid) or {}
        # Always prefer KML pin when present — broker map is curated.
        coords[pid] = {
            **prev,
            'lat': row['lat'],
            'lng': row['lng'],
            'label': prev.get('label') or row.get('kml_name'),
            'address': prev.get('address') or '',
            'source': 'chicago_property_map_kml',
        }
        coords_updated += 1
    _save_coords(coords)

    overlay = {
        'schema_version': '1.0.0',
        'kind': 'property_map_overlay',
        'imported_at': datetime.now(timezone.utc).isoformat(),
        'source': {
            'filename': kml_path.name,
            'placemarks': len(placemarks),
        },
        'match_counts': match_counts,
        'matched_properties': len(by_property_id),
        'by_property_id': by_property_id,
        'unmatched': unmatched,
        'coords_updated': coords_updated,
        'limitations': [
            'KML is a broker cooperation map — not vacant-unit inventory.',
            'Commission folders change; always confirm with the building.',
            'Coords enrich map pins; beds/price still require availability scrape.',
        ],
    }
    OVERLAY_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = OVERLAY_PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(overlay, indent=2, ensure_ascii=False) + '\n')
    tmp.replace(OVERLAY_PATH)
    global _overlay_cache
    _overlay_cache = overlay
    return overlay


def _load_overlay() -> dict:
    global _overlay_cache
    if _overlay_cache is not None:
        return _overlay_cache
    if not OVERLAY_PATH.exists():
        _overlay_cache = {'by_property_id': {}}
        return _overlay_cache
    try:
        _overlay_cache = json.loads(OVERLAY_PATH.read_text())
    except (OSError, json.JSONDecodeError):
        _overlay_cache = {'by_property_id': {}}
    return _overlay_cache


def overlay_for_property(prop: dict) -> dict | None:
    """Return map overlay row for a registry property, if imported."""
    data = _load_overlay()
    hit = (data.get('by_property_id') or {}).get(prop.get('id') or '')
    return hit if hit else None


def attach_map_overlay(prop: dict) -> dict:
    """Attach lat/lng + broker_status from KML overlay onto a property dict."""
    hit = overlay_for_property(prop)
    if not hit:
        return prop
    out = {**prop}
    if out.get('lat') is None and hit.get('lat') is not None:
        out['lat'] = hit['lat']
        out['lng'] = hit['lng']
    elif hit.get('lat') is not None:
        # Prefer curated KML pins over sparse geocode when both exist.
        out['lat'] = hit['lat']
        out['lng'] = hit['lng']
    out['broker_status'] = hit.get('broker_status')
    out['broker_folder'] = hit.get('folder')
    if hit.get('notes'):
        out['broker_notes'] = hit['notes']
    out['map_source'] = 'chicago_property_map_kml'
    return out
