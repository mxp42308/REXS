"""Chicago neighborhood polygons for the refine clickable map."""
from functools import lru_cache
from pathlib import Path

GEOJSON_PATH = Path(__file__).resolve().parents[1] / 'data' / 'chicago-neighborhoods.geojson'


@lru_cache(maxsize=1)
def neighborhood_geojson():
    import json
    if not GEOJSON_PATH.exists():
        return {'type': 'FeatureCollection', 'features': []}
    return json.loads(GEOJSON_PATH.read_text())


def neighborhood_labels():
    return [f['properties']['label'] for f in neighborhood_geojson().get('features') or []]
