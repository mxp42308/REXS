from datetime import date

from fastapi.testclient import TestClient

from rexs.app import app
from rexs.interpret import interpret
from rexs.search import search_inventory
from tests.helpers import SAMPLE, FixtureProvider

HEADERS = {'X-REXS-Client': 'brief-ui'}


def inventory(units):
    return '<html><script type="application/json">' + __import__('json').dumps(units) + '</script></html>'


def unit(**overrides):
    row = {
        'apartment_number': '204', 'bedrooms': 1, 'bathrooms': 1, 'square_feet': 700,
        'rent_min': 1900, 'rent_max': 1900, 'available_display': 'Available now',
        'permalink': '/units/204', 'floorplan_title': 'A1',
        'lease_link_data': {'start_date': '2026-10-01', 'end_date': '2026-11-01'},
    }
    row.update(overrides)
    return row


def registry():
    def prop(name, location, url):
        return {'id': name, 'name': name, 'location_label': location, 'city_from_address': 'Chicago', 'address': '1 Main St', 'website_url': url}
    return {'properties': [
        prop('One', 'Streeterville', 'https://one.example/'),
        prop('Two', 'Lakeview', 'https://two.example/'),
        prop('Gap', 'Lincoln Park', None),
        prop('Work', 'Evanston', 'https://evanston.example/'),
    ]}


def test_four_gates_keep_one_unit_and_skip_other_neighborhoods():
    criteria = interpret(SAMPLE, FixtureProvider(), date(2026, 10, 6))
    opened = []
    pages = {
        'https://one.example/': inventory([
            unit(),
            unit(apartment_number='205', permalink='/units/205', lease_link_data={'start_date': '2026-12-01', 'end_date': '2026-12-31'}),
            unit(apartment_number='206', permalink='/units/206', bedrooms=0, rent_min=2400, rent_max=2400),
            unit(apartment_number='301', permalink='/units/301', bedrooms=3, rent_min=1800, rent_max=1800),
        ]),
        'https://two.example/': inventory([unit(apartment_number='10', permalink='/units/10')]),
    }

    def fetch(url):
        opened.append(url)
        if url not in pages:
            raise TimeoutError(url)
        return pages[url]

    result = search_inventory(criteria, registry(), fetch=fetch, limit=10)
    assert {'https://one.example/', 'https://two.example/'} <= set(opened)
    assert 'https://one.example/units/204' in opened
    # Date-compatible status can only be finalized after exact-unit enrichment.
    assert 'https://one.example/units/205' in opened
    assert [item['unit_number'] for item in result['eligible']] == ['204', '10']
    assert result['excluded_counts']['too_late'] == 1
    assert result['excluded_counts']['over_budget'] == 1
    assert result['excluded_counts']['wrong_unit_type'] == 1
    assert result['sites_without_website'] == 1
    assert result['eligible'][0]['decision'] == 'agent_review'
    assert result['criteria']['original_blurb'] == SAMPLE


def test_available_now_and_earlier_dates_fit_a_later_move_in():
    criteria = interpret(SAMPLE, FixtureProvider(), date(2026, 10, 6))
    criteria.move_in.date = '2026-11-01'
    criteria.move_in.relation = 'by'
    page = '''<html>
      <table><tr class="availability_item">
        <td class="availability_item__name">Studio</td>
        <td class="availability_item__bath">1 Bath</td>
        <td class="availability_item__price">$1,400</td>
        <td class="availability_item__availability">Available Now</td>
      </tr><tr class="availability_item">
        <td>1 Bed</td><td>1 Bath</td><td>$1,800</td><td>Available October 1</td>
      </tr><tr class="availability_item">
        <td>1 Bed</td><td>1 Bath</td><td>$1,750</td><td>Available December 1</td>
      </tr><tr class="availability_item">
        <td>1 Bed</td><td>1 Bath</td><td>$1,600</td><td>Call for Availability</td>
      </tr></table>
      <article data-price="1900" data-variant="1.0bd 1.0ba" data-dimension9="Now" data-gtm-name="Unit 12">
        <a href="/units/12">Unit 12</a>
      </article>
    </html>'''
    result = search_inventory(criteria, {'properties': [{'id': '1', 'name': 'Belmont', 'location_label': 'Lakeview', 'website_url': 'https://belmont.example/'}]}, fetch=lambda url: page)
    labels = {(item['unit_number'], item['availability']) for item in result['eligible']}
    assert ('Studio', 'Available Now') in {(item['unit_number'], item['availability']) for item in result['eligible']}
    assert any(item['availability'] == 'Available October 1' for item in result['eligible'])
    assert any(item['unit_url'] == 'https://belmont.example/units/12' for item in result['eligible'])
    assert not any(item['availability'] == 'Available December 1' for item in result['eligible'])
    assert not any(item['availability'] == 'Call for Availability' for item in result['eligible'])
    assert result['excluded_counts']['too_late'] == 1
    assert labels


def test_link_without_address_does_not_abort_the_search():
    criteria = interpret(SAMPLE, FixtureProvider(), date(2026, 10, 6))
    page = '<html><a href>Available units</a><a>floor plan</a></html>'
    result = search_inventory(criteria, {'properties': [{'id': '1', 'name': 'One', 'location_label': 'Streeterville', 'website_url': 'https://one.example/'}]}, fetch=lambda url: page)
    assert result['fetch_failures'] == 0
    assert result['pages_without_units'] == 1


def test_rent_can_run_150_above_the_stated_amount():
    criteria = interpret(SAMPLE, FixtureProvider(), date(2026, 10, 6))
    page = inventory([
        unit(apartment_number='210', permalink='/units/210', rent_min=2140, rent_max=2140),
        unit(apartment_number='220', permalink='/units/220', rent_min=2200, rent_max=2200),
    ])
    result = search_inventory(criteria, {'properties': [{'id': '1', 'name': 'One', 'location_label': 'Streeterville', 'website_url': 'https://one.example/'}]}, fetch=lambda url: page)
    assert [item['unit_number'] for item in result['eligible']] == ['210']
    assert result['price_ceiling'] == 2150
    assert result['excluded_counts']['over_budget'] == 1


def test_fixed_comparison_amount_does_not_receive_unapproved_upside():
    criteria = interpret(SAMPLE, FixtureProvider(), date(2026, 10, 6))
    criteria.budget.target.value = 2100.0
    criteria.budget.flexibility = 'fixed'
    page = inventory([
        unit(apartment_number='2100', permalink='/units/2100', rent_min=2100, rent_max=2100),
        unit(apartment_number='2101', permalink='/units/2101', rent_min=2101, rent_max=2101),
    ])
    result = search_inventory(criteria, {'properties': [{'id': '1', 'name': 'One', 'location_label': 'Streeterville', 'website_url': 'https://one.example/'}]}, fetch=lambda url: page)
    assert result['price_ceiling'] == 2100
    assert [item['unit_number'] for item in result['eligible']] == ['2100']


def test_available_now_does_not_override_a_closed_lease_start_window():
    criteria = interpret(SAMPLE, FixtureProvider(), date(2026, 10, 6))
    criteria.move_in.date = '2026-11-25'
    page = inventory([unit(
        apartment_number='307', available_display='Available Now',
        lease_link_data={'start_date': '2026-10-04', 'end_date': '2026-11-03'},
    )])
    result = search_inventory(criteria, {'properties': [{'id': '1', 'name': 'Bush', 'location_label': 'Streeterville', 'website_url': 'https://bush.example/'}]}, fetch=lambda url: page)
    assert result['eligible'] == []
    rejected = result['unit_decisions'][0]
    assert rejected['decision'] == 'excluded'
    availability = next(item for item in rejected['gate_assessments'] if item['gate_id'] == 'availability')
    assert availability['status'] == 'unmet'
    assert availability['reason'] == 'window_closed'


def test_requested_date_is_inclusive_at_both_lease_window_endpoints():
    criteria = interpret(SAMPLE, FixtureProvider(), date(2026, 10, 6))
    criteria.move_in.date = '2026-11-25'
    page = inventory([
        unit(
            apartment_number='START', permalink='/units/start',
            available_display='Available Nov 25',
            lease_link_data={'start_date': '2026-11-25', 'end_date': '2026-12-25'},
        ),
        unit(
            apartment_number='END', permalink='/units/end',
            available_display='Available Nov 1',
            lease_link_data={'start_date': '2026-11-01', 'end_date': '2026-11-25'},
        ),
    ])
    result = search_inventory(criteria, {'properties': [{'id': '1', 'name': 'One', 'location_label': 'Streeterville', 'website_url': 'https://one.example/'}]}, fetch=lambda url: page)
    assert {item['unit_number'] for item in result['eligible']} == {'START', 'END'}


def test_unknown_price_is_preserved_as_unverified_with_property_coverage():
    criteria = interpret(SAMPLE, FixtureProvider(), date(2026, 10, 6))
    page = inventory([unit(rent_min=None, rent_max=None)])
    result = search_inventory(criteria, {'properties': [{'id': '1', 'name': 'One', 'location_label': 'Streeterville', 'website_url': 'https://one.example/'}]}, fetch=lambda url: page)
    assert result['eligible'] == []
    held = result['unit_decisions'][0]
    assert held['decision'] == 'unverified'
    assert held['decision_reason'] == 'price_unknown'
    assert result['property_coverage'][0]['status'] == 'inventory_extracted'
    assert result['property_coverage'][0]['raw_unit_count'] == 1
    assert result['property_coverage'][0]['distinct_unit_count'] == 1


def test_secondary_preferences_do_not_restore_a_failed_gate():
    criteria = interpret(SAMPLE, FixtureProvider(), date(2026, 10, 6))
    page = inventory([unit(floorplan_title='gym kitchen bathroom', rent_min=4000, rent_max=4000)])
    result = search_inventory(criteria, {'properties': [{'id': '1', 'name': 'One', 'location_label': 'Streeterville', 'website_url': 'https://one.example/'}]}, fetch=lambda url: page)
    assert result['eligible'] == []
    assert result['excluded_counts']['over_budget'] == 1


def test_client_ready_does_not_publish_internal_review_leads():
    criteria = interpret(SAMPLE, FixtureProvider(), date(2026, 10, 6))
    page = inventory([unit()])
    result = search_inventory(
        criteria,
        {'properties': [{'id': '1', 'name': 'One', 'location_label': 'Streeterville', 'website_url': 'https://one.example/'}]},
        fetch=lambda url: page,
        mode='CLIENT_READY',
    )
    assert result['eligible'] == []
    assert result['eligible_count'] == 0
    assert result['decision_counts'] == {'agent_review': 1}


def test_floorplan_unit_and_amenity_pages_describe_the_apartment():
    criteria = interpret(SAMPLE, FixtureProvider(), date(2026, 10, 6))
    criteria.laundry = 'in_unit_required'
    home = '<html><a href="/floorplans/">Floor Plans</a><a href="/amenities/">Amenities</a><a href="/apply">Apply</a></html>'
    listing = inventory([unit(apartment_number='307', permalink='/floorplans/unit-abc/', rent_min=1983, rent_max=1983)])
    amenities = '''<html><ul>
      <li>Rooftop pool</li>
      <li>Fitness center</li>
      <li>Parking garage</li>
      <li>Gym with a boxing ring</li>
      <li>Equal housing opportunity</li>
    </ul></html>'''
    unit_page = '''<html><ul>
      <li>In-unit washer and dryer</li>
      <li>Stainless steel appliances</li>
      <li>Wood flooring</li>
    </ul></html>'''
    opened = []

    def fetch(url):
        opened.append(url)
        if url.rstrip('/').endswith('/floorplans'):
            return listing
        if url.rstrip('/').endswith('/amenities'):
            return amenities
        if '/unit-' in url:
            return unit_page
        return home

    result = search_inventory(criteria, {'properties': [{'id': '1', 'name': 'Bush', 'location_label': 'Streeterville', 'website_url': 'https://bush.example/'}]}, fetch=fetch)
    assert 'https://bush.example/floorplans/' in opened
    assert 'https://bush.example/amenities/' in opened
    assert any('/unit-' in url for url in opened)
    assert not any(url.rstrip('/').endswith('/apply') for url in opened)
    card = result['eligible'][0]
    assert card['unit_number'] == '307'
    assert 'In-unit washer/dryer' in card['unit_amenities']
    assert 'Stainless steel appliances' in card['unit_amenities']
    assert 'Wood flooring' in card['unit_amenities']
    assert 'Rooftop pool' in card['property_amenities']
    assert 'Fitness center' in card['property_amenities']
    assert 'Parking' in card['property_amenities']
    assert 'Gym with a boxing ring' in card['standouts']
    assert 'Equal housing opportunity' not in card['standouts']
    assert not any('do not confirm' in note for note in card['secondary_notes'])


def test_common_floorplan_path_is_tried_when_the_homepage_does_not_link_it():
    criteria = interpret(SAMPLE, FixtureProvider(), date(2026, 10, 6))
    listing = inventory([unit(apartment_number='1401', permalink='/units/1401', rent_min=1925, rent_max=1925)])
    opened = []

    def fetch(url):
        opened.append(url)
        if url.endswith('/floorplans/'):
            return listing
        if url == 'https://avenir.example/':
            return '<html><p>Welcome</p></html>'
        raise TimeoutError(url)

    result = search_inventory(criteria, {'properties': [{'id': '1', 'name': 'Avenir', 'location_label': 'Streeterville', 'website_url': 'https://avenir.example/'}]}, fetch=fetch)
    assert 'https://avenir.example/floorplans/' in opened
    assert [item['unit_number'] for item in result['eligible']] == ['1401']
    assert result['fetch_failures'] == 0


def test_search_opens_every_neighborhood_website(monkeypatch):
    criteria = interpret(SAMPLE, FixtureProvider(), date(2026, 10, 6))
    opened = []
    monkeypatch.setattr('rexs.search.fetch_html', lambda url: opened.append(url) or '<html></html>')
    from rexs.registry import load_registry
    from rexs.search import select_sites
    registry = load_registry()
    result = search_inventory(criteria, registry)
    sites, _ = select_sites(registry, criteria)
    assert result['sites_searched'] == result['sites_in_location'] == len(sites)
    assert result['sites_searched'] > 20
    assert result['sites_remaining'] == 0
    assert {site['website_url'] for site in sites} <= set(opened)


def test_search_endpoint_uses_registry_sites(monkeypatch):
    criteria = interpret(SAMPLE, FixtureProvider(), date(2026, 10, 6)).model_dump(mode='json')
    monkeypatch.setattr('rexs.search.fetch_html', lambda url: inventory([unit()]))
    with TestClient(app) as client:
        response = client.post('/api/search', json={'criteria': criteria, 'limit': 2, 'offset': 0}, headers=HEADERS)
    assert response.status_code == 200
    body = response.json()
    assert body['kind'] == 'inventory_search'
    assert body['sites_searched'] == 2
    assert body['eligible_count'] >= 1
    assert all(item['price'] <= 2000 for item in body['eligible'])


def test_search_plan_reports_total_before_any_website_fetch(monkeypatch):
    criteria = interpret(SAMPLE, FixtureProvider(), date(2026, 10, 6)).model_dump(mode='json')
    opened = []
    monkeypatch.setattr('rexs.search.fetch_html', lambda url: opened.append(url) or '<html></html>')
    with TestClient(app) as client:
        response = client.post('/api/search/plan', json={'criteria': criteria}, headers=HEADERS)
    assert response.status_code == 200
    body = response.json()
    assert body['sites_in_location'] > 20
    assert body['mode'] == 'INTERNAL_REVIEW'
    assert opened == []
