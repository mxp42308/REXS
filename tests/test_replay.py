from rexs.replay import import_benchmark, replay_benchmark


def benchmark():
    rows = [
        ('63elake.com#610M', 1783, '2026-10-12', '2027-02-11', 'matched_building_feature', 'agent_review', True),
        ('live1140.com#0711', 1997, '2026-11-17', '2026-12-17', 'matched_all_units', 'agent_review', True),
        ('63elake.com#606M', 1708, '2026-12-02', '2027-04-03', 'matched_building_feature', 'exclude_late', False),
        ('livethebushtemple.com#307', 1983, '2026-10-04', '2026-11-03', 'matched_all_units', 'hold_move_in_window', False),
        ('livecenturytower.com#1408', 2022, '2026-11-16', '2026-12-16', 'unverified_exact_unit', 'hold_laundry', False),
        ('helloavenir.com#1401', '1,925', None, None, 'matched_all_units', 'agent_review', True),
        ('rentuncommon.com#305', 1936, None, None, 'matched_all_units', 'agent_review', True),
        ('live1140.com#2113', 2122, None, None, 'matched_all_units', 'exclude_price', False),
    ]
    units = []
    for key, rent, start, end, laundry, decision, selected in rows:
        units.append({
            'unit_key': key,
            'property_name': key.split('#')[0],
            'unit_number': key.split('#')[1],
            'source_url': 'https://' + key.split('#')[0] + '/inventory',
            'advertised_starting_rent': rent,
            'lease_start_min': start,
            'lease_start_max': end,
            'availability_display': 'now' if key in ('helloavenir.com#1401', 'rentuncommon.com#305') else 'Available',
            'historical_decision': decision,
            'laundry_status': laundry,
            'selected_for_review_craft': selected,
        })
    return {
        'kind': 'historical-normalized-observation-benchmark',
        'audited_at': '2026-10-05T00:00:00+00:00',
        'not_live_inventory': True,
        'contains_raw_html': False,
        'client': {
            'move_in_date': '2026-11-25',
            'current_total_monthly_spending_usd': 2100,
        },
        'summary': {'extracted_unique_unit_records': len(units)},
        'expected_review_unit_keys': [row[0] for row in rows if row[-1]],
        'expected_confirmed_budget_matches': 0,
        'units': units,
    }


def test_historical_import_preserves_leading_zero_unit_ids_and_normalizes_numbers():
    imported = import_benchmark(benchmark())
    eleven40 = next(row for row in imported['units'] if row['unit_key'] == 'live1140.com#0711')
    assert eleven40['unit_number'] == '0711'
    avenir = next(row for row in imported['units'] if row['unit_key'] == 'helloavenir.com#1401')
    assert avenir['advertised_starting_rent'] == 1925


def test_replay_matches_boundary_decisions_and_never_confirms_unknown_total_cost():
    result = replay_benchmark(benchmark())
    assert result['observation_count'] == 8
    assert result['discrepancy_count'] == 0
    assert result['missing_expected_leads'] == []
    assert result['unexpected_leads'] == []
    assert result['confirmed_budget_matches'] == 0
    assert result['decision_counts'] == {
        'agent_review': 4,
        'exclude_late': 1,
        'exclude_price': 1,
        'hold_laundry': 1,
        'hold_move_in_window': 1,
    }
