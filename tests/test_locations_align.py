from rexs.locations_align import align_location_records, nearby_labels, resolve_registry_label
from rexs.models import Evidence, Location


def _loc(name, role='desired'):
    return Location(name=name, role=role, evidence=Evidence(text=name, start=0, end=len(name)), confidence=0.9, needs_review=False)


def test_resolve_common_aliases():
    assert resolve_registry_label('river north') == 'River North'
    assert resolve_registry_label('west loop') == 'West Loop'
    assert resolve_registry_label('loop') == 'The Loop'
    assert resolve_registry_label('fultpon market') == 'West Loop'
    assert resolve_registry_label('Location') is None
    assert resolve_registry_label('South') is None
    assert resolve_registry_label('River') is None


def test_align_drops_junk_desired_to_unclear():
    rows = align_location_records([
        _loc('river north'),
        _loc('Location'),
        _loc('South'),
        _loc('west loop'),
        _loc('loop'),
    ])
    desired = [r.name for r in rows if r.role == 'desired']
    assert desired == ['River North', 'West Loop', 'The Loop']
    unclear = {r.name for r in rows if r.role == 'unclear'}
    assert 'Location' in unclear and 'South' in unclear


def test_nearby_labels_for_refine_toggles():
    data = nearby_labels(['River North', 'West Loop'])
    assert 'River North' in data['selected']
    assert 'West Loop' in data['selected']
    assert data['nearby']
    assert 'River North' not in data['nearby']
    assert 'West Loop' not in data['nearby']
    # Adjacent areas from either seed should appear.
    assert any(n in data['nearby'] for n in ('The Loop', 'Streeterville', 'River West', 'Old Town'))
