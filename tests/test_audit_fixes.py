"""Desired behavior for the audit handoff. These replace defect assertions as the spec."""
import asyncio
import io
from unittest.mock import patch

from openpyxl import load_workbook

from rexs.budget_gate import allow_up_to, unit_over_hard_max
from rexs.concessions import effective_rent
from rexs.export_excel import matches_to_xlsx
from rexs.inventory import (
    address_belongs_to_property,
    discover_inventory_urls,
    parse_units_from_markdown,
    rank_units,
    shortlist_properties,
)
from rexs.models import Evidence, Location, MoveIn, Requirement, UnitOption, Value
from rexs.scan_jobs import _merge_ranked
from tests.test_budget_gate import _criteria, _unit

P = {
    'id': 'fixture',
    'name': 'Fixture Chicago',
    'location_label': 'River North',
    'address': '1 W Grand, Chicago, IL 60654',
    'city_from_address': 'Chicago',
    'state_from_address': 'IL',
    'website_url': 'https://fixture.invalid/',
}


def _brief(**kwargs):
    c = _criteria(max_rent=2000)
    c.laundry = 'unspecified'
    for k, v in kwargs.items():
        setattr(c, k, v)
    return c


def _parse(text):
    return parse_units_from_markdown(text, source_url=P['website_url'] + 'availability', property_meta=P)


def _loc(name):
    return Location(name=name, role='desired', evidence=Evidence(text=name, start=0, end=len(name)), confidence=1, needs_review=False)


def test_move_in_pets_laundry_and_baths_block_shortlist():
    c = _brief()
    c.move_in = MoveIn(date='2026-12-01', relation='by', confidence=1, needs_review=False)
    assert rank_units([_unit(availability='Available 03/01/2027')], c) == []

    c = _brief()
    c.laundry = 'in_unit_required'
    assert rank_units([_unit(laundry='shared_only')], c) == []
    assert rank_units([_unit()], c) == []

    c = _brief()
    c.requirements = [Requirement(
        id='r1', description='Must allow dogs', topic='pets', priority='required',
        importance=3, weight=1, confidence=1,
        evidence=Evidence(text='Must allow dogs', start=0, end=15), needs_review=False,
    )]
    assert rank_units([_unit(pets_allowed=False)], c) == []
    assert rank_units([_unit()], c) == []

    c = _brief()
    c.unit_options = [UnitOption(
        bedrooms=1, bathrooms=2,
        evidence=Evidence(text='1 bed 2 bath', start=0, end=12),
        confidence=1, needs_review=False,
    )]
    assert rank_units([_unit(bathrooms=None)], c) == []
    one_one = UnitOption(bedrooms=1, bathrooms=1, evidence=Evidence(text='1/1', start=0, end=3), confidence=1, needs_review=False)
    two_two = UnitOption(bedrooms=2, bathrooms=2, evidence=Evidence(text='2/2', start=0, end=3), confidence=1, needs_review=False)
    c.unit_options = [one_one, two_two]
    assert rank_units([_unit(bedrooms=1, bathrooms=2, rent_min=1800)], c) == []
    assert len(rank_units([_unit(bedrooms=2, bathrooms=2, rent_min=1800)], c)) == 1


def test_negative_availability_and_ranges_are_not_exact_quotes():
    assert rank_units(_parse('Unit 101 · 1 Bed · Rent $1,900 /mo · Not available'), _brief()) == []
    parsed = _parse('Unit 101 · 1 Bed · From $2,000 - $3,200 · Available now')
    assert parsed
    assert parsed[0]['rent_min'] == 2000
    assert parsed[0]['rent_max'] == 3200
    assert rank_units(parsed, _brief()) == []


def test_concessions_do_not_invent_a_cheaper_rent():
    parsed = _parse('Unit 101 · 1 Bed · Net effective rent $2,000 /mo with 2 months free. Available now')
    assert parsed[0]['effective_rent'] == 2000
    eff, _ = effective_rent(2400, ['2 months free on a 15-month lease'], bedrooms=1)
    assert eff == 2080
    c = _brief()
    c.budget.basis = 'base'
    c.budget.basis_needs_review = False
    offer = ['2 months free on select studios with a 15-month lease. Offer expired October 1, 2026.']
    assert rank_units([_unit(rent_min=2400, rent_max=2400, specials=offer)], c) == []
    c = _brief()
    c.budget.target = Value(value=2000, confidence=1, needs_review=False)
    assert allow_up_to(c) == 2000
    assert unit_over_hard_max(_unit(rent_min=2099, rent_max=2099), c) is True
    assert rank_units([_unit(rent_min=2099, rent_max=2099)], c) == []


def test_neighboring_unit_rows_keep_their_own_prices():
    rows = _parse(
        'Unit 101\n1 Bed\nRent $2,000 /mo\nAvailable now\n'
        'Unit 202\n2 Bed\nRent $2,200 /mo\nAvailable now'
    )
    by_no = {u['unit_number']: u for u in rows}
    assert by_no['101']['rent_min'] == 2000
    assert by_no['101']['bedrooms'] == 1
    assert by_no['202']['rent_min'] == 2200
    assert by_no['202']['bedrooms'] == 2


def test_combined_neighborhood_aliases_resolve():
    for name in ('Lakeshore East', 'Ravenswood'):
        c = _brief()
        c.locations = [_loc(name)]
        props, focus, _notes = shortlist_properties(c)
        assert props
        assert focus


def test_identity_rejects_other_buildings():
    assert address_belongs_to_property('100 State St, Chicago, IL', {'address': '100 Main St, Chicago, IL'}) is False
    assert address_belongs_to_property('100 Main St, Chicago, IL', {'address': '100 Main St, Chicago, IL'}) is True
    foreign = _unit(
        website_url='https://livecommodore.com',
        source_url='https://commodorerva.com/',
        unit_url='https://commodorerva.com/',
    )
    assert rank_units([foreign], _brief()) == []
    assert discover_inventory_urls('https://fixture.invalid/', ['https://other-property.invalid/availability']) == ['https://fixture.invalid/']


def test_price_updates_replace_and_a_finished_empty_snapshot_retracts():
    job = {'matches': [], 'coverage': {}}
    _merge_ranked(job, [_unit(rent_min=1900)])
    _merge_ranked(job, [_unit(rent_min=1950)])
    assert len(job['matches']) == 1
    assert job['matches'][0]['rent_min'] == 1950
    _merge_ranked(job, [])
    assert len(job['matches']) == 1
    _merge_ranked(job, [], property_id='p1', complete=True)
    assert job['matches'] == []


def test_excel_keeps_formula_looking_text_literal():
    book = load_workbook(io.BytesIO(matches_to_xlsx([{'property_name': '=1+1', 'rent_min': 1900}])))
    assert book.active['C2'].data_type == 's'
    assert book.active['C2'].value == '=1+1'
    assert book.active['H2'].data_type == 'n'


def test_stale_memory_and_http_errors_do_not_become_fresh_inventory():
    from rexs import property_memory, scrape_cache, scrape_engine as eng

    async def boom():
        raise AssertionError('browser')

    with patch.object(scrape_cache, 'get_units', return_value=None), \
            patch.object(scrape_cache, 'get_specials', return_value=None), \
            patch.object(property_memory, 'load_memory', return_value={'units': [_unit()], 'specials': [], '_age_s': 6 * 86400}), \
            patch.object(eng, '_ensure_browser', boom):
        result = asyncio.run(eng.scrape_property(P, criteria=_brief()))
    assert result['from_cache'] is False
    assert result['units'] == []
    assert any('AssertionError' in e['error'] for e in result['fetch_errors'])

    async def error_read(page, url):
        return {'url': url, 'final_url': url, 'links': [], 'text': '', 'html': '', 'error': 'HTTP 503'}

    async def fake_browser():
        return object()

    class _Page:
        def set_default_timeout(self, *a):
            pass

        async def route(self, *a):
            pass

    class _Ctx:
        async def new_page(self):
            return _Page()

        async def close(self):
            pass

    async def fake_context(browser):
        return _Ctx()

    import pathlib
    import tempfile

    with tempfile.TemporaryDirectory() as td, \
            patch.object(scrape_cache, 'CACHE_DIR', pathlib.Path(td) / 'cache'), \
            patch.object(property_memory, 'MEMORY_DIR', pathlib.Path(td) / 'memory'), \
            patch.object(eng, '_ensure_browser', fake_browser), \
            patch.object(eng, '_new_context', fake_context), \
            patch.object(eng, '_read_page', error_read), \
            patch.object(eng, '_sem', asyncio.Semaphore(3)):
        asyncio.run(eng.scrape_property(P, criteria=_brief()))
        assert scrape_cache.get_units(P['id'], P['website_url']) is None
        assert property_memory.load_memory(P['id']) is None
