"""Map free-text location spans onto the property-registry neighborhood labels."""
import re
from functools import lru_cache

from .candidates import registry_location_labels
from .registry import normalized

# Note-language aliases that should resolve to registry labels.
NOTE_ALIASES = {
    'loop': 'The Loop',
    'theloop': 'The Loop',
    'downtown': 'The Loop',
    'fultonmarket': 'West Loop',
    'fultponmarket': 'West Loop',  # common typo
    'greektown': 'West Loop',
    'rivernorth': 'River North',
    'westloop': 'West Loop',
    'southloop': 'South Loop',
    'oldtown': 'Old Town',
    'goldcoast': 'Gold Coast',
    'lincolnpark': 'Lincoln Park',
    'lakeview': 'Lakeview',
    'wickerpark': 'Wicker Park',
    'logansquare': 'Logan Square',
    'streeterville': 'Streeterville',
    'lakeshoreeast': 'Lakeshore East / New Eastside',
    'neweastside': 'Lakeshore East / New Eastside',
    'ravenswood': 'Lincoln Square / Ravenswood',
    'lincolnsquare': 'Lincoln Square / Ravenswood',
    'westtown': 'West Town',
    'riverwest': 'River West',
    'printersrow': 'South Loop',
    'medicaldistrict': 'Medical Center',
}

# Single tokens / phrases that are never housing-location labels by themselves.
BLOCKLIST = {
    'location', 'locations', 'south', 'north', 'east', 'west', 'river', 'park',
    'market', 'street', 'avenue', 'looking', 'moving', 'wants', 'works', 'close',
    'near', 'around', 'area', 'areas', 'chicago', 'illinois', 'il', 'mid', 'lux',
    'unit', 'laundry', 'state', 'place', 'building', 'home', 'apartment',
}


@lru_cache(maxsize=1)
def _label_index():
    labels = list(registry_location_labels())
    by_norm = {}
    for label in labels:
        by_norm.setdefault(normalized(label), label)
        if label.casefold().startswith('the '):
            by_norm.setdefault(normalized(label[4:]), label)
    return labels, by_norm


def resolve_registry_label(name):
    """Return canonical registry label for a note span, or None if not alignable."""
    if not name or not str(name).strip():
        return None
    raw = re.sub(r'\s+', ' ', str(name)).strip(' .,')
    key = normalized(raw)
    if not key or key in BLOCKLIST:
        return None
    _, by_norm = _label_index()
    if key in NOTE_ALIASES:
        alias = NOTE_ALIASES[key]
        return by_norm.get(normalized(alias), alias)
    if key in by_norm:
        return by_norm[key]
    # Prefix / containment against longer registry labels (e.g. "lincoln" → skip; need uniqueness).
    hits = [label for n, label in by_norm.items() if n.startswith(key) or key.startswith(n)]
    # Prefer exact-ish: only auto-accept when a single distinct label remains.
    distinct = sorted({normalized(h): h for h in hits}.values(), key=lambda x: (-len(x), x))
    if len(distinct) == 1 and abs(len(normalized(distinct[0])) - len(key)) <= 4:
        return distinct[0]
    return None


def align_location_records(locations):
    """Rewrite Location models onto registry labels; drop unalignable noise for focus."""
    aligned = []
    seen = set()
    for loc in locations:
        canon = resolve_registry_label(loc.name)
        if loc.role == 'desired':
            if not canon:
                # Keep for review UI as unclear noise, not as a focus driver.
                aligned.append(loc.model_copy(update={'role': 'unclear', 'needs_review': True}))
                continue
            key = normalized(canon)
            if key in seen and loc.role == 'desired':
                # Duplicate desired label — keep highest confidence.
                continue
            seen.add(key)
            aligned.append(loc.model_copy(update={
                'name': canon,
                'needs_review': loc.needs_review or canon.casefold() != loc.name.casefold(),
            }))
            continue
        if canon:
            aligned.append(loc.model_copy(update={'name': canon}))
        else:
            aligned.append(loc)
    return aligned


def desired_registry_labels(locations):
    labels = []
    seen = set()
    for loc in locations:
        if loc.role != 'desired':
            continue
        canon = resolve_registry_label(loc.name) or (loc.name if normalized(loc.name) not in BLOCKLIST else None)
        if not canon:
            continue
        key = normalized(canon)
        if key in seen:
            continue
        seen.add(key)
        labels.append(canon)
    return labels


# Hand-tuned Chicago adjacency for refine toggles (registry label → nearby labels).
NEARBY = {
    'The Loop': ['South Loop', 'West Loop', 'River North', 'Streeterville', 'Lakeshore East / New Eastside'],
    'South Loop': ['The Loop', 'Printers Row', 'Medical Center', 'University Village', 'Prairie Shores / Lake Meadows'],
    'West Loop': ['The Loop', 'River West', 'West Town', 'Fulton Market', 'Greektown'],
    'River North': ['The Loop', 'Streeterville', 'Old Town', 'Gold Coast', 'River West'],
    'Streeterville': ['River North', 'The Loop', 'Gold Coast', 'Lakeshore East / New Eastside'],
    'Gold Coast': ['Old Town', 'Streeterville', 'River North', 'Lincoln Park'],
    'Old Town': ['Gold Coast', 'Lincoln Park', 'River North'],
    'Lincoln Park': ['Old Town', 'Lakeview', 'Gold Coast', 'Lincoln Square / Ravenswood'],
    'Lakeview': ['Lincoln Park', 'Wrigleyville', 'Uptown', 'Roscoe Village'],
    'Wicker Park': ['Bucktown', 'West Town', 'Logan Square', 'Ukrainian Village'],
    'Logan Square': ['Wicker Park', 'Bucktown', 'Avondale', 'Humboldt Park'],
    'River West': ['River North', 'West Loop', 'West Town'],
    'West Town': ['Wicker Park', 'West Loop', 'River West', 'Ukrainian Village'],
    'Hyde Park': ['Kenwood', 'Woodlawn', 'South Shore'],
    'Uptown': ['Lakeview', 'Edgewater', 'Andersonville'],
    'Edgewater': ['Uptown', 'Andersonville', 'Rogers Park'],
}


def nearby_labels(selected):
    """Return registry-aligned nearby neighborhood suggestions for refine toggles."""
    from .market_scope import chicago_neighborhood_labels

    labels, by_norm = _label_index()
    chi = {normalized(x) for x in chicago_neighborhood_labels()}
    selected_canon = []
    for name in selected or []:
        canon = resolve_registry_label(name) or by_norm.get(normalized(name))
        # Refine UI is Chicago-only — drop suburbs / out-of-market labels.
        if canon and normalized(canon) in chi:
            selected_canon.append(canon)
    selected_keys = {normalized(x) for x in selected_canon}
    nearby = []
    seen = set(selected_keys)
    for name in selected_canon:
        seed_is_chicago = normalized(name) in chi
        for cand in NEARBY.get(name, []):
            canon = resolve_registry_label(cand) or by_norm.get(normalized(cand))
            if not canon:
                continue
            key = normalized(canon)
            if key in seen:
                continue
            # Chicago seeds only suggest other Chicago neighborhoods (no suburbs).
            if seed_is_chicago and key not in chi:
                continue
            seen.add(key)
            nearby.append(canon)
    if not nearby and selected_canon:
        for cand in ('River North', 'West Loop', 'The Loop', 'South Loop', 'Lincoln Park', 'Lakeview'):
            canon = by_norm.get(normalized(cand))
            if canon and normalized(canon) not in seen:
                nearby.append(canon)
                seen.add(normalized(canon))
    chicago_first = [x for x in labels if normalized(x) in chi]
    return {
        'selected': selected_canon,
        'nearby': nearby,
        'all_labels': chicago_first,
    }
