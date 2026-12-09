import asyncio
import json

import httpx
import pytest

from rexs import property_memory, scrape_engine
from rexs.property_http import PropertyHTTPClient
from rexs.property_source import read_source


URL = 'https://leasing.example/availability'
PROPERTY = {'id': 'building', 'website_url': 'https://building.example/'}


def test_access_denied_and_retry_after_open_host_cooldown():
    async def check(status, state):
        seen = []

        def respond(request):
            seen.append(request.url)
            return httpx.Response(status, headers={'Retry-After': '600'})

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as session:
            async with PropertyHTTPClient(session=session, min_interval=0) as client:
                first = await client.get(URL, timeout=1)
                another = await client.get(URL + '/other', timeout=1)
        assert first.state == another.state == state
        assert first.retry_at and another.retry_at
        assert another.attempts == 0
        assert len(seen) == 1

    asyncio.run(check(403, 'blocked'))
    asyncio.run(check(429, 'rate_limited'))


def test_inventory_redirect_requires_explicit_approval():
    async def check():
        target = 'https://other.example/units'
        seen = []

        def respond(request):
            seen.append(str(request.url))
            if str(request.url) == URL:
                return httpx.Response(302, headers={'Location': target})
            return httpx.Response(200, json={'property_id': PROPERTY['id'], 'complete': True, 'units': []})

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as session:
            async with PropertyHTTPClient(session=session, min_interval=0) as client:
                result = await read_source(client, PROPERTY['id'], [URL], lambda: 1)
                assert result[1] == 'failed'
                assert seen == [URL]
                assert await read_source(client, PROPERTY['id'], [URL, target], lambda: 1) == (
                    [], 'verified', None, None,
                )

    asyncio.run(check())


def test_feed_checks_live_on_each_scan_regardless_of_saved_inventory(tmp_path, monkeypatch):
    monkeypatch.setattr(property_memory, 'MEMORY_DIR', tmp_path)
    monkeypatch.setenv('REXS_INVENTORY_SOURCES', json.dumps({PROPERTY['id']: [URL]}))
    old = property_memory.save_memory(
        PROPERTY['id'], prop=PROPERTY, units=[{'rent_min': 2000}], specials=[],
    )

    async def check():
        payload = {'property_id': PROPERTY['id'], 'complete': False, 'units': []}
        mock = httpx.MockTransport(lambda _: httpx.Response(200, json=payload))
        async with httpx.AsyncClient(transport=mock) as session:
            async with PropertyHTTPClient(session=session, min_interval=0) as client:
                partial = await scrape_engine.scrape_property(PROPERTY, http_client=client)
                assert partial['inventory_state'] == 'failed'
                assert property_memory.load_memory(PROPERTY['id'])['cached_at'] == old['cached_at']
                payload['complete'] = True
                verified = await scrape_engine.scrape_property(PROPERTY, http_client=client)
                assert verified['snapshot_complete'] and verified['verified_empty']
                payload['units'] = [{'unit_number': '301', 'bedrooms': 0, 'rent_min': 1700,
                                     'availability': 'Available Now'}]
                fresh = await scrape_engine.scrape_property(PROPERTY, http_client=client)
                assert not fresh['from_cache'] and not fresh['verified_empty']
                assert fresh['units'][0]['rent_min'] == 1700
                assert fresh['units'][0]['observed_at'] >= verified['observed_at']
                saved = property_memory.load_memory(PROPERTY['id'])
                assert saved['cached_at'] == old['cached_at']
                assert saved['units'] == old['units']

    asyncio.run(check())


def test_browser_challenge_is_classified_before_extraction():
    class Response:
        status = 200
        headers = {'cf-mitigated': 'challenge'}

    class Page:
        url = URL

        async def goto(self, *args, **kwargs):
            return Response()

        async def content(self):
            return '<html><body>Challenge</body></html>'

    result = asyncio.run(scrape_engine._read_page(Page(), URL))
    assert result['state'] == 'blocked'
    assert result['status'] == 200
    assert result['retry_at']
    assert 'text' not in result


def test_feed_validates_identity_prices_availability_and_unit_ids():
    async def check():
        unit = {'unit_number': '1204', 'bedrooms': 1, 'rent_min': 2450, 'availability': 'Now'}
        payload = {'property_id': PROPERTY['id'], 'complete': True, 'units': [unit]}
        transport = httpx.MockTransport(lambda _: httpx.Response(200, json=payload))
        async with httpx.AsyncClient(transport=transport) as session:
            async with PropertyHTTPClient(session=session, min_interval=0) as client:
                async def read():
                    return await read_source(client, PROPERTY['id'], [URL], lambda: 1)

                units, state, _, _ = await read()
                assert state == 'verified'
                assert {key: units[0][key] for key in unit} == unit
                for invalid in (
                    {'property_id': 'different-property'},
                    {'units': [unit, dict(unit, unit_number=' 1204 ')]},
                    {'units': [dict(unit, rent_min=-1)]},
                    {'units': [dict(unit, availability=42)]},
                    {'complete': False},
                    {'next_page': 'https://leasing.example/availability?page=2'},
                ):
                    original = dict(payload)
                    payload.update(invalid)
                    assert (await read())[1] == 'failed'
                    payload.update(original)

    asyncio.run(check())


@pytest.mark.parametrize(('needs_detail', 'blocked'), [(False, False), (True, False), (True, True)])
def test_browser_reads_unit_inventory_and_preserves_snapshot(tmp_path, monkeypatch, needs_detail, blocked):
    from rexs import browser_access, scrape_cache

    monkeypatch.setattr(browser_access, '_cooldowns', {})
    monkeypatch.delenv('REXS_INVENTORY_SOURCES', raising=False)
    monkeypatch.delenv('REXS_BROWSER_INVENTORY_RESPONSES', raising=False)
    monkeypatch.setattr(property_memory, 'MEMORY_DIR', tmp_path / 'memory')
    monkeypatch.setattr(scrape_cache, 'CACHE_DIR', tmp_path / 'cache')
    property_memory.save_memory(
        PROPERTY['id'], prop=PROPERTY, units=[{'unit_number': '1201', 'rent_min': 2200}], specials=[],
    )
    scrape_cache.set_units(PROPERTY['id'], PROPERTY['website_url'], [
        {'unit_number': 'old-cache', 'bedrooms': 0, 'rent_min': 2200},
    ])
    saved = property_memory._path(PROPERTY['id'])
    original = saved.read_bytes()
    home = PROPERTY['website_url']
    availability = home + 'floorplans/'
    detail = availability + 'studio/'
    second_page = availability + '?page=2'
    navigations = []

    class Page:
        def set_default_timeout(self, timeout):
            pass

        async def route(self, *args):
            pass

    class Context:
        async def new_page(self):
            return Page()

        async def close(self):
            pass

    async def browser():
        return object()

    async def context(_):
        return Context()

    async def read(_, url):
        navigations.append(url)
        if url == home:
            return {'final_url': home, 'links': [availability], 'text': 'Building'}
        if url == detail:
            if blocked:
                return {'final_url': detail, 'state': 'blocked', 'status': 403,
                        'error': 'HTTP 403', 'retry_at': 9999999999}
            return {
                'final_url': detail,
                'text': ('Studio 1 bath 365 sq. ft.\nStarting at $1,610\n'
                         '#514M\n365 sq. ft.\nStarting at $1,610 Available Now\n'
                         '#515M\n365 sq. ft.\nStarting at $1,750 Available Dec 01'),
            }
        if url == second_page:
            return {'final_url': second_page, 'text': 'No units listed on this page.'}
        assert url == availability
        if needs_detail:
            return {
                'final_url': availability,
                'links': [second_page, detail, 'https://unrelated.example/floorplans/studio/'],
                'link_labels': {detail: 'View Floorplan Studio Starting at $1,610 Only 1 left'},
                'text': 'Studio 1 bath 365 sq. ft. Starting at $1,610 Only 1 left',
            }
        return {
            'final_url': availability,
            'links': [detail],
            'text': 'Unit 1204 · 1 Bed · 1 Bath · 680 SF · $2,450 /mo · Available Now',
        }

    monkeypatch.setattr(scrape_engine, '_ensure_browser', browser)
    monkeypatch.setattr(scrape_engine, '_new_context', context)
    monkeypatch.setattr(scrape_engine, '_read_page', read)

    result = asyncio.run(scrape_engine.scrape_property(PROPERTY))
    assert navigations == [home, availability, detail] + ([second_page] if needs_detail and not blocked else [])
    assert result['inventory_state'] == ('blocked' if blocked else 'unverified')
    if blocked:
        assert result['fetch_errors'][0]['status'] == 403
    assert not result['snapshot_complete']
    assert not result.get('verified_empty')
    expected = [] if needs_detail else [('1204', 2450, 'Available Now')]
    if not blocked:
        expected.extend([('514M', 1610, 'Available Now'), ('515M', 1750, 'Available Dec 01')])
    assert [(u['unit_number'], u['rent_min'], u['availability']) for u in result['units']] == expected
    assert all(not u['snapshot_complete'] and u['observed_at'] for u in result['units'])
    assert [entry['url'] for entry in result['pages']] == navigations
    assert saved.read_bytes() == original


def test_public_embedded_inventory_requires_explicit_unit_and_availability():
    from rexs.embedded_inventory import extract_embedded_inventory

    payload = {
        'specials': ['One month free on select leases'],
        'units': [
            {'name': 'Studio', 'unitNumber': '514M', 'beds': 0, 'rent': 1610,
             'availableDate': '2027-01-15'},
            {'unitNumber': '515M', 'beds': 0, 'rent': 1620, 'available': False},
            {'name': 'Floorplan S1', 'beds': 0, 'rent': 1500, 'status': 'Available'},
        ],
    }
    html = '<script type="application/json">' + json.dumps(payload) + '</script>'
    units, specials = extract_embedded_inventory(html, property_meta=PROPERTY, source_url=URL)
    assert [(unit['unit_number'], unit['rent_min'], unit['availability']) for unit in units] == [
        ('514M', 1610, '2027-01-15'),
    ]
    assert specials == ['One month free on select leases']
