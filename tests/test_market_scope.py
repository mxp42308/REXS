from rexs.inventory import shortlist_properties
from rexs.market_scope import filter_focus_to_chicago, in_search_market, is_chicago_proper
from rexs.models import Budget, Evidence, Location, MoveIn, SearchCriteria
from rexs.registry import normalized


def _criteria(names):
    locs = [
        Location(name=n, role='desired', evidence=Evidence(text=n, start=0, end=len(n)), confidence=1, needs_review=False)
        for n in names
    ]
    return SearchCriteria(
        generated_at='2026-11-15T00:00:00-06:00',
        reference_date='2026-11-15',
        original_blurb='Looking in ' + ', '.join(names),
        provider='test',
        model='test',
        budget=Budget(),
        move_in=MoveIn(),
        unit_options=[],
        locations=locs,
        requirements=[],
        features=[],
        laundry='unspecified',
        laundry_needs_review=True,
        scoring_policy={},
        review_notes=[],
        usage={'input_tokens': 0, 'output_tokens': 0},
        judgments={},
    )


def test_indiana_excluded_from_chicago_shortlist():
    props, focus, _ = shortlist_properties(_criteria(['River North', 'West Loop']))
    assert focus
    assert props
    assert all(is_chicago_proper(p) for p in props)
    assert all((p.get('state_from_address') or 'IL') != 'IN' for p in props)
    assert all(
        (p.get('city_from_address') or '').casefold() == 'chicago'
        or 'chicago' in (p.get('address') or '').casefold()
        for p in props
    )


def test_naperville_never_shortlisted_even_when_focused():
    props, focus, unmatched = shortlist_properties(_criteria(['Naperville']))
    assert focus == []
    assert props == []
    assert any('Outside Chicago' in u or 'No Chicago' in u for u in unmatched)


def test_evanston_desired_does_not_pull_suburbs_into_river_north_scan():
    props, focus, unmatched = shortlist_properties(_criteria(['River North', 'Evanston']))
    assert 'River North' in focus
    assert all(normalized(x) != normalized('Evanston') for x in focus)
    assert props
    assert all(is_chicago_proper(p) for p in props)
    assert all((p.get('city_from_address') or '').casefold() != 'evanston' for p in props)
    assert any('Outside Chicago' in u for u in unmatched)


def test_oak_park_not_treated_as_chicago_neighborhood():
    assert not is_chicago_proper({
        'location_label': 'Oak Park',
        'city_from_address': 'Oak Park',
        'state_from_address': 'IL',
        'address': '100 Forest Ave, Oak Park, IL 60301, USA',
    })
    assert 'Oak Park' not in filter_focus_to_chicago(['Oak Park', 'River North'])
    assert filter_focus_to_chicago(['Oak Park', 'River North']) == ['River North']


def test_force_exclude_uses_normalized_keys():
    # Regression: exclude set must use normalized('Oak Park') == 'oakpark'
    assert not in_search_market({
        'location_label': 'Oak Park',
        'city_from_address': 'Oak Park',
        'state_from_address': 'IL',
        'address': '100 Forest Ave, Oak Park, IL 60301, USA',
    })
    # Chicago-city address still counts even if the sheet mis-labels neighborhood.
    assert in_search_market({
        'location_label': 'Oak Park',
        'city_from_address': 'Chicago',
        'state_from_address': 'IL',
        'address': '1619 N Neva Ave, Chicago, IL 60707, USA',
    })
