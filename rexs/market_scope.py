"""Limit inventory search to City of Chicago buildings only."""
import re
from functools import lru_cache

from .registry import load_registry, normalized

# Normalized municipality labels that are never Chicago proper, even if a row
# is mis-tagged with a Chicago address or shares a neighborhood-looking name.
_FORCE_EXCLUDE = {
    normalized(x)
    for x in (
        'Oak Park',
        'Evanston',
        'Cicero',
        'Berwyn',
        'Skokie',
        'Naperville',
        'Des Plaines',
        'Schaumburg',
        'Aurora',
        'Elmhurst',
        'Lombard',
        'Wheaton',
        'Glenview',
        'Arlington Heights',
        'Palatine',
        'Wheeling',
        'Waukegan',
        'Elgin',
        'Hoffman Estates',
        'Woodridge',
        'Vernon Hills',
        'Bloomingdale',
        'Mt Prospect',
        'Mount Prospect',
        'Oswego',
        'DeKalb',
        'Portage',
        'Valparaiso',
        'Merrillville',
        'Hammond',
        'Gary',
        'Munster',
        'Highland',
        'Schererville',
        'Crown Point',
        'Chesterton',
        'Griffith',
        'Whiting',
        'Cedar Lake',
        'St John',
        'Saint John',
        'Burns Harbor',
    )
}

_CHI_ADDR = re.compile(
    r'(?:^|,\s*)chicago\s*,\s*il(?:linois)?\b|\bchicago,\s*il\s+\d{5}\b',
    re.I,
)
_NON_CHI_CITY_ADDR = re.compile(
    r',\s*(oak\s*park|evanston|naperville|cicero|berwyn|skokie|des\s*plaines|'
    r'schaumburg|aurora|elmhurst|lombard|valparaiso|merrillville|hammond|gary|'
    r'portage|dekalb|wheaton|glenview)\s*,\s*(il|in)\b',
    re.I,
)


@lru_cache(maxsize=2)
def chicago_neighborhood_labels(registry_mtime_ns=None):
    """Labels that appear on rows with a Chicago city address (excluding suburb names)."""
    del registry_mtime_ns
    labels = set()
    for p in load_registry()['properties']:
        label = (p.get('location_label') or '').strip()
        if not label or normalized(label) in _FORCE_EXCLUDE:
            continue
        city = _city_of(p)
        state = _state_of(p)
        if state and state != 'IL':
            continue
        addr = p.get('address') or ''
        if city == 'chicago' or _CHI_ADDR.search(addr):
            labels.add(label)
    return frozenset(labels)


def _labels():
    try:
        from pathlib import Path
        from .registry import REGISTRY_PATH
        mtime = Path(REGISTRY_PATH).stat().st_mtime_ns
        return chicago_neighborhood_labels(mtime)
    except (OSError, ValueError, KeyError):
        return frozenset({
            'River North', 'West Loop', 'South Loop', 'The Loop', 'Streeterville',
            'Gold Coast', 'Old Town', 'Lincoln Park', 'Lakeview', 'Wicker Park',
            'Logan Square', 'River West', 'West Town', 'Uptown', 'Hyde Park',
        })


def _city_of(property_row) -> str:
    city = (property_row.get('city_from_address') or '').strip().casefold()
    if city:
        return city
    addr = property_row.get('address') or ''
    m = re.search(r'(?:^|,\s*)([^,]+),\s*([A-Z]{2})\s+\d{5}', addr, re.I)
    if m:
        return m.group(1).strip().casefold()
    if _CHI_ADDR.search(addr):
        return 'chicago'
    return ''


def _state_of(property_row) -> str:
    state = (property_row.get('state_from_address') or '').strip().upper()
    if state:
        return state
    addr = property_row.get('address') or ''
    m = re.search(r',\s*([A-Z]{2})\s+\d{5}', addr)
    if m:
        return m.group(1).upper()
    return ''


def is_chicago_proper(property_row):
    """True only for buildings in the City of Chicago (not suburbs / Indiana)."""
    state = _state_of(property_row)
    if state and state != 'IL':
        return False

    city = _city_of(property_row)
    label = (property_row.get('location_label') or '').strip()
    addr = property_row.get('address') or ''

    # Suburb / Indiana municipality labels never count unless the address city is Chicago.
    if label and normalized(label) in _FORCE_EXCLUDE and city != 'chicago' and not _CHI_ADDR.search(addr):
        return False

    if city == 'chicago':
        return True

    if _NON_CHI_CITY_ADDR.search(addr):
        return False
    if _CHI_ADDR.search(addr):
        return True

    # Last resort: known Chicago neighborhood label and no conflicting city/state.
    if not city and label and normalized(label) not in _FORCE_EXCLUDE and label in _labels():
        return True
    return False


def is_explicit_suburb_focus(property_row, focus_labels):
    """Kept for tests/tools; inventory shortlist no longer uses suburb opt-in."""
    focus_n = {normalized(x) for x in (focus_labels or []) if x}
    if not focus_n:
        return False
    city = _city_of(property_row)
    label = (property_row.get('location_label') or '').strip()
    if city and normalized(city) in focus_n and city != 'chicago':
        return True
    if label and normalized(label) in focus_n and not is_chicago_proper(property_row):
        if normalized(label) not in {normalized(x) for x in _labels()}:
            return True
    return False


def in_search_market(property_row, focus_labels=None):
    """Chicago proper only. Suburbs / Indiana never pass inventory shortlist."""
    del focus_labels  # suburbs are not part of the search market anymore
    return is_chicago_proper(property_row)


def filter_focus_to_chicago(focus_labels):
    """Keep only City of Chicago neighborhood labels."""
    chi = {normalized(x) for x in _labels()}
    out = []
    seen = set()
    for name in focus_labels or []:
        key = normalized(name)
        if key in _FORCE_EXCLUDE or key not in chi:
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append(name)
    return out


def filter_focus_to_market(focus_labels, *, allow_explicit_suburbs=False):
    """Compatibility wrapper — inventory is Chicago-only."""
    del allow_explicit_suburbs
    return filter_focus_to_chicago(focus_labels)
