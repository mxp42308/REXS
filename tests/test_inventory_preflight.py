import asyncio

import pytest

from scripts import inventory_preflight


@pytest.mark.parametrize(
    ('reachable', 'launched', 'exit_code'),
    [(False, True, 1), (True, False, 1), (False, False, 1), (True, True, 0)],
)
def test_preflight_reports_both_checks(monkeypatch, reachable, launched, exit_code):
    calls = []
    urls = ['https://building.example/']

    async def check_connectivity(sources):
        assert sources == urls
        calls.append('connectivity')
        return reachable

    async def check_browser():
        calls.append('browser')
        return launched

    lock = inventory_preflight.tomllib.loads((inventory_preflight.ROOT / 'uv.lock').read_text())
    expected = next(package['version'] for package in lock['package'] if package['name'] == 'playwright')
    monkeypatch.setattr(inventory_preflight, 'version', lambda _: expected)
    monkeypatch.setattr(inventory_preflight, 'check_connectivity', check_connectivity)
    monkeypatch.setattr(inventory_preflight, 'check_browser', check_browser)

    assert asyncio.run(inventory_preflight.main(urls)) == exit_code
    assert calls == ['connectivity', 'browser']
