"""Property inventory reads from configured feeds and rendered availability pages."""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from typing import Callable
from urllib.parse import parse_qs, urljoin, urlsplit

from .budget_gate import hard_ceiling, priced_units_all_over_max
from .property_http import PropertyHTTPClient
from .embedded_inventory import extract_embedded_inventory, extract_inventory_payloads
from .browser_access import cooldown_for, host_key, remember_cooldown, response_error
from .property_source import configured_urls, read_source

PAGE_TIMEOUT_MS = 12_000
NAV_TIMEOUT_MS = 12_000
MAX_FLOORPLAN_DETAILS = 5
MAX_INVENTORY_READS = 8
FLOORPLAN_DETAIL_TIMEOUT_S = 4.0
PROPERTY_BUDGET_S = 30.0  # hard failsafe per building, starts after a scrape slot is free
LEASING_HOSTS = (
    'rentcafe.com', 'securecafe.com', 'realpage.com', 'entrata.com',
    'appfolio.com', 'yardi.com', 'knockrentals.com', 'apartments.com',
)
CONTEXT_CLOSE_TIMEOUT_S = 2.0
BROWSER_START_TIMEOUT_S = 8.0
BROWSER_PAGE_TIMEOUT_S = 4.0
MAX_CONTEXTS = 3

INVENTORY_PATH = re.compile(
    r'(availab|vacanc|vacant|floor.?plan|floorplan|apartments?/|units?/|homes?/|pricing|inventory)',
    re.I,
)
SPECIALS_PATH = re.compile(r'(special|concession|offer|promo|incentive|deal)', re.I)
BLOCKED = re.compile(
    r'(securecafe|rentcafe\.com/.*/(login|guestlogin|userlogin)|facebook\.com|instagram\.com|'
    r'application_authentication|residentlogin)',
    re.I,
)

_sem: asyncio.Semaphore | None = None


def _loop_slots() -> asyncio.Semaphore:
    """Concurrency cap for the running loop. A patched module _sem takes priority."""
    loop = asyncio.get_running_loop()
    sem = getattr(loop, '_rexs_slots', None)
    if sem is None:
        sem = asyncio.Semaphore(MAX_CONTEXTS)
        loop._rexs_slots = sem
    return sem


def configured() -> bool:
    try:
        from playwright.async_api import async_playwright  # noqa: F401
    except ImportError:
        return False
    return True


def _proxy_settings():
    raw = (os.environ.get('PLAYWRIGHT_PROXY') or os.environ.get('SCRAPOXY_MASTER') or '').strip()
    if not raw:
        return None
    return {'server': raw}


def _html_to_text(html: str) -> str:
    if not html:
        return ''
    text = re.sub(r'(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>', ' ', html)
    text = re.sub(r'(?i)<br\s*/?>', '\n', text)
    text = re.sub(r'(?i)</(p|div|li|h[1-6]|tr|td|th|section|article)>', '\n', text)
    text = re.sub(r'(?s)<[^>]+>', ' ', text)
    text = re.sub(r'&nbsp;', ' ', text)
    text = re.sub(r'&amp;', '&', text)
    text = re.sub(r'[ \t]+\n', '\n', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    text = re.sub(r'[ \t]{2,}', ' ', text)
    return text.strip()


def _abs(base, href):
    if not href:
        return None
    u = urljoin(base, href)
    p = urlsplit(u)
    if p.scheme not in ('http', 'https') or not p.netloc:
        return None
    return u


def _same_property_host(homepage, url) -> bool:
    home = urlsplit(homepage or '').netloc.casefold().removeprefix('www.')
    host = urlsplit(url or '').netloc.casefold().removeprefix('www.')
    if not home or not host:
        return False
    if host == home or host.endswith('.' + home) or home.endswith('.' + host):
        return True
    return any(host == known or host.endswith('.' + known) for known in LEASING_HOSTS)


def _redirect_matches(requested, final):
    source, target = urlsplit(requested), urlsplit(final)
    return (
        target.scheme in ('http', 'https')
        and (source.scheme != 'https' or target.scheme == 'https')
        and (source.hostname or '').removeprefix('www.') == (target.hostname or '').removeprefix('www.')
        and source.path.rstrip('/') == target.path.rstrip('/')
        and source.query == target.query
    )


def discover_inventory_urls(homepage, links, max_urls=1):
    ranked = []
    for href in links or []:
        u = _abs(homepage, href)
        if not u or BLOCKED.search(u) or not _same_property_host(homepage, u):
            continue
        path = urlsplit(u).path or '/'
        score = 0
        if INVENTORY_PATH.search(path) or INVENTORY_PATH.search(u):
            score += 5
        if re.search(r'availab|vacanc|vacant', path, re.I):
            score += 6
        if re.search(r'floor', path, re.I):
            score += 3
        if score:
            ranked.append((score, u))
    out, seen = [], set()
    home_key = homepage.rstrip('/').casefold()
    for _, u in sorted(ranked, key=lambda x: (-x[0], x[1])):
        key = u.rstrip('/').casefold()
        if key in seen or key == home_key:
            continue
        seen.add(key)
        out.append(u)
        if len(out) >= max_urls:
            break
    return out


def discover_floorplan_details(listing_url, links, labels, criteria):
    """Choose public detail links from the listing, favoring relevant priced plans."""
    from .inventory import _beds_from_text

    listing = urlsplit(listing_url)
    parent = listing.path.rstrip('/')
    wanted_beds = {option.bedrooms for option in criteria.unit_options or []} if criteria else set()
    ranked = []
    seen = set()
    for url in links:
        parts = urlsplit(url)
        normalized = parts._replace(fragment='').geturl()
        if (normalized in seen or normalized == listing_url or BLOCKED.search(normalized)
                or parts.scheme not in ('http', 'https') or parts.username is not None
                or host_key(url) != host_key(listing_url)
                or (listing.scheme == 'https' and parts.scheme != 'https')):
            continue
        label = labels.get(url, '')
        path = parts.path.rstrip('/')
        descendant = parent and path.startswith(parent + '/') and path != parent
        detail_label = re.search(r'\b(?:view|see|check)\s+(?:the\s+)?(?:units?|floor\s*plans?|details|availability)\b', label, re.I)
        if not descendant and not detail_label:
            continue
        if re.search(r'/(?:apply|login|contact|schedule|tour|pdf)(?:/|$)', path, re.I):
            continue
        if re.search(r'\.(?:pdf|jpe?g|png|svg|webp|zip)$', path, re.I):
            continue
        beds = _beds_from_text(label)
        if wanted_beds and beds is not None and beds not in wanted_beds:
            continue
        seen.add(normalized)
        priced = bool(re.search(r'\$\s*[\d,]{3,}', label))
        vacancy = bool(re.search(r'\b(?:available|left)\b', label, re.I))
        contact_only = bool(re.search(r'\b(?:contact us|join (?:the )?waitlist|unavailable)\b', label, re.I))
        ranked.append(((contact_only, not priced, not vacancy, beds not in wanted_beds), normalized))
    ranked.sort(key=lambda item: item[0])
    return [url for _, url in ranked[:MAX_FLOORPLAN_DETAILS]]


def _pagination_links(url, links):
    current = urlsplit(url)
    for link in links:
        candidate = urlsplit(link)
        if (candidate.hostname != current.hostname or candidate.scheme != current.scheme
                or candidate.path.rstrip('/') != current.path.rstrip('/') or candidate.fragment):
            continue
        query = parse_qs(candidate.query)
        if any(key in query for key in ('page', 'pagenumber', 'page_number', 'offset')):
            yield link


def discover_specials_urls(homepage, links, max_urls=1):
    ranked = []
    for href in links or []:
        u = _abs(homepage, href)
        if not u or BLOCKED.search(u) or not _same_property_host(homepage, u):
            continue
        path = urlsplit(u).path or '/'
        score = 0
        if SPECIALS_PATH.search(path) or SPECIALS_PATH.search(u):
            score += 6
        if score:
            ranked.append((score, u))
    out, seen = [], set()
    home_key = homepage.rstrip('/').casefold()
    for _, u in sorted(ranked, key=lambda x: (-x[0], x[1])):
        key = u.rstrip('/').casefold()
        if key in seen or key == home_key:
            continue
        seen.add(key)
        out.append(u)
        if len(out) >= max_urls:
            break
    return out


def _browser_state():
    loop = asyncio.get_running_loop()
    state = getattr(loop, '_rexs_browser_state', None)
    if state is None:
        state = {'lock': asyncio.Lock(), 'browser': None, 'playwright': None}
        loop._rexs_browser_state = state
    return state


async def _bounded_cleanup(close):
    task = asyncio.create_task(close())
    try:
        done, _ = await asyncio.wait({task}, timeout=CONTEXT_CLOSE_TIMEOUT_S)
        if done:
            task.result()
    except Exception:
        pass
    finally:
        if not task.done():
            task.cancel()


async def _close_browser(browser, playwright):
    if browser:
        await _bounded_cleanup(browser.close)
    if playwright:
        await _bounded_cleanup(playwright.stop)


async def _ensure_browser():
    from playwright.async_api import async_playwright

    state = _browser_state()
    async with state['lock']:
        browser = state['browser']
        if browser and browser.is_connected():
            return browser
        stale_driver = state['playwright']
        state.update(browser=None, playwright=None)
        await _close_browser(browser, stale_driver)
        playwright = None
        try:
            async with asyncio.timeout(BROWSER_START_TIMEOUT_S):
                playwright = await async_playwright().start()
                browser = await playwright.chromium.launch(
                    headless=True, timeout=BROWSER_START_TIMEOUT_S * 1000,
                )
        except BaseException:
            await _close_browser(None, playwright)
            raise
        state.update(browser=browser, playwright=playwright)
        return browser


async def _discard_browser(expected):
    state = _browser_state()
    async with state['lock']:
        browser = state['browser']
        if expected is not None and browser is not expected:
            return
        playwright = state['playwright']
        state.update(browser=None, playwright=None)
    await _close_browser(browser, playwright)


async def shutdown_browser():
    await _discard_browser(None)


async def _open_property_page():
    for attempt in range(2):
        browser = await _ensure_browser()
        context = None
        try:
            async with asyncio.timeout(BROWSER_PAGE_TIMEOUT_S):
                context = await _new_context(browser)
                return context, await context.new_page()
        except TimeoutError:
            # is_connected describes the connection, not whether Chromium responds.
            await _discard_browser(browser)
            if attempt:
                raise
        except BaseException:
            if context:
                await _bounded_cleanup(context.close)
            raise


async def _new_context(browser):
    proxy = _proxy_settings()
    return await browser.new_context(
        locale='en-US',
        timezone_id='America/Chicago',
        proxy=proxy,
    )


async def _collect_links(page, base_url):
    try:
        anchors = await page.eval_on_selector_all(
            'a[href]',
            """els => els.map(a => {
                let label = [a.innerText, a.getAttribute('aria-label')].filter(Boolean).join(' ');
                const card = a.closest('li, article, [class*="card"], [class*="floorplan"]');
                const cardText = card?.innerText?.trim();
                if (cardText && cardText.length <= 400) label += ' ' + cardText;
                return [a.getAttribute('href'), label.slice(0, 500)];
            })""",
        )
    except Exception:
        anchors = []
    out, labels, seen = [], {}, set()
    for href, label in anchors or []:
        if not href or href.startswith(('#', 'javascript:', 'mailto:', 'tel:')):
            continue
        abs_url = urljoin(base_url, href)
        key = abs_url.rstrip('/').casefold()
        if label and len(label) > len(labels.get(abs_url, '')):
            labels[abs_url] = label
        if key in seen:
            continue
        seen.add(key)
        out.append(abs_url)
    return out, labels


async def _read_page(page, url: str) -> dict:
    """Read rendered HTML after validating the main navigation response."""
    try:
        response = await page.goto(url, wait_until='domcontentloaded', timeout=NAV_TIMEOUT_MS)
    except Exception as e:
        return {'url': url, 'final_url': url, 'error': f'{type(e).__name__}: {e}'[:240], 'text': '', 'links': [], 'html': '', 'title': ''}
    final = page.url or url
    status = response.status if response else None
    headers = dict(response.headers) if response else {}
    html = ''
    if status == 200:
        try:
            html = await asyncio.wait_for(page.content(), timeout=5)
        except Exception:
            pass
    failure = response_error(status, headers, html)
    if failure:
        return {'url': url, 'final_url': final, **failure}
    try:
        title = await asyncio.wait_for(page.title(), timeout=2)
    except Exception:
        title = ''
    text = _html_to_text(html)
    if len(text) < 80:
        try:
            text = await asyncio.wait_for(page.inner_text('body'), timeout=3) or text
        except Exception:
            pass
    links, link_labels = await _collect_links(page, final)
    return {
        'url': url,
        'final_url': final,
        'title': title,
        'status': status,
        'headers': headers,
        'text': text or '',
        'links': links,
        'link_labels': link_labels,
        'html': html,
    }


def _filter_units_for_budget(units, specials, criteria):
    if not criteria or hard_ceiling(criteria) is None:
        return units or []
    from .budget_gate import unit_over_hard_max
    kept = []
    for u in units or []:
        if unit_over_hard_max(u, criteria, specials):
            continue
        kept.append(u)
    return kept


def _stamp_prop(u: dict, prop: dict):
    u['property_id'] = prop['id']
    u['property_name'] = prop.get('name')
    u['location_label'] = prop.get('location_label')
    u['address'] = prop.get('address') or u.get('address')
    u['website_url'] = prop.get('website_url')
    u['maps_url'] = prop.get('maps_url')
    u['city_from_address'] = prop.get('city_from_address')
    u['state_from_address'] = prop.get('state_from_address')
    if prop.get('lat') is not None:
        u['lat'] = prop.get('lat')
        u['lng'] = prop.get('lng')
    if prop.get('broker_status'):
        u['broker_status'] = prop.get('broker_status')
        u['broker_folder'] = prop.get('broker_folder')


async def scrape_property(prop: dict, *, criteria=None, on_event: Callable | None = None, http_client=None) -> dict:
    """Read one property and record a snapshot only when completeness is verified."""
    property_id = prop['id']
    home = prop['website_url']
    result = {
        'property_id': property_id,
        'property': prop,
        'units': [],
        'specials': [],
        'pages_attempted': 0,
        'pages_readable': 0,
        'pages': [],
        'observed_units': [],
        'fetch_errors': [],
        'extract_source': None,
        'watch': False,
        'watch_reason': None,
        'timed_out': False,
        'from_cache': False,
        'skipped_over_budget': False,
        'current_url': None,
        'inventory_state': 'unverified',
        'snapshot_complete': False,
        'retry_at': None,
    }

    def _done_event():
        if on_event:
            on_event({
                'type': 'property_done',
                'property_id': property_id,
                'name': prop.get('name'),
                'units': len(result['units']),
                'watch': result['watch'],
                'timed_out': result['timed_out'],
                'from_cache': result['from_cache'],
                'skipped_over_budget': result['skipped_over_budget'],
                'current_url': result.get('current_url'),
                'inventory_state': result['inventory_state'],
                'retry_at': result['retry_at'],
                'verified_empty': result.get('verified_empty', False),
            })

    def _progress(url: str):
        result['current_url'] = url
        if on_event:
            on_event({
                'type': 'property_progress',
                'property_id': property_id,
                'name': prop.get('name'),
                'url': url,
            })

    async def _browser_read(page, url):
        locks = _browser_state().setdefault('host_locks', {})
        async with locks.setdefault(host_key(url), asyncio.Lock()):
            cooldown = cooldown_for(url)
            if cooldown:
                return cooldown
            reading = await _read_page(page, url)
            remember_cooldown(url, reading)
            return reading

    def _required_error(url, page_result):
        result['inventory_state'] = page_result.get('state') or 'failed'
        result['retry_at'] = page_result.get('retry_at')
        result['fetch_errors'].append({
            'url': url, 'error': page_result['error'],
            'state': result['inventory_state'], 'retry_at': result['retry_at'],
            'status': page_result.get('status'),
            'deferred': bool(page_result.get('deferred')),
            'origin_url': page_result.get('origin_url') or page_result.get('final_url') or url,
        })

    def _use_snapshot(units, specials, *, complete, source, observed_at=None):
        result['specials'] = specials
        result['snapshot_complete'] = complete
        result['inventory_state'] = 'verified' if complete else 'unverified'
        result['verified_empty'] = complete and not units
        result['observed_at'] = observed_at
        result['extract_source'] = source
        result['skipped_over_budget'] = priced_units_all_over_max(units, criteria, specials)
        result['observed_units'] = [
            dict(unit, observed_at=observed_at, snapshot_complete=complete) for unit in units
        ]
        result['units'] = _filter_units_for_budget(result['observed_units'], specials, criteria)

    try:
        urls = configured_urls(property_id)
        required_responses = [] if urls else configured_urls(property_id, 'REXS_BROWSER_INVENTORY_RESPONSES')
    except (TypeError, ValueError, AttributeError):
        _required_error(home, {'error': 'Invalid inventory source configuration'})
        _done_event()
        return result

    if urls:
        deadline = time.monotonic() + PROPERTY_BUDGET_S
        _progress(urls[0])

        def record_feed(fetch):
            result['pages_attempted'] += fetch.attempts
            result['pages_readable'] += int(fetch.state == 'ok')
            result['pages'].append({
                'url': fetch.url, 'final_url': fetch.url, 'stage': 'feed',
                'status': fetch.status_code, 'observed_at': time.time(),
                'deferred': fetch.attempts == 0 and bool(fetch.retry_at),
            })

        try:
            if http_client is None:
                async with PropertyHTTPClient() as client:
                    units, state, error, retry_at = await read_source(
                        client, property_id, urls, lambda: deadline - time.monotonic(), on_fetch=record_feed)
            else:
                units, state, error, retry_at = await read_source(
                    http_client, property_id, urls, lambda: deadline - time.monotonic(), on_fetch=record_feed)
            if units is None:
                last = result['pages'][-1] if result['pages'] else {}
                _required_error(last.get('url', urls[0]), {
                    'error': error, 'state': state, 'retry_at': retry_at,
                    'status': last.get('status'), 'deferred': last.get('deferred'),
                })
            else:
                for unit in units:
                    _stamp_prop(unit, prop)
                _use_snapshot(units, [], complete=True, source='network',
                              observed_at=result['pages'][-1]['observed_at'])
        except (ValueError, OSError):
            _required_error(home, {'error': 'Inventory source request or configuration error'})
        _done_event()
        return result

    if not configured():
        result['inventory_state'] = 'failed'
        result['fetch_errors'].append({'url': home, 'error': 'Playwright not installed'})
        _done_event()
        return result

    def _dedupe(lines):
        seen, out = set(), []
        for s in lines or []:
            k = s.casefold()
            if k in seen:
                continue
            seen.add(k)
            out.append(s)
        return out[:8]

    async def _read_inventory_responses(responses, received, source_url):
        units, offers = [], []
        for url in required_responses:
            if url not in responses:
                try:
                    async with asyncio.timeout(2):
                        while url not in responses:
                            received.clear()
                            await received.wait()
                except TimeoutError:
                    _required_error(url, {'error': 'Required inventory response was not observed'})
                    return None
            response = responses[url]
            headers = dict(response.headers)
            body = ''
            if response.status == 200:
                try:
                    body = await asyncio.wait_for(response.text(), timeout=2)
                except Exception:
                    pass
            failure = response_error(response.status, headers, body)
            if failure:
                remember_cooldown(url, failure)
                _required_error(url, failure)
                return None
            checked_at = time.time()
            try:
                payload = json.loads(body)
            except (ValueError, RecursionError):
                continue  # A valid HTML inventory response can still back the rendered page.
            rows, specials = extract_inventory_payloads(
                [payload], property_meta=prop, source_url=source_url,
            )
            units.extend(dict(unit, observed_at=checked_at, price_url=url) for unit in rows)
            offers.extend(specials)
        return units, offers

    async def _read_property(deadline):
        from .inventory import (
            extract_specials,
            harvest_availability_regions_from_html,
            is_confirmed_unit,
            parse_units_from_markdown,
        )

        context, page = await _open_property_page()
        try:
            page.set_default_timeout(PAGE_TIMEOUT_MS)
            await page.route('**/*.{png,jpg,jpeg,svg,gif,webp,woff,woff2,ttf,mp4,webm}', lambda route: route.abort())
            responses = {}
            received = asyncio.Event()
            if required_responses:
                def track_response(response):
                    if response.url in required_responses and response.request.resource_type in ('xhr', 'fetch'):
                        responses[response.url] = response
                        received.set()

                page.on('response', track_response)
            async def read_live(url, stage):
                _progress(url)
                record = {'url': url, 'stage': stage, 'started_at': time.time()}
                result['pages'].append(record)
                result['pages_attempted'] += 1
                reading = await _browser_read(page, url)
                if reading.get('deferred'):
                    result['pages_attempted'] -= 1
                reading['observed_at'] = time.time()
                record.update(final_url=reading.get('final_url'), status=reading.get('status'),
                              observed_at=reading['observed_at'], deferred=bool(reading.get('deferred')))
                return reading

            home_page = await read_live(home, 'homepage')
            if home_page.get('error'):
                _required_error(home, home_page)
                return
            else:
                result['pages_readable'] += 1

            base = home_page.get('final_url') or home
            if not _redirect_matches(home, base):
                _required_error(home, {'error': 'Homepage redirect requires property verification'})
                return
            links = home_page.get('links') or []
            home_text = home_page.get('text') or ''
            specials = extract_specials(home_text)
            inv_urls = discover_inventory_urls(base, links, max_urls=2)
            specials_urls = discover_specials_urls(base, links, max_urls=2)

            def parse_page(reading, url, *, floorplan_detail=False):
                html = reading.get('html') or ''
                avail = harvest_availability_regions_from_html(html)
                text = reading.get('text') or ''
                specials.extend(extract_specials(text))
                source = reading.get('final_url') or url
                embedded, offers = extract_embedded_inventory(html, property_meta=prop, source_url=source)
                specials.extend(extract_specials('\n'.join(offers)))
                candidates = (text, avail) if floorplan_detail else (avail, text)
                parsed = []
                for parse_text in dict.fromkeys(filter(None, candidates)):
                    parsed = parse_units_from_markdown(
                        parse_text, source_url=source, property_meta=prop,
                        floorplan_detail=floorplan_detail,
                    )
                    for unit in parsed:
                        unit['extract_source'] = 'html_availability' if parse_text == avail else 'html'
                    if any(is_confirmed_unit(unit) and unit.get('unit_number') and unit.get('availability')
                           for unit in parsed):
                        break
                return [
                    dict(unit, observed_at=reading.get('observed_at')) for unit in parsed + embedded
                ]

            async def inventory_read(url, stage):
                reading = await read_live(url, stage)
                if reading.get('error'):
                    _required_error(url, reading)
                    return None
                if not _redirect_matches(url, reading.get('final_url') or url):
                    _required_error(url, {'error': 'Inventory redirect requires property verification'})
                    return None
                result['pages_readable'] += 1
                return reading

            embedded_home, home_offers = extract_embedded_inventory(
                home_page.get('html') or '', property_meta=prop, source_url=base,
            )
            specials.extend(extract_specials('\n'.join(home_offers)))
            raw_units = [dict(unit, observed_at=home_page['observed_at']) for unit in embedded_home]
            pending = [(url, False) for url in inv_urls]
            seen = {base.rstrip('/')}
            detail_reads = 0
            responses_verified = not required_responses
            while pending and len(result['pages']) <= MAX_INVENTORY_READS:
                url, is_detail = pending.pop(0)
                key = url.rstrip('/')
                if key in seen or (is_detail and detail_reads >= MAX_FLOORPLAN_DETAILS):
                    continue
                remaining = deadline - asyncio.get_running_loop().time() - 1
                if remaining <= 0:
                    break
                seen.add(key)
                detail_reads += int(is_detail)
                try:
                    async with asyncio.timeout(min(remaining, FLOORPLAN_DETAIL_TIMEOUT_S if is_detail else 8)):
                        reading = await inventory_read(url, 'floorplan_detail' if is_detail else 'listing')
                except TimeoutError:
                    _required_error(url, {'error': 'inventory_page_timeout'})
                    continue
                if not reading:
                    if result['inventory_state'] in ('blocked', 'rate_limited'):
                        break
                    continue
                if not responses_verified:
                    evidence = await _read_inventory_responses(
                        responses, received, reading.get('final_url') or url,
                    )
                    if evidence is None:
                        raw_units.clear()
                        break
                    responses_verified = True
                    network_units, offers = evidence
                    raw_units.extend(network_units)
                    specials.extend(extract_specials('\n'.join(offers)))
                parsed = parse_page(reading, url, floorplan_detail=is_detail)
                if is_detail:
                    raw_units.extend(unit for unit in parsed if unit.get('unit_number') and unit.get('availability'))
                    continue
                raw_units.extend(parsed)
                listing = reading.get('final_url') or url
                related = reading.get('links') or []
                pages = [(item, False) for item in _pagination_links(listing, related)]
                details = [(item, True) for item in discover_floorplan_details(
                    listing, related, reading.get('link_labels') or {}, criteria,
                )]
                # Try the strongest detail and the next listing before spending the budget on either group.
                pending = details[:1] + pages + pending + details[1:]
                specials_urls.extend(discover_specials_urls(listing, related, max_urls=2))

            if not responses_verified:
                raw_units.clear()
            for sp_url in list(dict.fromkeys(specials_urls))[:2]:
                if result['inventory_state'] in ('blocked', 'rate_limited'):
                    break
                remaining = deadline - asyncio.get_running_loop().time() - 1
                if remaining <= 0 or sp_url.rstrip('/') in seen:
                    continue
                try:
                    async with asyncio.timeout(min(remaining, 4)):
                        sp_page = await inventory_read(sp_url, 'specials')
                except TimeoutError:
                    result['fetch_errors'].append({'url': sp_url, 'error': 'specials_timeout'})
                    continue
                if sp_page:
                    _, offers = extract_embedded_inventory(
                        sp_page.get('html') or '', property_meta=prop,
                        source_url=sp_page.get('final_url') or sp_url,
                    )
                    specials.extend(extract_specials(sp_page.get('text') or ''))
                    specials.extend(extract_specials('\n'.join(offers)))
            specials = _dedupe(specials)

            confirmed = []
            unit_keys = set()
            for u in sorted(raw_units, key=lambda unit: (
                not bool(unit.get('unit_number')), unit.get('extract_source') == 'network'
            )):
                _stamp_prop(u, prop)
                merged = list(u.get('specials') or [])
                have = {s.casefold() for s in merged}
                for s in specials:
                    if s.casefold() in have:
                        continue
                    have.add(s.casefold())
                    merged.append(s)
                u['specials'] = merged[:8]
                u.pop('effective_rent', None)
                u.pop('concession_monthly', None)
                if u.get('unit_number') and u.get('availability') and is_confirmed_unit(u):
                    number = u['unit_number']
                    key = (number.casefold(), u['bedrooms'])
                    if key in unit_keys:
                        continue
                    unit_keys.add(key)
                    u['confirmed'] = True
                    u['snapshot_complete'] = False
                    confirmed.append(u)

            result['specials'] = specials
            result['observed_units'] = confirmed
            if confirmed and priced_units_all_over_max(confirmed, criteria, specials):
                result['skipped_over_budget'] = True
                result['units'] = []
            else:
                result['units'] = _filter_units_for_budget(confirmed, specials, criteria)
            result['extract_source'] = 'html' if confirmed else None

        finally:
            await _bounded_cleanup(context.close)

    async def _run():
        sem = _sem if _sem is not None else _loop_slots()
        await sem.acquire()
        try:
            deadline = asyncio.get_running_loop().time() + PROPERTY_BUDGET_S
            async with asyncio.timeout_at(deadline):
                await _read_property(deadline)
        finally:
            sem.release()

    try:
        await _run()
    except asyncio.TimeoutError:
        result['timed_out'] = True
        result['inventory_state'] = 'failed'
        result['fetch_errors'].append({
            'url': result.get('current_url') or home,
            'error': 'property_timeout' if result['pages_attempted'] else 'browser_start_timeout',
        })
    except Exception as e:
        result['inventory_state'] = 'failed'
        result['fetch_errors'].append({'url': home, 'error': f'{type(e).__name__}: {e}'[:240]})

    _done_event()
    return result


async def scrape_properties(props: list[dict], *, criteria=None, on_event: Callable | None = None) -> list[dict]:
    if not props:
        return []
    async with PropertyHTTPClient() as client:
        return await _scrape_properties_with_client(props, criteria, on_event, client)


async def _scrape_properties_with_client(props, criteria, on_event, client):
    tasks = [
        asyncio.create_task(scrape_property(p, criteria=criteria, on_event=on_event, http_client=client))
        for p in props
    ]
    out = []
    for fut in asyncio.as_completed(tasks):
        try:
            out.append(await fut)
        except Exception as e:
            out.append({
                'property_id': None,
                'property': {},
                'units': [],
                'specials': [],
                'pages_attempted': 0,
                'pages_readable': 0,
                'fetch_errors': [{'url': '', 'error': f'{type(e).__name__}: {e}'[:240]}],
                'extract_source': None,
                'watch': False,
                'watch_reason': None,
                'timed_out': False,
                'from_cache': False,
                'skipped_over_budget': False,
            })
    return out
