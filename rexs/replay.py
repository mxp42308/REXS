"""Deterministic importer and policy replay for historical normalized observations.

The benchmark is evidence, not live inventory. This module never fetches its URLs
and never promotes supplemental observations into current discoveries.
"""
from collections import Counter
from datetime import date, datetime
import json
import re
from pathlib import Path


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.replace('$', '').replace(',', '').strip()
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _date(value):
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def import_benchmark(source):
    """Normalize the historical contract without treating it as a handoff."""
    if isinstance(source, (str, Path)):
        payload = json.loads(Path(source).read_text())
    else:
        payload = source
    if payload.get('kind') != 'historical-normalized-observation-benchmark':
        raise ValueError('Unsupported replay benchmark kind')
    if not payload.get('not_live_inventory') or payload.get('contains_raw_html'):
        raise ValueError('Replay importer requires normalized historical observations')
    units = []
    for row in payload.get('units') or []:
        unit = dict(row)
        unit['unit_number'] = str(row.get('unit_number') or '')
        unit['advertised_starting_rent'] = _number(row.get('advertised_starting_rent'))
        unit['sqft'] = _number(row.get('sqft'))
        unit['lease_start_min'] = _date(row.get('lease_start_min'))
        unit['lease_start_max'] = _date(row.get('lease_start_max'))
        units.append(unit)
    if len({row.get('unit_key') for row in units}) != len(units):
        raise ValueError('Historical benchmark contains duplicate unit keys')
    expected_count = payload.get('summary', {}).get('extracted_unique_unit_records')
    if expected_count is not None and len(units) != expected_count:
        raise ValueError(f'Expected {expected_count} historical units, found {len(units)}')
    return {
        'kind': payload['kind'],
        'audited_at': payload.get('audited_at'),
        'client': dict(payload.get('client') or {}),
        'summary': dict(payload.get('summary') or {}),
        'expected_review_unit_keys': list(payload.get('expected_review_unit_keys') or []),
        'expected_confirmed_budget_matches': payload.get('expected_confirmed_budget_matches'),
        'units': units,
        'property_facts': list(payload.get('property_facts') or []),
        'supplemental_source_evidence': list(payload.get('supplemental_source_evidence') or []),
        'limitations': list(payload.get('limitations') or []),
    }


def normalized_client_gates(client):
    """Expose exactly what the benchmark can and cannot support as client policy."""
    return [
        {
            'id': 'location',
            'priority': 'preferred',
            'value': list(client.get('preferred_neighborhoods') or []),
            'operator': 'prefer_including_nearby' if client.get('open_to_nearby_neighborhoods') else 'in',
            'source_phrase': 'client.preferred_neighborhoods / client.open_to_nearby_neighborhoods',
            'explicit': True,
        },
        {
            'id': 'unit_type',
            'priority': 'unverified',
            'value': None,
            'operator': None,
            'source_phrase': 'not present in the historical normalized client block',
            'explicit': False,
        },
        {
            'id': 'price',
            'priority': 'comparison_gate',
            'value': _number(client.get('current_total_monthly_spending_usd')),
            'operator': '<= advertised base rent for review only',
            'source_phrase': client.get('budget_interpretation'),
            'explicit': True,
        },
        {
            'id': 'availability',
            'priority': 'required',
            'value': client.get('move_in_date'),
            'operator': 'inside published lease-start window',
            'source_phrase': 'client.move_in_date',
            'explicit': True,
        },
        {
            'id': 'in_unit_laundry',
            'priority': 'required',
            'value': 'in-unit washer/dryer',
            'operator': 'supported by exact-unit or scoped all-unit evidence',
            'source_phrase': 'client.must_haves',
            'explicit': True,
        },
        {
            'id': 'preferences',
            'priority': 'preferred',
            'value': list(client.get('preferences') or []),
            'operator': 'rank_only',
            'source_phrase': 'client.preferences',
            'explicit': True,
        },
    ]


def _display_date(value, target):
    text = str(value or '').strip()
    if re.search(r'\b(now|immediate|available now)\b', text, re.I):
        return date.min
    parsed = _date(text)
    if parsed:
        return parsed
    match = re.search(
        r'\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|'
        r'jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|'
        r'dec(?:ember)?)\.?\s+(\d{1,2})\b', text, re.I,
    )
    if not match:
        return None
    month = datetime.strptime(match.group(1)[:3].title(), '%b').month
    return date(target.year, month, int(match.group(2)))


def replay_unit(unit, client):
    """Apply the frozen audit's strict comparison policy with explicit precedence."""
    target = _date(client.get('move_in_date'))
    amount = _number(client.get('current_total_monthly_spending_usd'))
    rent = unit.get('advertised_starting_rent')
    gates = []
    price_status = 'unverified' if rent is None or amount is None else ('matched' if rent <= amount else 'unmet')
    gates.append({
        'gate_id': 'price',
        'status': price_status,
        'normalized_value': rent,
        'client_threshold': amount,
        'evidence_source': unit.get('source_url'),
        'reason': 'strict total-monthly comparison benchmark; no authorized increase',
    })
    start, end = unit.get('lease_start_min'), unit.get('lease_start_max')
    display_date = _display_date(unit.get('availability_display'), target) if target else None
    if not target:
        availability_status, availability_reason = 'unverified', 'requested move-in date missing'
    elif start and start > target:
        availability_status, availability_reason = 'unmet', 'published lease window begins after requested move-in'
    elif end and end < target:
        availability_status, availability_reason = 'unmet', 'requested move-in lies after published lease window'
    elif display_date and display_date != date.min and display_date > target:
        availability_status, availability_reason = 'unmet', 'displayed availability begins after requested move-in'
    elif start or end or display_date:
        availability_status, availability_reason = 'matched', 'requested move-in is compatible with published evidence'
    else:
        availability_status, availability_reason = 'unverified', 'requested-date availability is unverified'
    gates.append({
        'gate_id': 'availability',
        'status': availability_status,
        'normalized_value': {
            'display': unit.get('availability_display'),
            'lease_start_min': start.isoformat() if start else None,
            'lease_start_max': end.isoformat() if end else None,
        },
        'client_threshold': target.isoformat() if target else None,
        'evidence_source': unit.get('source_url'),
        'reason': availability_reason,
    })
    laundry = str(unit.get('laundry_status') or '')
    laundry_matched = laundry.startswith('matched_') or laundry == 'matched'
    gates.append({
        'gate_id': 'in_unit_laundry',
        'status': 'matched' if laundry_matched else 'unverified',
        'normalized_value': laundry,
        'client_threshold': 'in-unit washer/dryer required',
        'evidence_source': unit.get('source_url'),
        'reason': 'official scoped property evidence' if laundry_matched else 'exact-unit required laundry not verified',
    })
    # Historical audit precedence: a known price failure was decisive before
    # enrichment-only date/laundry holds.
    if price_status == 'unmet':
        decision = 'exclude_price'
    elif price_status == 'unverified':
        decision = 'unverified_price'
    elif availability_status == 'unmet':
        decision = 'exclude_late' if start and target and start > target else 'hold_move_in_window'
    elif availability_status == 'unverified':
        decision = 'unverified_availability'
    elif not laundry_matched:
        decision = 'hold_laundry'
    else:
        decision = 'agent_review'
    return {
        'unit_key': unit.get('unit_key'),
        'decision': decision,
        'gate_assessments': gates,
        'confirmed_budget_match': False,
    }


def replay_benchmark(source):
    benchmark = import_benchmark(source)
    decisions = [replay_unit(unit, benchmark['client']) for unit in benchmark['units']]
    by_key = {item['unit_key']: item for item in decisions}
    historical = {item['unit_key']: item.get('historical_decision') for item in benchmark['units']}
    discrepancies = [
        {
            'unit_key': key,
            'expected': expected,
            'actual': by_key[key]['decision'],
            'gate_assessments': by_key[key]['gate_assessments'],
        }
        for key, expected in historical.items()
        if by_key[key]['decision'] != expected
    ]
    selected = sorted(item['unit_key'] for item in decisions if item['decision'] == 'agent_review')
    expected_selected = sorted(benchmark['expected_review_unit_keys'])
    properties = Counter(item.get('property_name') for item in benchmark['units'])
    property_decisions = {}
    for unit, decision in zip(benchmark['units'], decisions):
        name = unit.get('property_name')
        property_decisions.setdefault(name, Counter())[decision['decision']] += 1
    return {
        'kind': 'historical_policy_replay',
        'audited_at': benchmark['audited_at'],
        'not_live_inventory': True,
        'normalized_client_gates': normalized_client_gates(benchmark['client']),
        'observation_count': len(decisions),
        'property_unit_counts': dict(sorted(properties.items())),
        'property_decision_counts': {
            name: dict(sorted(counts.items()))
            for name, counts in sorted(property_decisions.items())
        },
        'decision_counts': dict(sorted(Counter(item['decision'] for item in decisions).items())),
        'selected_unit_keys': selected,
        'expected_selected_unit_keys': expected_selected,
        'missing_expected_leads': sorted(set(expected_selected) - set(selected)),
        'unexpected_leads': sorted(set(selected) - set(expected_selected)),
        'confirmed_budget_matches': sum(item['confirmed_budget_match'] for item in decisions),
        'expected_confirmed_budget_matches': benchmark['expected_confirmed_budget_matches'],
        'discrepancy_count': len(discrepancies),
        'discrepancies': discrepancies,
        'decisions': decisions,
        'limitations': [
            'This replays normalized observations and policy only; it does not test HTTP or DOM extraction.',
            'Supplemental records remain historical evidence and are not imported into live inventory.',
        ],
    }
