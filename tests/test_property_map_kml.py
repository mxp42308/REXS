from pathlib import Path

from rexs.property_map_kml import attach_map_overlay, build_overlay, name_key, parse_kml


def test_name_key_strips_noise():
    assert name_key('The Ludlow Apartments*') == 'ludlow'
    assert name_key('Old Town Park') == 'old town park'


def test_parse_and_match_against_registry():
    kml = Path(__file__).resolve().parents[1] / 'data' / 'chicago-property-map.kml'
    if not kml.exists():
        return
    marks = parse_kml(kml)
    assert len(marks) >= 400
    assert any(m['broker_status'] == 'works_with_brokers' for m in marks)
    assert any(m['broker_status'] == 'does_not_pay' for m in marks)

    overlay = build_overlay(kml_path=kml)
    assert overlay['matched_properties'] >= 300
    assert overlay['match_counts']['exact'] >= 200
    # A known building should get coords + broker status.
    sample_id = next(iter(overlay['by_property_id']))
    row = overlay['by_property_id'][sample_id]
    assert row['lat'] is not None and row['lng'] is not None
    assert row['broker_status']
    prop = attach_map_overlay({'id': sample_id, 'name': row.get('registry_name')})
    assert prop.get('lat') == row['lat']
    assert prop.get('broker_status') == row['broker_status']
