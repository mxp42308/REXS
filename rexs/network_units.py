"""Turn captured XHR/GraphQL JSON into unit cards (network-first inventory)."""
import re

PRICE_KEYS = {
    'rent', 'minrent', 'minimumrent', 'baserent', 'price', 'minprice', 'monthlyrent',
    'rentmin', 'fromprice', 'startingat', 'amount', 'min',
}
PRICE_MAX_KEYS = {'maxrent', 'maximumrent', 'rentmax', 'maxprice', 'max', 'to'}
BED_KEYS = {'beds', 'bedrooms', 'bedroom', 'bed', 'numberofbedrooms', 'br'}
BATH_KEYS = {'baths', 'bathrooms', 'bathroom', 'numberofbathrooms', 'ba'}
SQFT_KEYS = {'sqft', 'squarefeet', 'squarefootage', 'area', 'size', 'minsqft'}
UNIT_KEYS = {'unit', 'unitnumber', 'unitno', 'apartmentnumber', 'name', 'unitname', 'number'}
AVAIL_KEYS = {'available', 'availabledate', 'availability', 'availableon', 'vacantdate', 'dateavailable', 'status'}
FLOOR_KEYS = {'floorplan', 'floorplanname', 'plan', 'planname', 'name'}
URL_KEYS = {'url', 'applyurl', 'uniturl', 'detailurl', 'link', 'href', 'applicationurl'}


def _norm_key(k):
    return re.sub(r'[^a-z0-9]', '', str(k).casefold())


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        n = float(v)
        return n if n == n else None  # NaN guard
    if isinstance(v, str):
        m = re.search(r'([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+(?:\.\d+)?)', v.replace('$', ''))
        if not m:
            return None
        try:
            return float(m.group(1).replace(',', ''))
        except ValueError:
            return None
    return None


def _walk(obj, bag, depth=0):
    if depth > 12:
        return
    if isinstance(obj, dict):
        bag.append(obj)
        for v in obj.values():
            _walk(v, bag, depth + 1)
    elif isinstance(obj, list):
        for item in obj[:400]:
            _walk(item, bag, depth + 1)


def _pick(d: dict, keys: set):
    for k, v in d.items():
        if _norm_key(k) in keys and v not in (None, '', []):
            return k, v
    return None, None


def _looks_like_unit(d: dict) -> bool:
    keys = {_norm_key(k) for k in d}
    has_price = bool(keys & PRICE_KEYS) or any('rent' in k for k in keys)
    has_bed = bool(keys & BED_KEYS)
    # Require bedrooms (or studio cue) with price — unit# alone is not enough to shortlist.
    return has_price and has_bed


def _unwrap_payload(item):
    """Accept raw JSON or sniffer envelopes {url, payload} (payload key avoids GraphQL `data`)."""
    if isinstance(item, dict) and 'payload' in item and ('url' in item or 'response_url' in item):
        return item.get('url') or item.get('response_url'), item.get('payload')
    return None, item


def dict_to_unit(d: dict, *, property_meta, source_url, source='network', response_url=None) -> dict | None:
    price_key, price_raw = _pick(d, PRICE_KEYS)
    rent = _num(price_raw)
    if rent is None:
        for k, v in d.items():
            nk = _norm_key(k)
            if 'rent' in nk or nk in ('price', 'amount'):
                rent = _num(v)
                if rent is not None:
                    price_key = k
                    price_raw = v
                    break
    if rent is not None and not (900 <= rent <= 12000):
        # Likely fee / junk
        if rent < 900:
            rent = None
            price_key = None
            price_raw = None
    _, rent_max_raw = _pick(d, PRICE_MAX_KEYS)
    rent_max = _num(rent_max_raw)
    _, beds_raw = _pick(d, BED_KEYS)
    beds = None
    if beds_raw is not None:
        if isinstance(beds_raw, str) and 'studio' in beds_raw.casefold():
            beds = 0
        else:
            beds = _num(beds_raw)
            if beds is not None:
                beds = int(beds)
    if rent is None and beds is None:
        return None
    _, sqft_raw = _pick(d, SQFT_KEYS)
    sqft = _num(sqft_raw)
    _, unit_raw = _pick(d, UNIT_KEYS)
    unit_no = unit_raw
    if unit_no is not None:
        unit_no = str(unit_no).strip()[:32] or None
    _, avail_raw = _pick(d, AVAIL_KEYS)
    avail = str(avail_raw).strip()[:80] if avail_raw is not None else None
    _, floor_raw = _pick(d, FLOOR_KEYS)
    floor = str(floor_raw).strip()[:120] if floor_raw is not None else None
    _, link = _pick(d, URL_KEYS)
    if isinstance(link, str) and link.startswith('http'):
        unit_url = link
    else:
        unit_url = source_url
    cite_url = response_url or source_url
    snippet = None
    if rent is not None and price_key is not None:
        snippet = f'{price_key}: {price_raw}'[:160]
    _, bath_raw = _pick(d, BATH_KEYS)
    return {
        'property_id': property_meta['id'],
        'property_name': property_meta.get('name'),
        'location_label': property_meta.get('location_label'),
        'address': property_meta.get('address'),
        'city_from_address': property_meta.get('city_from_address'),
        'state_from_address': property_meta.get('state_from_address'),
        'floorplan': floor,
        'unit_number': unit_no,
        'bedrooms': beds,
        'bathrooms': _num(bath_raw),
        'sqft': int(sqft) if sqft and sqft > 100 else None,
        'rent_min': rent,
        'rent_max': rent_max if rent_max and rent and rent_max >= rent else rent,
        'rent_confidence': 0.92 if rent is not None else 0.0,
        'price_url': cite_url if rent is not None else None,
        'price_snippet': snippet,
        'price_field': str(price_key) if price_key is not None else None,
        'availability': avail,
        'specials': [],
        'unit_url': unit_url,
        'floorplan_url': source_url,
        'source_url': source_url,
        'website_url': property_meta.get('website_url'),
        'maps_url': property_meta.get('maps_url'),
        'extract_source': source,
        'watch': False,
        'lat': property_meta.get('lat'),
        'lng': property_meta.get('lng'),
    }


def units_from_json_payloads(payloads, *, property_meta, source_url) -> list[dict]:
    """Extract unit dicts from parsed JSON network payloads (or {url, data} envelopes)."""
    units = []
    seen = set()
    for item in payloads or []:
        resp_url, payload = _unwrap_payload(item)
        bag = []
        _walk(payload, bag)
        for d in bag:
            if not isinstance(d, dict) or not _looks_like_unit(d):
                continue
            u = dict_to_unit(
                d,
                property_meta=property_meta,
                source_url=source_url,
                response_url=resp_url or source_url,
            )
            if not u:
                continue
            key = (u.get('unit_number'), u.get('bedrooms'), u.get('rent_min'), u.get('sqft'), u.get('floorplan'))
            if key in seen:
                continue
            seen.add(key)
            units.append(u)
            if len(units) >= 60:
                return units
    return units


def response_url_interesting(url: str) -> bool:
    u = (url or '').casefold()
    return any(x in u for x in (
        'floorplan', 'floor-plan', 'apartments', 'availability', 'available',
        'unit', 'units', 'pricing', 'lease', 'inventory', 'search', 'graphql',
        'apartmentlist', 'yardi', 'entrata', 'realpage', 'knock',
    ))
