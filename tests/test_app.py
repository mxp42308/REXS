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
        assert r.status_code==200 and 'What is your client looking for?' in r.text
        assert 'frame-ancestors' in r.headers['content-security-policy']
        assert client.get('/static/app.js').status_code==200
        schema=client.get('/openapi.json').json()
        assert schema['components']['schemas']['InterpretInput']['required']==['blurb']


def test_key_never_returned(monkeypatch):
    monkeypatch.setenv('TYPESAFE_API_KEY','unit-test-key-must-not-leak')
    with TestClient(app) as client:
        r=client.get('/api/health')
        assert r.json()['jev_key_configured']
        assert 'unit-test-key-must-not-leak' not in r.text
