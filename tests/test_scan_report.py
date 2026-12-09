import pytest

from rexs.scan_report import property_outcome


@pytest.mark.parametrize(('details', 'matches', 'outcome'), [
    ({'inventory_state': 'unverified', 'observed_units': [{'unit_number': '301'}]}, [], 'filtered_out'),
    ({'inventory_state': 'unverified'}, [{'unit_number': '301'}], 'live_matches'),
    ({'inventory_state': 'unverified'}, [], 'unverified'),
    ({'inventory_state': 'verified', 'verified_empty': True}, [], 'verified_empty'),
    ({'inventory_state': 'failed', 'fetch_errors': [{'error': 'inventory_page_timeout'}]}, [], 'timed_out'),
    ({'inventory_state': 'blocked', 'fetch_errors': [{'state': 'blocked', 'status': 403}]}, [], 'blocked'),
])
def test_scan_report_distinguishes_source_and_filter_outcomes(details, matches, outcome):
    result = {'property_id': 'p1', 'property': {'name': 'Building'}, **details}
    report = property_outcome(result, matches)
    assert report['outcome'] == outcome
    assert report['property_name'] == 'Building'
    assert report['match_count'] == len(matches)
    if outcome == 'blocked':
        assert report['blocked_status'] == 403
