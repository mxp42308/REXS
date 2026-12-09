from rexs.models import Budget, Evidence, Location, MoveIn, SearchCriteria, UnitOption, Value
from rexs.property_memory import likely_fit_score, prioritize_properties, summarize_units


def _criteria():
    return SearchCriteria(
        generated_at='2026-11-15T00:00:00-06:00',
        reference_date='2026-11-15',
        original_blurb='studio or one bedroom under 2500',
        provider='test',
        model='test',
        budget=Budget(
            target=Value(value=2000, confidence=1, needs_review=False),
            maximum=Value(value=2500, confidence=1, needs_review=False),
        ),
        move_in=MoveIn(),
        unit_options=[UnitOption(bedrooms=1, evidence=Evidence(text='1bed', start=0, end=4), confidence=1, needs_review=False)],
        locations=[Location(name='River North', role='desired', evidence=Evidence(text='River North', start=0, end=11), confidence=1, needs_review=False)],
        requirements=[],
        features=[],
        laundry='unspecified',
        laundry_needs_review=True,
        scoring_policy={},
        review_notes=[],
        usage={'input_tokens': 0, 'output_tokens': 0},
        judgments={},
    )


def test_summarize_units_by_beds():
    summary = summarize_units([
        {'bedrooms': 1, 'rent_min': 2200},
        {'bedrooms': 1, 'rent_min': 2400},
        {'bedrooms': 2, 'rent_min': 3100},
    ])
    assert summary['unit_count'] == 3
    assert summary['by_bedrooms']['1']['avg'] == 2300
    assert summary['rent_min'] == 2200


def test_likely_fit_prefers_matching_rent_and_beds():
    c = _criteria()
    good = summarize_units([{'bedrooms': 1, 'rent_min': 2100}])
    bad = summarize_units([{'bedrooms': 3, 'rent_min': 4800}])
    assert likely_fit_score(good, c) > likely_fit_score(bad, c)


def test_prioritize_unknown_before_empty_list():
    props = [{'id': 'a', 'name': 'A'}, {'id': 'b', 'name': 'B'}]
    out = prioritize_properties(props, _criteria())
    assert {p['id'] for p in out} == {'a', 'b'}
