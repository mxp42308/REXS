from rexs.neighborhood_map import neighborhood_geojson, neighborhood_labels


def test_neighborhood_geojson_covers_core_labels():
    labels = set(neighborhood_labels())
    assert 'River North' in labels
    assert 'Lincoln Park' in labels
    assert 'Lakeview' in labels
    geo = neighborhood_geojson()
    assert geo['type'] == 'FeatureCollection'
    assert len(geo['features']) >= 25
    for f in geo['features']:
        assert f['properties']['label']
        assert f['geometry']['type'] in ('Polygon', 'MultiPolygon')
