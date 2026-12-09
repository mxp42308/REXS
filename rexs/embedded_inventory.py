"""Extract public JSON already included in rendered leasing pages."""
import json
from html.parser import HTMLParser
import re

from .network_units import AVAIL_KEYS, _norm_key, _pick, _walk, dict_to_unit

UNIT_ID_KEYS = {'unitnumber', 'unitno', 'apartmentnumber', 'unitname', 'unit'}
SPECIAL_KEYS = {'specials', 'special', 'leasingspecials', 'moveinspecials', 'concessions', 'promotions'}
AVAILABLE = re.compile(
    r'^(?:available\b|now\b|vacant\b|\d{4}-\d{2}-\d{2}\b|\d{1,2}/\d{1,2}/\d{2,4}\b)', re.I,
)
UNAVAILABLE = re.compile(r'\b(?:not available|unavailable|occupied|leased|waitlist)\b', re.I)


class _PublicJSON(HTMLParser):
    def __init__(self):
        super().__init__()
        self.payloads = []
        self.parts = None

    def handle_starttag(self, tag, attrs):
        if tag != 'script' or len(self.payloads) >= 12:
            return
        attrs = dict(attrs)
        kind = (attrs.get('type') or '').split(';')[0].strip().lower()
        if not attrs.get('src') and kind in ('application/json', 'application/ld+json'):
            self.parts = []

    def handle_data(self, data):
        if self.parts is not None:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag != 'script' or self.parts is None:
            return
        text = ''.join(self.parts)
        self.parts = None
        if len(text) > 400_000:
            return
        try:
            self.payloads.append(json.loads(text))
        except (ValueError, RecursionError):
            pass


def extract_embedded_inventory(html, *, property_meta, source_url):
    if not html:
        return [], []
    parser = _PublicJSON()
    parser.feed(html)
    return extract_inventory_payloads(parser.payloads, property_meta=property_meta, source_url=source_url)


def extract_inventory_payloads(payloads, *, property_meta, source_url):
    entries = []
    for payload in payloads:
        _walk(payload, entries)

    units = []
    specials = []
    for entry in entries:
        for key, value in entry.items():
            if _norm_key(key) in SPECIAL_KEYS:
                options = value[:12] if isinstance(value, list) else [value]
                specials.extend(option.strip()[:400] for option in options if isinstance(option, str) and option.strip())

        _, number = _pick(entry, UNIT_ID_KEYS)
        _, status = _pick(entry, AVAIL_KEYS)
        if not isinstance(number, (str, int)) or isinstance(number, bool) or not str(number).strip():
            continue
        if status is not True and (not isinstance(status, str) or not AVAILABLE.search(status.strip())
                                   or UNAVAILABLE.search(status)):
            continue
        try:
            unit = dict_to_unit(entry, property_meta=property_meta, source_url=source_url)
        except (OverflowError, ValueError):
            continue
        if unit and unit['bedrooms'] is not None and unit['rent_min'] and 0 < unit['rent_min'] <= 12000:
            # Use the explicit unit identifier, even when a generic name is also present.
            unit.update(unit_number=str(number).strip()[:32],
                        availability='Available' if status is True else status.strip()[:80],
                        availability_state='available', unit_url=source_url)
            units.append(unit)
        if len(units) >= 60:
            break
    return units, specials[:12]
