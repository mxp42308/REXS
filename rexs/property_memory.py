"""Persistent per-property scrape memory so later searches can hit without re-browsing.

Stores a compact profile (rent bands by beds, unit count, specials) plus the last
unit snapshot. Fresh scrapes still win via scrape_cache; this is the longer-lived
fallback and prioritization signal.
"""
from __future__ import annotations

import json
import time
from tempfile import NamedTemporaryFile
from collections import defaultdict
from pathlib import Path

MEMORY_DIR = Path(__file__).resolve().parents[1] / 'data' / 'property-memory'
# Keep profiles for a week; specials inside may be older — UI/score already treat confidence.
MEMORY_TTL = 7 * 24 * 3600


def _path(property_id: str) -> Path:
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    safe = ''.join(c if c.isalnum() or c in '-_' else '_' for c in (property_id or 'unknown'))[:80]
    return MEMORY_DIR / f'{safe}.json'


def summarize_units(units) -> dict:
    by_beds = defaultdict(list)
    rents = []
    for u in units or []:
        rent = u.get('rent_min')
        if rent is None:
            continue
        rents.append(float(rent))
        beds = u.get('bedrooms')
        key = 'unknown' if beds is None else str(int(beds))
        by_beds[key].append(float(rent))
    bed_stats = {}
    for k, vals in by_beds.items():
        bed_stats[k] = {
            'count': len(vals),
            'min': round(min(vals), 2),
            'max': round(max(vals), 2),
            'avg': round(sum(vals) / len(vals), 2),
        }
    return {
        'unit_count': len(units or []),
        'priced_count': len(rents),
        'rent_min': round(min(rents), 2) if rents else None,
        'rent_max': round(max(rents), 2) if rents else None,
        'rent_avg': round(sum(rents) / len(rents), 2) if rents else None,
        'by_bedrooms': bed_stats,
    }


def save_memory(property_id: str, *, prop: dict, units, specials, complete=False, source_url=None) -> dict:
    profile = {
        'property_id': property_id,
        'cached_at': time.time(),
        'complete': complete,
        'source_url': source_url,
        'name': (prop or {}).get('name'),
        'location_label': (prop or {}).get('location_label'),
        'address': (prop or {}).get('address'),
        'website_url': (prop or {}).get('website_url'),
        'maps_url': (prop or {}).get('maps_url'),
        'lat': (prop or {}).get('lat'),
        'lng': (prop or {}).get('lng'),
        'city_from_address': (prop or {}).get('city_from_address'),
        'state_from_address': (prop or {}).get('state_from_address'),
        'summary': summarize_units(units),
        'specials': list(specials or [])[:8],
        'units': list(units or []),
    }
    path = _path(property_id)
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as file:
        pending = Path(file.name)
        try:
            file.write(json.dumps(profile, ensure_ascii=False) + '\n')
            file.close()
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)
    return profile


def load_memory(property_id: str, *, ttl: int = MEMORY_TTL) -> dict | None:
    path = _path(property_id)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    if not data.get('units') and data.get('complete') is not True:
        return None
    age = time.time() - float(data.get('cached_at') or 0)
    if age > ttl:
        return None
    data['_age_s'] = age
    return data


def likely_fit_score(summary: dict, criteria) -> float:
    """0–1 rough prior: does remembered rent/beds look compatible with the brief?"""
    if not summary:
        return 0.35
    score = 0.4
    beds_wanted = {u.bedrooms for u in (criteria.unit_options or [])}
    by_beds = summary.get('by_bedrooms') or {}
    if beds_wanted:
        if any(str(b) in by_beds for b in beds_wanted):
            score += 0.25
        elif 'unknown' in by_beds:
            score += 0.05
        else:
            score -= 0.15
    budget = criteria.budget
    ceiling = budget.maximum.value if budget.maximum and budget.maximum.value is not None else None
    target = budget.target.value if budget.target and budget.target.value is not None else None
    rent = summary.get('rent_min')
    if rent is not None and (ceiling is not None or target is not None):
        cap = ceiling if ceiling is not None else (target * 1.15 if target else None)
        if cap is not None and rent <= cap:
            score += 0.3
        elif cap is not None and rent <= cap * 1.2:
            score += 0.1
        else:
            score -= 0.2
    elif summary.get('unit_count'):
        score += 0.05
    return max(0.0, min(1.0, score))


def prioritize_properties(props: list[dict], criteria) -> list[dict]:
    """Likely hits first; hard-over-budget memories last (or skipped at scrape time)."""
    from .budget_gate import memory_clearly_over_budget

    scored = []
    for p in props:
        mem = load_memory(p['id'])
        if mem and memory_clearly_over_budget(mem, criteria):
            scored.append((2, 0, p))  # known too expensive — scrape last / skip fast
            continue
        if mem and (mem.get('units') or mem.get('summary', {}).get('unit_count')):
            prior = likely_fit_score(mem.get('summary') or {}, criteria)
            age = float(mem.get('_age_s') or MEMORY_TTL)
            freshness = 1.0 - min(1.0, age / MEMORY_TTL)
            scored.append((0, -(prior * 0.7 + freshness * 0.3), p))
        else:
            scored.append((1, 0, p))  # never seen — middle priority
    scored.sort(key=lambda x: (x[0], x[1], (x[2].get('name') or '').casefold()))
    return [p for _, _, p in scored]
