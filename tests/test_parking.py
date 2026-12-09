from io import BytesIO
import json
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from rexs.app import app


@pytest.mark.parametrize(("address", "expected"), [
    ("1502 W Ainslie St Apt 4N", "1502 W Ainslie St, Chicago, IL"),
    ("1000 Lake St #4, Oak Park, IL 60301, USA", "1000 Lake St, Oak Park, IL 60301"),
])
def test_parking_address_lookup(monkeypatch, address, expected):
    def census(url, timeout):
        assert parse_qs(urlsplit(url).query)["address"] == [expected]
        match = {"matchedAddress": expected, "coordinates": {"x": -87.66, "y": 41.96}}
        return BytesIO(json.dumps({"result": {"addressMatches": [match]}}).encode())

    monkeypatch.setattr("rexs.parking.urlopen", census)
    result = TestClient(app).get("/api/parking/address", params={"address": address})
    assert result.status_code == 200
    assert result.json() == {"address": expected, "lat": 41.96, "lng": -87.66}


@pytest.mark.parametrize(("payload", "status"), [
    ({"result": {"addressMatches": []}}, 404),
    ({"result": {"addressMatches": [{}, {}]}}, 409),
    ({"result": {}}, 503),
])
def test_parking_address_unresolved(monkeypatch, payload, status):
    monkeypatch.setattr("rexs.parking.urlopen", lambda *args, **kwargs: BytesIO(json.dumps(payload).encode()))
    result = TestClient(app).get("/api/parking/address", params={"address": "121 Main St"})
    assert result.status_code == status
    assert isinstance(result.json()["detail"], str)


def test_parking_geocoder_offline(monkeypatch):
    def offline(*args, **kwargs):
        raise URLError("offline")

    monkeypatch.setattr("rexs.parking.urlopen", offline)
    client = TestClient(app)
    assert client.get("/api/parking/address", params={"address": "Chicago, IL 60640"}).status_code == 422
    assert client.get("/api/parking/address", params={"address": "121 Main St"}).status_code == 503


def test_street_overlay_filters_distance_price_and_entire_visit(tmp_path, monkeypatch):
    point = {"lng": -87.65, "lat": 41.94, "arrival": 1000, "departure": 2000}

    def curb(identifier, *, free=True, arrival=1000, departure=2000, lat=41.94):
        return {
            "id": identifier, "type": "Feature",
            "properties": {"street": "Test street, north side", "source": "Test fixture", "free": free,
                           "arrival": arrival, "departure": departure},
            "geometry": {"type": "LineString", "coordinates": [[-87.68, lat], [-87.62, lat]]},
        }

    path = tmp_path / "curbs.geojson"
    path.write_text(json.dumps({"type": "FeatureCollection", "features": [
        curb("crosses-radius"), curb("paid", free=False), curb("far", lat=41.95),
        curb("starts-late", arrival=1001), curb("ends-early", departure=1999),
    ]}))
    monkeypatch.setenv("REXS_PARKING_GEOJSON", str(path))
    client = TestClient(app)
    result = client.get("/api/parking/streets", params=point)
    assert result.status_code == 200
    assert result.json() == {"type": "FeatureCollection", "available": True, "features": [curb("crosses-radius")]}
    empty = client.get("/api/parking/streets", params={**point, "departure": 2001})
    assert empty.json() == {"type": "FeatureCollection", "available": True, "features": []}


def test_street_overlay_reports_missing_and_broken_sources(tmp_path, monkeypatch):
    client = TestClient(app)
    params = {"lng": -87.65, "lat": 41.94, "arrival": 1000, "departure": 2000}
    monkeypatch.delenv("REXS_PARKING_GEOJSON", raising=False)
    assert client.get("/api/parking/streets", params=params).json() == {
        "type": "FeatureCollection", "available": False, "features": [],
    }
    assert client.get("/api/parking/streets", params={**params, "departure": 999}).status_code == 422
    path = tmp_path / "invalid.geojson"
    path.write_text('{"type": "FeatureCollection"}')
    monkeypatch.setenv("REXS_PARKING_GEOJSON", str(path))
    assert client.get("/api/parking/streets", params=params).status_code == 503
