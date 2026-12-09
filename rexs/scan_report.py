"""Evidence from a single live scan, independent of saved inventory."""


def property_outcome(result, matches):
    prop = result.get('property') or {}
    errors = result.get('fetch_errors') or []
    denial = next((error for error in errors if error.get('state') == 'blocked'), {})
    observed = result.get('observed_units', result.get('units')) or []
    timed_out = bool(result.get('timed_out') or any('timeout' in (entry.get('error') or '') for entry in errors))
    if result.get('verified_empty'):
        outcome = 'verified_empty'
    elif matches:
        outcome = 'live_matches'
    elif observed:
        outcome = 'filtered_out'
    elif timed_out and result.get('inventory_state') not in ('blocked', 'rate_limited'):
        outcome = 'timed_out'
    else:
        outcome = result.get('inventory_state') or 'failed'

    return {
        'property_id': result.get('property_id'),
        'property_name': prop.get('name'),
        'website_url': prop.get('website_url'),
        'state': result.get('inventory_state') or 'failed',
        'outcome': outcome,
        'snapshot_complete': bool(result.get('snapshot_complete')),
        'verified_empty': bool(result.get('verified_empty')),
        'timed_out': timed_out,
        'pages_attempted': result.get('pages_attempted', 0),
        'pages_readable': result.get('pages_readable', 0),
        'pages': result.get('pages') or [],
        'observed_unit_count': len(observed),
        'match_count': len(matches),
        'observed_units': [
            {key: unit.get(key) for key in (
                'unit_number', 'bedrooms', 'rent_min', 'rent_max', 'availability',
                'source_url', 'price_url', 'observed_at',
            )}
            for unit in observed
        ],
        'specials': result.get('specials') or [],
        'fetch_errors': errors,
        'blocked_url': denial.get('url'),
        'blocked_status': denial.get('status'),
        'blocked_reason': denial.get('error'),
        'blocked_deferred': bool(denial.get('deferred')),
        'blocked_origin_url': denial.get('origin_url'),
        'retry_at': result.get('retry_at'),
    }
