from rexs.export_excel import matches_to_xlsx


def test_xlsx_is_zip_container():
    payload = matches_to_xlsx([
        {
            'fit_score': 88,
            'tier': 'strong',
            'property_name': '369 Grand',
            'unit_number': '1204',
            'bedrooms': 1,
            'rent_min': 2450,
            'effective_rent': 2300,
            'availability': 'Available now',
            'unit_url': 'https://example.com/u/1204',
            'specials': ['6 weeks free'],
            'address': '369 W Grand Ave, Chicago, IL',
        }
    ])
    assert payload[:2] == b'PK'
    assert len(payload) > 1000


def test_address_dedupe():
    from rexs.inventory import address_belongs_to_property
    meta = {'id': 'p1', 'name': '369 Grand', 'address': '369 W Grand Ave, Chicago, IL 60654'}
    assert address_belongs_to_property(None, meta)
    assert address_belongs_to_property('369 W Grand Ave', meta)
    assert not address_belongs_to_property('1200 S Indiana Ave, Chicago, IL', meta)
