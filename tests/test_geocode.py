from rexs import geocode as geocode_mod


def test_geocode_uses_cache(monkeypatch, tmp_path):
    cache_file = tmp_path / 'geocode-cache.json'
    monkeypatch.setattr(geocode_mod, 'CACHE_PATH', cache_file)
    geocode_mod._lock_cache = None
    calls = {'n': 0}

    def fake_urlopen(req, timeout=20):
        calls['n'] += 1
        class Resp:
            def read(self):
                return b'[{"lat":"41.89","lon":"-87.62","display_name":"River North"}]'
            def __enter__(self): return self
            def __exit__(self, *a): return False
        return Resp()

    monkeypatch.setattr(geocode_mod, 'urlopen', fake_urlopen)
    a = geocode_mod.geocode_one('123 N State St, Chicago, IL')
    b = geocode_mod.geocode_one('123 N State St, Chicago, IL')
    assert a['lat'] == 41.89
    assert b['lng'] == -87.62
    assert calls['n'] == 1
