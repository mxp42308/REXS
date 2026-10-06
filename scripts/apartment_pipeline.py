#!/usr/bin/env python3
"""Stdlib-only starter extraction and handoff validation; no network or Craft writes.

extract --html PAGE.html --url https://official.example/units --out observations.json
validate AUDIT.json --schema apartment-handoff.schema.json

Extraction recognizes embedded apartment_number inventory and exposes visible tables
for site-specific parsing. It is not a universal scraper or a fact verifier.
"""
import argparse
import datetime as dt
import hashlib
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

PARSER_VERSION = '2026.10.06.1'


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.scripts = []
        self.links = []
        self.rows = []
        self.script = None
        self.row = None
        self.cell = None
        self.row_links = None
        self.table_row_links = []
        self.anchor = None
        self.items = []
        self.headings = []
        self.item = None
        self.heading = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'script':
            self.script = {'attributes': a, 'text': ''}
        elif tag == 'a':
            self.anchor = {'href': a.get('href', ''), 'label': ''}
            if self.row_links is not None and a.get('href'):
                self.row_links.append(a['href'])
        elif tag == 'tr':
            self.row = []
            self.row_links = []
        elif tag in ('td', 'th') and self.row is not None:
            self.cell = ''
        elif tag == 'li' and self.script is None:
            self.item = ''
        elif tag in ('h1', 'h2', 'h3') and self.script is None:
            self.heading = ''

    def handle_data(self, data):
        if self.script is not None:
            self.script['text'] += data
            return
        if self.cell is not None:
            self.cell += ' ' + data
        if self.anchor is not None:
            self.anchor['label'] += data
        if self.item is not None:
            self.item += data
        if self.heading is not None:
            self.heading += data

    def handle_endtag(self, tag):
        if tag == 'script' and self.script is not None:
            self.scripts.append(self.script)
            self.script = None
        elif tag == 'a' and self.anchor is not None:
            self.links.append(self.anchor)
            self.anchor = None
        elif tag in ('td', 'th') and self.cell is not None:
            self.row.append(' '.join(self.cell.split()))
            self.cell = None
        elif tag == 'tr' and self.row is not None:
            self.rows.append(self.row)
            self.table_row_links.append(self.row_links or [])
            self.row = None
            self.row_links = None
        elif tag == 'li' and self.item is not None:
            text = ' '.join(self.item.split())
            if text:
                self.items.append(text)
            self.item = None
        elif tag in ('h1', 'h2', 'h3') and self.heading is not None:
            text = ' '.join(self.heading.split())
            if text:
                self.headings.append(text)
            self.heading = None


def number(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, str):
        v = v.replace(',', '').replace('$', '').strip()
    try:
        n = float(v)
        return int(n) if n.is_integer() else n
    except (ValueError, TypeError):
        return None


def embedded_units(value):
    if isinstance(value, dict):
        if value.get('apartment_number') is not None:
            yield value
        for child in value.values():
            yield from embedded_units(child)
    elif isinstance(value, list):
        for child in value:
            yield from embedded_units(child)


def script_json_values(text, attributes):
    """Decode JSON and common hydration assignments without evaluating scripts."""
    text = (text or '').strip()
    kind = (attributes.get('type') or '').casefold()
    marker = ' '.join((attributes.get('id') or '', attributes.get('data-state') or '')).casefold()
    if not text:
        return []
    direct = 'json' in kind or text.startswith(('{', '['))
    hydration = any(word in marker for word in ('next', 'nuxt', 'hydr', 'state', 'data'))
    inventory = 'apartment_number' in text
    if direct:
        try:
            return [json.loads(text)]
        except (ValueError, RecursionError):
            pass
    if not (hydration or inventory):
        return []
    decoder = json.JSONDecoder()
    values = []
    for match in re.finditer(r'[\[{]', text):
        try:
            value, _end = decoder.raw_decode(text[match.start():])
        except (ValueError, RecursionError):
            continue
        if isinstance(value, (dict, list)):
            values.append(value)
            break
    return values


def public_url(base, value):
    if not isinstance(value, str) or not value.strip():
        return None
    u = urljoin(base, value)
    return u if urlparse(u).scheme in ('http', 'https') else None


def _bedrooms(text):
    if re.search(r'\bstudio\b', text, re.I):
        return 0
    match = re.search(r'(\d+(?:\.\d+)?)\s*(?:bed|br|bd|bedroom)s?\b', text, re.I)
    if not match:
        return None
    return int(float(match.group(1)))


def _bathrooms(text):
    match = re.search(r'(\d+(?:\.\d+)?)\s*(?:bath|ba|bathroom)s?\b', text, re.I)
    return number(match.group(1)) if match else None


def _prices(text):
    amounts = [number(item) for item in re.findall(r'\$\s?([0-9][0-9,]*(?:\.\d+)?)', text)]
    amounts = [item for item in amounts if item is not None and 300 <= item <= 30000]
    if not amounts:
        plain = number(text)
        if plain is not None and 300 <= plain <= 30000 and not re.search(r'\d+(?:\.\d+)?\s*(?:bed|br|bd|bath|ba)\b', text, re.I):
            amounts = [plain]
    if not amounts:
        return None, None
    return min(amounts), max(amounts)


def _clean(text):
    return ' '.join(re.sub(r'<[^>]+>', ' ', text).split())


def visible_units(text, url):
    """Units written in the page, not only one embedded JSON inventory format."""
    found = []
    for row in re.finditer(r'<tr[^>]*availability_item[^>]*>(.*?)</tr>', text, re.I | re.S):
        cells = [_clean(cell) for cell in re.findall(r'<td[^>]*>(.*?)</td>', row.group(1), re.I | re.S)]
        label = ' '.join(cells)
        bedrooms = _bedrooms(label)
        if bedrooms is None:
            continue
        low, high = _prices(label)
        availability = next((cell for cell in cells if re.search(r'availab|now|immediate|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec', cell, re.I)), None)
        found.append({
            'unit_number': cells[0] if cells else None,
            'unit_url': None,
            'floorplan': cells[0] if cells else None,
            'bedrooms': bedrooms,
            'bathrooms': _bathrooms(label),
            'sqft': None,
            'advertised_min': low,
            'advertised_max': high,
            'availability_display': availability,
            'lease_start_min': None,
            'lease_start_max': None,
        })
    for article in re.finditer(r'<article\b([^>]*)>(.*?)</article>', text, re.I | re.S):
        attrs = dict(re.findall(r'([\w:-]+)="([^"]*)"', article.group(1)))
        variant = attrs.get('data-variant') or attrs.get('data-gtm-name') or ''
        bedrooms = _bedrooms(variant)
        if bedrooms is None and attrs.get('data-dimension6'):
            bedrooms = number(attrs.get('data-dimension6'))
            bedrooms = int(bedrooms) if isinstance(bedrooms, float) and bedrooms.is_integer() else bedrooms
        if not isinstance(bedrooms, int):
            continue
        when = attrs.get('data-dimension9') or ''
        low, high = _prices(attrs.get('data-price') or '')
        link = re.search(r'href="([^"]+)"', article.group(2), re.I)
        found.append({
            'unit_number': (attrs.get('data-gtm-name') or variant or 'Unit')[:80],
            'unit_url': public_url(url, link.group(1)) if link else None,
            'floorplan': variant or None,
            'bedrooms': bedrooms,
            'bathrooms': _bathrooms(variant) or number(attrs.get('data-dimension7')),
            'sqft': None,
            'advertised_min': low,
            'advertised_max': high,
            'availability_display': 'Available now' if re.fullmatch(r'now|immediate|available(?:\s+now)?', when, re.I) else (when or None),
            'lease_start_min': None if re.fullmatch(r'now|immediate|available(?:\s+now)?', when, re.I) else (when or None),
            'lease_start_max': None,
        })
    return found


def _header_key(value):
    return re.sub(r'[^a-z0-9]', '', (value or '').casefold())


def table_units(page, url):
    """Normalize ordinary and RentCafe-style inventory tables by their headers."""
    aliases = {
        'unit': {'unit', 'unitnumber', 'apartment', 'apartmentnumber', 'residence'},
        'floorplan': {'floorplan', 'plan', 'layout'},
        'bedrooms': {'bed', 'beds', 'bedroom', 'bedrooms'},
        'bathrooms': {'bath', 'baths', 'bathroom', 'bathrooms'},
        'sqft': {'sqft', 'squarefeet', 'size'},
        'rent': {'rent', 'price', 'monthlyrent'},
        'availability': {'availability', 'available', 'availabledate', 'moveindate'},
    }
    header = None
    observations = []
    for index, cells in enumerate(page.rows):
        keys = [_header_key(cell) for cell in cells]
        candidate = {
            field: next((i for i, key in enumerate(keys) if key in names), None)
            for field, names in aliases.items()
        }
        if candidate['unit'] is not None and (
            candidate['rent'] is not None or candidate['availability'] is not None
        ):
            header = candidate
            continue
        if not header or not cells:
            continue
        def cell(field):
            position = header.get(field)
            return cells[position] if position is not None and position < len(cells) else None
        unit_number = cell('unit')
        if not unit_number or _header_key(unit_number) in aliases['unit']:
            continue
        label = ' '.join(cells)
        low, high = _prices(cell('rent') or '')
        bedrooms = _bedrooms(cell('bedrooms') or label)
        floorplan = cell('floorplan')
        if bedrooms is None:
            bedrooms = _bedrooms(floorplan or '')
        links = page.table_row_links[index] if index < len(page.table_row_links) else []
        public_links = [public_url(url, link) for link in links]
        public_links = [link for link in public_links if link]
        leasing = next((link for link in public_links if 'onlineleasing' in link.casefold() or 'securecafe' in link.casefold()), None)
        unit_url = next((link for link in public_links if link != leasing), None) or url
        query = parse_qs(urlparse(leasing or '').query)
        locator = {
            key: query[key][0]
            for key in ('UnitID', 'FloorPlanID', 'myOlePropertyId')
            if query.get(key)
        }
        sqft = number(cell('sqft'))
        observations.append({
            'unit_number': str(unit_number).strip(),
            'unit_url': unit_url,
            'floorplan': floorplan,
            'bedrooms': bedrooms,
            'bathrooms': _bathrooms(cell('bathrooms') or label),
            'sqft': sqft,
            'advertised_min': low,
            'advertised_max': high,
            'availability_display': cell('availability'),
            'lease_start_min': None,
            'lease_start_max': None,
            'leasing_options_url': leasing,
            'unit_locator': locator or {'unit_number': str(unit_number).strip()},
            'link_kind': 'inventory_record' if unit_url == url else 'floorplan',
            'adapter_id': 'rentcafe_table' if leasing else 'visible_inventory_table',
        })
    return observations


def parse_html(raw, url, retrieved_at=None):
    """Read one saved or downloaded page. This does not decide whether a unit fits a brief."""
    if isinstance(raw, str):
        raw = raw.encode()
    page = Page()
    page.feed(raw.decode('utf-8-sig', errors='replace'))
    observations = []
    errors = []
    adapters = set()
    for index, script in enumerate(page.scripts):
        attrs = script['attributes']
        text = script['text'].strip()
        values = script_json_values(text, attrs)
        if not values:
            if ('json' in (attrs.get('type') or '').casefold() or text.startswith(('{', '['))) and text:
                errors.append({'script_index': index, 'reason': 'JSON payload could not be decoded'})
            continue
        for data in values:
            for u in embedded_units(data):
                price = u.get('price_entity') or {}
                lease = u.get('lease_link_data') or {}
                if not isinstance(price, dict): price = {}
                if not isinstance(lease, dict): lease = {}
                adapters.add('embedded_apartment_number')
                observations.append({
                    'unit_number': str(u['apartment_number']),
                    'unit_url': public_url(url, u.get('permalink')),
                    'floorplan': u.get('floorplan_title'),
                    'bedrooms': 0 if str(u.get('bedrooms', '')).lower() == 'studio' else number(u.get('bedrooms')),
                    'bathrooms': number(u.get('bathrooms')),
                    'sqft': number(u.get('square_feet')),
                    'advertised_min': number(u.get('rent_min')),
                    'advertised_max': number(u.get('rent_max')),
                    'pricing_reflects_fees': price.get('pricingReflectFees'),
                    'pricing_date': price.get('date'),
                    'lease_term_months': number(price.get('term')),
                    'availability_display': u.get('available_display'),
                    'lease_start_min': lease.get('start_date'),
                    'lease_start_max': lease.get('end_date'),
                    'unit_locator': {'unit_number': str(u['apartment_number'])},
                    'link_kind': 'unit_page' if public_url(url, u.get('permalink')) else 'inventory_record',
                    'adapter_id': 'embedded_apartment_number',
                    'script_index': index,
                })
    visible = visible_units(raw.decode('utf-8-sig', errors='replace'), url)
    for item in visible:
        item['adapter_id'] = 'visible_markup'
        item['unit_locator'] = {'unit_number': item.get('unit_number')}
    if visible:
        adapters.add('visible_markup')
    tables = table_units(page, url)
    adapters.update(item['adapter_id'] for item in tables)
    observations.extend(visible)
    observations.extend(tables)
    for observation in observations:
        observation.setdefault('source_url', url)
    # Deduplicate identical observations; preserve conflicts for reconciliation.
    observations = list({json.dumps(x, sort_keys=True): x for x in observations}.values())
    result = {
        'source_url': url,
        'retrieved_at': retrieved_at,
        'parsed_at': dt.datetime.now(dt.timezone.utc).isoformat(),
        'parser_version': PARSER_VERSION,
        'content_sha256': hashlib.sha256(raw).hexdigest(),
        'observations': observations,
        'adapters_selected': sorted(adapters),
        'visible_table_rows': page.rows,
        'feature_lines': (page.items + page.headings)[:80],
        'discovered_links': [{'url': public_url(url, href), 'label': ' '.join(label.split())} for href, label in ((x.get('href') or '', x.get('label') or '') for x in page.links) if re.search(r'unit|floor.?plan|availab|amenit|faq|feature|parking|communit', href + label, re.I)],
        'parse_errors': errors,
        'limitations': ['Local parse only; supply original retrieval time separately.', 'Rendered-only and undocumented network inventories still require a separately captured source adapter.', 'Zero extracted records does not prove zero availability.', 'No pricing, laundry, date or client-fit verification performed.'],
    }
    return result


def extract(args):
    result = parse_html(Path(args.html).read_bytes(), args.url, args.retrieved_at)
    Path(args.out).write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({'observations': len(result['observations']), 'table_rows': len(result['visible_table_rows']), 'out': args.out}))


def schema_check(value, spec, path='$'):
    errors = []
    types = {'object': lambda v: isinstance(v, dict), 'array': lambda v: isinstance(v, list), 'string': lambda v: isinstance(v, str), 'boolean': lambda v: isinstance(v, bool), 'null': lambda v: v is None, 'number': lambda v: isinstance(v, (int, float)) and not isinstance(v, bool), 'integer': lambda v: isinstance(v, int) and not isinstance(v, bool)}
    if 'type' in spec:
        allowed = spec['type'] if isinstance(spec['type'], list) else [spec['type']]
        if not any(types[t](value) for t in allowed):
            return [f'{path}: expected {allowed}']
    if 'enum' in spec and value not in spec['enum']: errors.append(f'{path}: invalid enum')
    if 'const' in spec and value != spec['const']: errors.append(f'{path}: invalid constant')
    if isinstance(value, dict):
        for key in spec.get('required', []):
            if key not in value: errors.append(f'{path}.{key}: required')
        for key, child in value.items():
            if key in spec.get('properties', {}): errors += schema_check(child, spec['properties'][key], path + '.' + key)
            elif spec.get('additionalProperties') is False: errors.append(f'{path}.{key}: unexpected field')
    if isinstance(value, list):
        for i, child in enumerate(value): errors += schema_check(child, spec.get('items', {}), f'{path}[{i}]')
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if 'minimum' in spec and value < spec['minimum']: errors.append(f'{path}: below minimum')
        if 'exclusiveMinimum' in spec and value <= spec['exclusiveMinimum']: errors.append(f'{path}: below exclusive minimum')
    if isinstance(value, str):
        if 'pattern' in spec and not re.search(spec['pattern'], value): errors.append(f'{path}: pattern mismatch')
        if spec.get('format') in ('date', 'date-time'):
            try:
                if spec['format'] == 'date':
                    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value): raise ValueError()
                    dt.date.fromisoformat(value)
                else:
                    parsed = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
                    if parsed.tzinfo is None: raise ValueError()
            except ValueError: errors.append(f'{path}: invalid {spec["format"]}')
    return errors


def semantic_check(d):
    errors = []
    def check(ok, message):
        if not ok: errors.append(message)
    groups = {name: {x['id']: x for x in d[name]} for name in ('properties', 'sources', 'units')}
    for name, mapping in groups.items(): check(len(mapping) == len(d[name]), f'Duplicate {name} IDs')
    criteria = {x['id']: x for x in d['client']['criteria']}
    check(len(criteria) == len(d['client']['criteria']), 'Duplicate criterion IDs')
    hard = {k for k, v in criteria.items() if v['priority'] == 'hard'}
    sources = groups['sources']
    selected = d['selected_unit_ids']
    check(len(selected) == len(set(selected)), 'Duplicate selected IDs')
    check(set(selected) <= groups['units'].keys(), 'Unknown selected unit ID')
    target = d['client']['move_in_date']
    budget = d['client']['budget']
    def refs(ids, label, required=False):
        check(not required or bool(ids), f'{label}: missing evidence')
        check(set(ids) <= sources.keys(), f'{label}: unknown source ID')
    for u in d['units']:
        label = u['id']; p = u['pricing']; a = u['availability']
        check(u['property_id'] in groups['properties'], f'{label}: unknown property')
        refs(u['source_ids'], label, True)
        cs = {x['criterion_id']: x for x in u['criteria']}
        check(len(cs) == len(u['criteria']), f'{label}: duplicate criterion assessments')
        check(set(cs) == set(criteria), f'{label}: incomplete or unknown criteria')
        for c in u['criteria']: refs(c['source_ids'], label + ': criterion', c['status'] != 'unverified')
        for f in u['unit_features'] + u['property_amenities'] + u['images']: refs(f['source_ids'], label + ': feature', True)
        for c in u['conflicts']: refs(c['source_ids'], label + ': conflict', True)
        if u['link_kind'] == 'inventory_record': check(bool(u['unit_locator']), f'{label}: missing inventory locator')
        if p['advertised_min'] is not None and p['advertised_max'] is not None: check(p['advertised_min'] <= p['advertised_max'], f'{label}: inverted price range')
        if a['lease_start_min'] and a['lease_start_max']: check(a['lease_start_min'] <= a['lease_start_max'], f'{label}: inverted lease window')
        known_failure = any(cs[k]['status'] == 'unmet' for k in hard if k in cs)
        known_failure |= a['status'] == 'unavailable'
        known_failure |= bool(a['earliest_move_in'] and a['earliest_move_in'] > target)
        known_failure |= bool(a['lease_start_min'] and a['lease_start_min'] > target)
        known_failure |= bool(a['lease_start_max'] and a['lease_start_max'] < target)
        comparable = p['comparable_monthly_cost']
        if comparable is not None and p['comparable_basis'] == budget['basis']: known_failure |= comparable > budget['amount']
        # A base-price floor over a total budget is also a known failure.
        if p['gross_base_rent'] is not None: known_failure |= p['gross_base_rent'] > budget['amount']
        if p['advertised_basis'] in ('base', 'total_monthly') and p['advertised_min'] is not None: known_failure |= p['advertised_min'] > budget['amount']
        if known_failure: check(u['decision'] == 'excluded', f'{label}: known hard failure must be excluded')
        if u['decision'] == 'confirmed_match':
            check(all(k in cs and cs[k]['status'] == 'matched' for k in hard), f'{label}: unverified hard requirement')
            check(a['status'] == 'available' and a['requested_date_verified'], f'{label}: requested date unverified')
            check(p['requested_date_quote_verified'] and p['quote_move_in_date'] == target, f'{label}: missing target-date quote')
            check(comparable is not None and p['comparable_basis'] == budget['basis'] and comparable <= budget['amount'], f'{label}: comparable budget fit unverified')
            check(not any(c['material'] and not c['resolution'] for c in u['conflicts']), f'{label}: unresolved material conflict')
            if budget['basis'] == 'total_monthly':
                check(p['fees_complete'] and p['mandatory_monthly_fees'] is not None and p['utilities_monthly_allowance'] is not None and p['gross_base_rent'] is not None, f'{label}: incomplete total cost')
                if all(p[k] is not None for k in ('gross_base_rent', 'mandatory_monthly_fees', 'utilities_monthly_allowance', 'comparable_monthly_cost')):
                    total = p['gross_base_rent'] + p['mandatory_monthly_fees'] + p['utilities_monthly_allowance']
                    check(abs(total - comparable) < .01, f'{label}: total cost arithmetic differs; document gross recurring charges consistently')
        allowed = u['decision'] == 'confirmed_match' or (d['mode'] == 'INTERNAL_REVIEW' and u['decision'] == 'agent_review')
        if u['publish_candidate']: check(allowed, f'{label}: forbidden publication status')
        check((label in selected) == u['publish_candidate'], f'{label}: selected IDs and publication flag differ')
        if u['decision'] == 'agent_review': check(bool(u['unknowns']), f'{label}: review lead must state unknowns')
    for page in d['website_audit']:
        check(page['property_id'] is None or page['property_id'] in groups['properties'], 'Website audit: unknown property')
    check(d['coverage']['pages_attempted'] == len(d['website_audit']), 'Coverage page count differs from audit rows')
    check(d['coverage']['readable_pages'] == sum(x['status'] == 'readable' for x in d['website_audit']), 'Readable count differs')
    return errors


def validate(args):
    d = json.loads(Path(args.audit).read_text())
    schema = json.loads(Path(args.schema).read_text())
    errors = schema_check(d, schema)
    if not errors: errors += semantic_check(d)
    print(json.dumps({'valid': not errors, 'errors': errors}, indent=2))
    return 1 if errors else 0


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    e = sub.add_parser('extract')
    e.add_argument('--html', required=True); e.add_argument('--url', required=True)
    e.add_argument('--retrieved-at', default=None); e.add_argument('--out', required=True)
    v = sub.add_parser('validate')
    v.add_argument('audit'); v.add_argument('--schema', default=str(Path(__file__).with_name('apartment-handoff.schema.json')))
    args = p.parse_args()
    try:
        if args.command == 'extract': extract(args); return 0
        return validate(args)
    except (OSError, ValueError, TypeError, KeyError) as err:
        print(json.dumps({'valid': False, 'error': str(err)}), file=sys.stderr); return 2


if __name__ == '__main__':
    sys.exit(main())
