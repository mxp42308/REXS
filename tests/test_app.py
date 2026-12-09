from fastapi.testclient import TestClient

from rexs.app import app
from tests.helpers import FixtureProvider, SAMPLE

HEADERS={'X-REXS-Client':'brief-ui'}


def test_interpret_endpoint(monkeypatch):
    monkeypatch.setattr(app.state,'provider',FixtureProvider())
    with TestClient(app) as client:
        r=client.post('/api/interpret',json={'blurb':SAMPLE},headers=HEADERS)
        assert r.status_code==200
        assert r.json()['kind']=='search_criteria'
        assert r.json()['budget']['maximum']['value'] is None
        assert r.headers['cache-control']=='no-store'


def test_missing_key_returns_actionable_error(monkeypatch):
    monkeypatch.delenv('TYPESAFE_API_KEY',raising=False)
    with TestClient(app) as client:
        r=client.post('/api/interpret',json={'blurb':SAMPLE},headers=HEADERS)
        assert r.status_code==503
        assert 'environment settings' in r.json()['detail']
        assert client.get('/api/health').json()['jev_key_configured'] is False


def test_cross_origin_and_missing_header_rejected():
    with TestClient(app) as client:
        assert client.post('/api/interpret',json={'blurb':SAMPLE}).status_code==403
        assert client.post('/api/interpret',json={'blurb':SAMPLE},headers={**HEADERS,'Origin':'https://other.example'}).status_code==403


def test_body_bounds_and_blank_notes():
    with TestClient(app) as client:
        assert client.post('/api/interpret',json={'blurb':' '*20},headers=HEADERS).status_code==422
        assert client.post('/api/interpret',json={'blurb':'x'*10001},headers=HEADERS).status_code==422
        assert client.post('/api/interpret',content='x'*50001,headers={**HEADERS,'Content-Type':'application/json'}).status_code==413


def test_static_ui_security_and_schema():
    with TestClient(app) as client:
        r=client.get('/')
        assert r.status_code==200 and 'screen-input' in r.text
        assert 'screen-refine' in r.text
        assert 'screen-scan' in r.text
        assert 'progress-bar' in r.text
        assert 'live-map' in r.text
        assert 'results-map' in r.text
        assert 'fx-root' in r.text
        assert 'tile.openstreetmap.org' in r.headers['content-security-policy']
        assert 'basemaps.cartocdn.com' in r.headers['content-security-policy']
        assert 'frame-ancestors' in r.headers['content-security-policy']
        js=client.get('/static/app.js')
        assert js.status_code==200
        assert 'runFullScan' in js.text
        assert 'renderMap' in js.text
        assert 'loadMapConfig' in js.text
        assert 'looked at' in js.text
        assert 'WAVE_SIZE' not in js.text
        assert client.get('/static/vendor/leaflet.js').status_code==200
        assert client.get('/static/fx/fx.js').status_code==200
        schema=client.get('/openapi.json').json()
        assert schema['components']['schemas']['InterpretInput']['required']==['blurb']
        scan=schema['components']['schemas']['ScanInventoryInput']['properties']
        assert scan['property_limit']['default'] == 8


def test_map_config_uses_carto_when_key_set(monkeypatch):
    monkeypatch.setenv('CARTO_API_KEY', 'test-carto-key')
    with TestClient(app) as client:
        r = client.get('/api/map-config')
        assert r.status_code == 200
        data = r.json()
        assert data['provider'] == 'carto'
        assert 'key=test-carto-key' in data['url']
        assert data['dark_css'] is False


def test_location_options_nearby():
    with TestClient(app) as client:
        r=client.get('/api/location-options',params=[('focus','River North'),('focus','West Loop')])
        assert r.status_code==200
        data=r.json()
        assert 'River North' in data['selected']
        assert data['nearby']
        assert 'all_labels' in data


def test_key_never_returned(monkeypatch):
    monkeypatch.setenv('TYPESAFE_API_KEY','unit-test-key-must-not-leak')
    monkeypatch.setenv('TINYFISH_API_KEY','tinyfish-key-must-not-leak')
    with TestClient(app) as client:
        r=client.get('/api/health')
        assert r.json()['jev_key_configured']
        assert 'unit-test-key-must-not-leak' not in r.text
        assert 'tinyfish-key-must-not-leak' not in r.text
