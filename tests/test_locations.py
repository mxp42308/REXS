from datetime import date

from rexs.interpret import interpret
from rexs.locations import location_match, north_grid
from rexs.search import select_sites
from tests.helpers import FixtureProvider, SAMPLE


def prop(name, label, address):
    return {
        'id': name,
        'name': name,
        'location_label': label,
        'city_from_address': 'Chicago',
        'address': address,
        'website_url': f'https://{name.casefold()}.example/',
    }


def lakeview_criteria():
    criteria = interpret(SAMPLE, FixtureProvider(), date(2026, 10, 6))
    for item in criteria.locations:
        item.role = 'desired' if item.name == 'Lakeview' else 'context'
    return criteria


def test_chicago_grid_recognizes_north_addresses_and_numbered_cross_streets():
    assert north_grid('2555 N Clark St, Chicago, IL') == (2555, 'north-address-number')
    assert north_grid('505 W Belmont Ave, Chicago, IL') == (3200, 'numbered-cross-street')


def test_north_lincoln_park_is_included_as_a_lakeview_edge_tradeoff():
    match = location_match(
        prop('Clark', 'Lincoln Park', '2555 N Clark St, Chicago, IL'),
        ['Lakeview'],
    )
    assert match['type'] == 'nearby_edge'
    assert match['requested_location'] == 'Lakeview'
    assert match['approximate_boundary_distance_miles'] == .31


def test_mislabeled_address_inside_lakeview_is_not_lost():
    match = location_match(
        prop('Sheridan', 'Lincoln Park', '3130 N Sheridan Rd, Chicago, IL'),
        ['Lakeview'],
    )
    assert match['type'] == 'address_in_requested_area'
    assert match['approximate_boundary_distance_miles'] == 0


def test_farther_south_lincoln_park_is_not_added_to_lakeview():
    assert location_match(
        prop('Armitage', 'Lincoln Park', '1800 N Clark St, Chicago, IL'),
        ['Lakeview'],
    ) is None


def test_explicit_required_location_disables_nearby_edge_expansion():
    criteria = lakeview_criteria()
    criteria.requirements[0].topic = 'location'
    criteria.requirements[0].priority = 'required'
    registry = {'properties': [
        prop('Exact', 'Lakeview', '3300 N Clark St, Chicago, IL'),
        prop('Edge', 'Lincoln Park', '2555 N Clark St, Chicago, IL'),
    ]}
    sites, _missing = select_sites(registry, criteria)
    assert [item['name'] for item in sites] == ['Exact']


def test_non_strict_location_includes_edge_with_a_visible_reason():
    criteria = lakeview_criteria()
    registry = {'properties': [
        prop('Exact', 'Lakeview', '3300 N Clark St, Chicago, IL'),
        prop('Edge', 'Lincoln Park', '2555 N Clark St, Chicago, IL'),
    ]}
    sites, _missing = select_sites(registry, criteria)
    assert {item['name'] for item in sites} == {'Exact', 'Edge'}
    edge = next(item for item in sites if item['name'] == 'Edge')
    assert edge['location_match']['type'] == 'nearby_edge'
    assert 'Lakeview' in edge['location_match']['reason']
