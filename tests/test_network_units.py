from rexs.network_units import units_from_json_payloads


def test_units_from_graphqlish_payload():
    payload = {
        'data': {
            'apartments': [
                {
                    'unitNumber': '1204',
                    'bedrooms': 1,
                    'bathrooms': 1,
                    'minRent': 2450,
                    'squareFeet': 680,
                    'availableDate': '2026-12-01',
                    'floorPlanName': 'A1',
                },
                {
                    'unitNumber': '0802',
                    'bedrooms': 2,
                    'minRent': 3200,
                    'sqft': 980,
                    'availability': 'Available Now',
                },
            ]
        }
    }
    units = units_from_json_payloads(
        [payload],
        property_meta={'id': 'p1', 'name': 'Test', 'location_label': 'River North', 'address': '1 W Grand', 'website_url': 'https://ex.com'},
        source_url='https://ex.com/availability',
    )
    assert len(units) == 2
    assert units[0]['rent_min'] == 2450
    assert units[0]['unit_number'] == '1204'
    assert units[0]['extract_source'] == 'network'
    assert units[0]['price_url'] == 'https://ex.com/availability'
    assert units[0]['price_snippet'] and '2450' in units[0]['price_snippet']

    cited = units_from_json_payloads(
        [{'url': 'https://ex.com/api/units.json', 'payload': payload}],
        property_meta={'id': 'p1', 'name': 'Test', 'location_label': 'River North', 'address': '1 W Grand', 'website_url': 'https://ex.com'},
        source_url='https://ex.com/availability',
    )
    assert cited[0]['price_url'] == 'https://ex.com/api/units.json'
