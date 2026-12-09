from rexs.budget_gate import allow_up_to, hard_ceiling, priced_units_all_over_max, unit_over_hard_max
from rexs.concessions import effective_rent
from rexs.inventory import rank_units, score_unit
from rexs.models import Budget, Evidence, Location, MoveIn, SearchCriteria, UnitOption, Value


def _criteria(max_rent=2000, flexible=False):
    return SearchCriteria(
        generated_at='2026-11-15T00:00:00-06:00',
        reference_date='2026-11-15',
        original_blurb='one bedroom under two thousand with laundry preferred',
        provider='test',
        model='test',
        budget=Budget(
            maximum=Value(value=max_rent, confidence=1, needs_review=False),
            flexibility='flexible' if flexible else 'fixed',
            flexibility_needs_review=False,
        ),
        move_in=MoveIn(),
        unit_options=[UnitOption(bedrooms=1, evidence=Evidence(text='1bed', start=0, end=4), confidence=1, needs_review=False)],
        locations=[Location(name='River North', role='desired', evidence=Evidence(text='River North', start=0, end=11), confidence=1, needs_review=False)],
        requirements=[],
        features=[],
        laundry='in_unit_preferred',
        laundry_needs_review=False,
        scoring_policy={},
        review_notes=[],
        usage={'input_tokens': 0, 'output_tokens': 0},
        judgments={},
    )


def test_hard_ceiling_ignores_flexible():
    assert hard_ceiling(_criteria(flexible=False)) == 2000
    assert hard_ceiling(_criteria(flexible=True)) is None
    assert allow_up_to(_criteria(max_rent=2000)) == 2000
    c = _criteria(max_rent=2000)
    c.budget.tolerance = 100
    assert allow_up_to(c) == 2100


def test_specials_and_exact_max():
    c = _criteria(max_rent=2000)
    # 2200 with 1 month free → ~2016.67, still over an exact $2000 maximum.
    unit = {'rent_min': 2200, 'specials': ['1 month free'], 'rent_confidence': 0.92}
    assert unit_over_hard_max(unit, c) is True
    unit_hi = {'rent_min': 2450, 'specials': ['1.5 months off'], 'rent_confidence': 0.92}
    eff, _ = effective_rent(2450, ['1.5 months off'])
    assert eff == 2143.75
    assert unit_over_hard_max(unit_hi, c) is True
    assert unit_over_hard_max(unit_hi, _criteria(max_rent=2100)) is True


def test_priced_all_over_skips_property():
    c = _criteria(max_rent=1800)
    units = [{'rent_min': 2400}, {'rent_min': 2600}]
    assert priced_units_all_over_max(units, c) is True
    assert priced_units_all_over_max([{'rent_min': None}], c) is False
    # Low-confidence fee noise must not skip the building.
    assert priced_units_all_over_max([{'rent_min': 5000, 'rent_confidence': 0.4}], c) is False
    assert unit_over_hard_max({'rent_min': 5000, 'rent_confidence': 0.4}, c) is False


def _unit(**kwargs):
    base = {
        'property_id': 'p1',
        'property_name': 'A',
        'location_label': 'River North',
        'address': '1 W Grand, Chicago, IL 60654',
        'city_from_address': 'Chicago',
        'state_from_address': 'IL',
        'bedrooms': 1,
        'rent_min': 1900,
        'rent_max': 1900,
        'rent_confidence': 0.92,
        'extract_source': 'network',
        'unit_number': '1204',
        'availability': 'Available now',
    }
    base.update(kwargs)
    return base


def test_rank_drops_over_budget_units():
    c = _criteria(max_rent=2000)
    ranked = rank_units([
        _unit(rent_min=2800, unit_number='1'),
        _unit(rent_min=1900, unit_number='2'),
    ], c)
    assert len(ranked) == 1
    assert ranked[0]['rent_min'] == 1900


def test_rank_drops_wrong_beds_unknown_beds_and_floorplan_ranges():
    c = _criteria(max_rent=3000)
    ranked = rank_units([
        _unit(bedrooms=2, rent_min=2200, unit_number='A'),
        _unit(bedrooms=None, rent_min=1800, unit_number='B'),
        _unit(rent_min=1900, rent_max=4800, rent_confidence=0.85, price_field='floorplan_range', unit_number='C'),
        _unit(extract_source='html_home', rent_min=1950, unit_number='D'),  # homepage marketing
        _unit(rent_min=1950, bathrooms=1, unit_number='E'),  # confirmed
    ], c)
    assert len(ranked) == 1
    assert ranked[0]['rent_min'] == 1950
    assert ranked[0]['bedrooms'] == 1
    assert ranked[0]['confirmed'] is True


def test_rank_rejects_price_without_unit_or_availability():
    c = _criteria(max_rent=3000)
    ranked = rank_units([
        _unit(unit_number=None, availability=None, rent_min=1800),
    ], c)
    assert ranked == []


def test_score_skips_laundry_when_over_budget():
    c = _criteria(max_rent=2000)
    fit = score_unit({'bedrooms': 1, 'rent_min': 3000, 'location_label': 'River North', 'specials': []}, c)
    assert 'over_budget' in fit['hard_failures']
    assert any('Skipped soft prefs' in r for r in fit['reasons'])
