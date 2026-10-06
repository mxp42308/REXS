from rexs.search import parse_html


def test_hydration_assignment_is_decoded_without_eval():
    html = '''<script id="inventory-state">
      window.__STATE__ = {"main":{"units":{"a":{
        "apartment_number":"0711","floorplan_title":"S1","bedrooms":"Studio",
        "bathrooms":"1","square_feet":"401","rent_min":"1,997",
        "available_display":"Available Nov 17","permalink":"/floorplans/unit-abc/",
        "price_entity":{"date":"2026-11-17","term":"12","pricingReflectFees":false},
        "lease_link_data":{"start_date":"2026-11-17","end_date":"2026-12-17"}
      }}}};
    </script>'''
    result = parse_html(html, 'https://live1140.example/floorplans/', '2026-10-05T00:00:00+00:00')
    assert result['adapters_selected'] == ['embedded_apartment_number']
    assert len(result['observations']) == 1
    unit = result['observations'][0]
    assert unit['unit_number'] == '0711'
    assert unit['bedrooms'] == 0
    assert unit['advertised_min'] == 1997
    assert unit['lease_start_max'] == '2026-12-17'
    assert unit['pricing_reflects_fees'] is False


def test_rentcafe_table_preserves_ids_and_shared_page_locator():
    html = '''<table>
      <tr><th>Apartment</th><th>Floor Plan</th><th>Bed/Bath</th><th>Sq. Ft.</th><th>Rent</th><th>Available</th></tr>
      <tr><td>01401</td><td>S1</td><td>Studio / 1 Bath</td><td>348</td><td>$1,925</td><td>10/17/2026</td>
        <td><a href="https://avenir.securecafe.com/onlineleasing/avenir2/oleapplication.aspx?FloorPlanID=6462521&amp;MoveInDate=10%2F17%2F2026&amp;UnitID=48432390&amp;myOlePropertyId=2388097&amp;stepname=RentalOptions">Rental Options</a></td>
      </tr>
    </table>'''
    url = 'https://www.helloavenir.example/availableunits'
    result = parse_html(html, url, '2026-10-05T00:00:00+00:00')
    unit = next(row for row in result['observations'] if row['adapter_id'] == 'rentcafe_table')
    assert unit['unit_number'] == '01401'
    assert unit['unit_url'] == url
    assert unit['link_kind'] == 'inventory_record'
    assert unit['unit_locator'] == {
        'UnitID': '48432390',
        'FloorPlanID': '6462521',
        'myOlePropertyId': '2388097',
    }


def test_uncommon_shared_floorplan_row_keeps_actual_tier_and_securecafe_ids():
    html = '''<table>
      <tr><th>Apartment</th><th>Floor Plan</th><th>Bed/Bath</th><th>Sq. Ft.</th><th>Rent</th><th>Available</th></tr>
      <tr><td>305</td><td>1 Bedroom - 1 Bathroom Tier 05</td><td>1 Bed / 1 Bath</td><td>581</td><td>$1,936</td><td>Now</td>
        <td><a href="https://rentuncommon.securecafe.com/onlineleasing/uncommon0/oleapplication.aspx?FloorPlanID=5291047&amp;UnitID=40736239&amp;myOlePropertyId=1809113&amp;stepname=RentalOptions">Rental Options</a></td>
      </tr>
    </table>'''
    page_url = 'https://www.rentuncommon.com/floorplans/1-bedroom---1-bathroom-tier-07'
    result = parse_html(html, page_url, '2026-10-05T00:00:00+00:00')
    unit = next(row for row in result['observations'] if row['adapter_id'] == 'rentcafe_table')
    assert unit['floorplan'] == '1 Bedroom - 1 Bathroom Tier 05'
    assert unit['unit_url'] == page_url
    assert unit['unit_locator']['UnitID'] == '40736239'
    assert unit['unit_locator']['FloorPlanID'] == '5291047'
