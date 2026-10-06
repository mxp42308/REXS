"""Conservative Chicago neighborhood-edge matching from public address evidence.

Chicago's primary street grid is approximately 800 address numbers per mile.
This module only models north/south boundaries with stable numbered cross
streets. It does not pretend an address is a surveyed point or relabel a property.
"""
import os
import re
import unicodedata

GRID_UNITS_PER_MILE = 800.0

# Approximate north-grid bands. Overlap is intentional where common neighborhood
# usage differs from official community-area wording.
NORTH_BANDS = {
    'rivernorth': (300, 900),
    'streeterville': (300, 1600),
    'goldcoast': (800, 1600),
    'oldtown': (1200, 2000),
    'lincolnpark': (1600, 2800),
    'lakeview': (2800, 4000),
    'lakevieweast': (2800, 4000),
    'boystown': (3000, 3800),
    'wrigleyville': (3400, 4000),
    'uptown': (4000, 5200),
    'edgewater': (5200, 6000),
    'rogerspark': (6400, 7600),
}

CROSS_STREETS = {
    'north': 1600,
    'armitage': 2000,
    'webster': 2200,
    'fullerton': 2400,
    'wrightwood': 2600,
    'diversey': 2800,
    'surf': 2900,
    'belmont': 3200,
    'roscoe': 3400,
    'addison': 3600,
    'grace': 3800,
    'irvingpark': 4000,
    'buena': 4200,
    'montrose': 4400,
    'wilson': 4600,
    'lawrence': 4800,
    'foster': 5200,
    'brynmawr': 5600,
    'thorndale': 5900,
    'devon': 6400,
    'loyola': 6550,
    'morse': 6900,
    'touhy': 7200,
    'howard': 7600,
}


def normalized(value):
    return re.sub(r'[^\w]', '', unicodedata.normalize('NFKC', value or '').casefold())


def nearby_miles():
    try:
        return min(1.5, max(0.0, float(os.environ.get('REXS_NEARBY_LOCATION_MILES', '.75'))))
    except ValueError:
        return .75


def north_grid(address):
    """Return approximate north-grid address units, or None when unsupported."""
    text = ' '.join(str(address or '').split())
    direct = re.match(r'^(\d{2,5})\s+N(?:orth)?\b', text, re.I)
    if direct:
        return int(direct.group(1)), 'north-address-number'
    folded = normalized(text)
    for street, value in CROSS_STREETS.items():
        if street in folded:
            return value, 'numbered-cross-street'
    return None, None


def location_match(prop, desired_names, allow_nearby=True, radius_miles=None):
    """Return an exact/edge match with transparent evidence, or None."""
    desired = [(name, NORTH_BANDS.get(normalized(name))) for name in desired_names]
    desired = [(name, band) for name, band in desired if band]
    if not desired or normalized(prop.get('city_from_address')) != 'chicago':
        return None
    grid, source = north_grid(prop.get('address'))
    if grid is None:
        return None
    radius = nearby_miles() if radius_miles is None else max(0.0, float(radius_miles))
    buffer_units = radius * GRID_UNITS_PER_MILE
    candidates = []
    for name, (south, north) in desired:
        if south <= grid <= north:
            candidates.append((0.0, name, 'address_in_requested_area'))
        elif allow_nearby:
            distance = min(abs(grid - south), abs(grid - north))
            if distance <= buffer_units:
                candidates.append((distance / GRID_UNITS_PER_MILE, name, 'nearby_edge'))
    if not candidates:
        return None
    distance, name, match_type = min(candidates)
    label = prop.get('location_label')
    if match_type == 'address_in_requested_area':
        reason = f'Address-grid evidence places this {label or "unlabeled"} property in the {name} north/south band.'
    else:
        reason = f'{label or "Adjacent-area"} property is approximately {distance:.2f} miles from the {name} north/south boundary.'
    return {
        'type': match_type,
        'requested_location': name,
        'spreadsheet_location': label,
        'approximate_boundary_distance_miles': round(distance, 2),
        'evidence': source,
        'reason': reason,
    }
