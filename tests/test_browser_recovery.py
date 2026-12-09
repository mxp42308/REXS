import asyncio

from rexs import scrape_engine


def test_unresponsive_connected_browser_is_replaced(monkeypatch):
    monkeypatch.setattr(scrape_engine, 'BROWSER_PAGE_TIMEOUT_S', 0.01)
    monkeypatch.setattr(scrape_engine, 'CONTEXT_CLOSE_TIMEOUT_S', 0.01)
    calls = []

    class StaleBrowser:
        async def close(self):
            calls.append('close')
            await asyncio.Future()

    class StaleDriver:
        async def stop(self):
            calls.append('stop')
            await asyncio.Future()

    class HealthyContext:
        async def new_page(self):
            return 'new page'

    async def run():
        state = scrape_engine._browser_state()
        stale = StaleBrowser()
        healthy = object()
        state.update(browser=stale, playwright=StaleDriver())

        async def ensure():
            if state['browser'] is None:
                state['browser'] = healthy
            return state['browser']

        async def new_context(browser):
            if browser is stale:
                await asyncio.Future()
            return HealthyContext()

        monkeypatch.setattr(scrape_engine, '_ensure_browser', ensure)
        monkeypatch.setattr(scrape_engine, '_new_context', new_context)
        _, page = await asyncio.wait_for(scrape_engine._open_property_page(), timeout=1)
        assert page == 'new page'
        assert state['browser'] is healthy
        assert calls == ['close', 'stop']

    asyncio.run(run())


def test_two_unresponsive_browsers_finish_property_with_startup_timeout(monkeypatch):
    monkeypatch.delenv('REXS_INVENTORY_SOURCES', raising=False)
    monkeypatch.delenv('REXS_BROWSER_INVENTORY_RESPONSES', raising=False)
    monkeypatch.setattr(scrape_engine, 'BROWSER_PAGE_TIMEOUT_S', 0.01)
    attempts = []

    async def ensure():
        browser = object()
        scrape_engine._browser_state()['browser'] = browser
        return browser

    async def new_context(browser):
        attempts.append(browser)
        await asyncio.Future()

    async def close():
        scrape_engine._browser_state().update(browser=None, playwright=None)

    async def discard(browser):
        await close()

    monkeypatch.setattr(scrape_engine, '_ensure_browser', ensure)
    monkeypatch.setattr(scrape_engine, '_new_context', new_context)
    monkeypatch.setattr(scrape_engine, '_discard_browser', discard)
    result = asyncio.run(scrape_engine.scrape_property({
        'id': 'browser-recovery-test',
        'website_url': 'https://building.example/',
    }))
    assert len(attempts) == 2 and attempts[0] is not attempts[1]
    assert result['pages_attempted'] == 0
    assert result['timed_out']
    assert result['fetch_errors'][0]['error'] == 'browser_start_timeout'
