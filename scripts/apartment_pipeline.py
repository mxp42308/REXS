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
from urllib.parse import urljoin, urlparse


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.scripts = []
        self.links = []
        self.rows = []
        self.script = None
        self.row = None
        self.cell = None
        self.anchor = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'script':
            self.script = {'attributes': a, 'text': ''}
        elif tag == 'a':
            self.anchor = {'href': a.get('href', ''), 'label': ''}
        elif tag == 'tr':
            self.row = []
        elif tag in ('td', 'th') and self.row is not None:
            self.cell = ''

    def handle_data(self, data):
        if self.script is not None:
            self.script['text'] += data
        if self.cell is not None:
            self.cell += ' ' + data
        if self.anchor is not None:
            self.anchor['label'] += data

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
            self.row = None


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


def public_url(base, value):
    if not isinstance(value, str) or not value.strip():
        return None
    u = urljoin(base, value)
    return u if urlparse(u).scheme in ('http', 'https') else None


def extract(args):
    raw = Path(args.html).read_bytes()
    page = Page()
    page.feed(raw.decode('utf-8-sig', errors='replace'))
    observations = []
    errors = []
    for index, script in enumerate(page.scripts):
        attrs = script['attributes']
        text = script['text'].strip()
        if 'json' not in attrs.get('type', '') and not text.startswith(('{', '[')):
            continue
        try:
            data = json.loads(text)
        except (ValueError, RecursionError) as e:
            errors.append({'script_index': index, 'reason': str(e)[:120]})
            continue
        for u in embedded_units(data):
            price = u.get('price_entity') or {}
            lease = u.get('lease_link_data') or {}
            if not isinstance(price, dict): price = {}
            if not isinstance(lease, dict): lease = {}
            observations.append({
                'unit_number': str(u['apartment_number']),
                'unit_url': public_url(args.url, u.get('permalink')),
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
                'script_index': index,
            })
    # Deduplicate identical observations; preserve conflicts for reconciliation.
    observations = list({json.dumps(x, sort_keys=True): x for x in observations}.values())
    result = {
        'source_url': args.url,
        'retrieved_at': args.retrieved_at,
        'parsed_at': dt.datetime.now(dt.timezone.utc).isoformat(),
        'content_sha256': hashlib.sha256(raw).hexdigest(),
        'observations': observations,
        'visible_table_rows': page.rows,
        'discovered_links': [{'url': public_url(args.url, x['href']), 'label': ' '.join(x['label'].split())} for x in page.links if re.search(r'unit|floor.?plan|availab|amenit|faq', x['href'] + x['label'], re.I)],
        'parse_errors': errors,
        'limitations': ['Local parse only; supply original retrieval time separately.', 'Supported embedded inventory adapter only; other hydration formats and visible tables require site-specific parsing.', 'Zero extracted records does not prove zero availability.', 'No pricing, laundry, date or client-fit verification performed.'],
    }
    Path(args.out).write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({'observations': len(observations), 'table_rows': len(page.rows), 'out': args.out}))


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
