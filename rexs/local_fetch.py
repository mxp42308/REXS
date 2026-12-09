"""Local Playwright page reads (no TinyFish). Pattern adapted from scrapoxy/scraping-workshop."""
import os
import re
from urllib.parse import urljoin

from .browser_access import cooldown_for, remember_cooldown, response_error
from .tinyfish_client import TinyFishError


def configured():
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except ImportError:
        return False
    return True


def _proxy_settings():
    raw = (os.environ.get('PLAYWRIGHT_PROXY') or os.environ.get('SCRAPOXY_MASTER') or '').strip()
    if not raw:
        return None
    return {'server': raw}


def _html_to_text(html: str) -> str:
    """Lightweight HTML → readable text so inventory heuristics still work."""
    if not html:
        return ''
    text = re.sub(r'(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>', ' ', html)
    text = re.sub(r'(?i)<br\s*/?>', '\n', text)
    text = re.sub(r'(?i)</(p|div|li|h[1-6]|tr|section|article)>', '\n', text)
    text = re.sub(r'(?s)<[^>]+>', ' ', text)
    text = re.sub(r'&nbsp;', ' ', text)
    text = re.sub(r'&amp;', '&', text)
    text = re.sub(r'&lt;', '<', text)
    text = re.sub(r'&gt;', '>', text)
    text = re.sub(r'[ \t]+\n', '\n', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    text = re.sub(r'[ \t]{2,}', ' ', text)
    return text.strip()


def _collect_links(page, base_url):
    hrefs = page.eval_on_selector_all('a[href]', 'els => els.map(e => e.getAttribute("href"))')
    out, seen = [], set()
    for href in hrefs or []:
        if not href or href.startswith(('#', 'javascript:', 'mailto:', 'tel:')):
            continue
        abs_url = urljoin(base_url, href)
        key = abs_url.rstrip('/').casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(abs_url)
    return out


def fetch_pages(urls, *, purpose=None, ttl=0):
    """Fetch up to 10 URLs with one Chromium session. Same return shape as TinyFish client."""
    del purpose, ttl  # API parity with tinyfish_client.fetch_pages
    if not configured():
        raise TinyFishError('Local Playwright scraper is not installed. Run: uv sync && uv run playwright install chromium', 503)

    clean, seen = [], set()
    for url in urls:
        if not isinstance(url, str):
            continue
        u = url.strip()
        if not u or u in seen:
            continue
        seen.add(u)
        clean.append(u)
        if len(clean) >= 10:
            break
    if not clean:
        return [], []

    from playwright.sync_api import sync_playwright

    results, errors = [], []
    proxy = _proxy_settings()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                locale='en-US',
                timezone_id='America/Chicago',
                proxy=proxy,
            )
            page = context.new_page()
            page.route('**/*.{png,jpg,jpeg,svg,gif,webp,woff,woff2,ttf}', lambda route: route.abort())
            for i, url in enumerate(clean):
                cooldown = cooldown_for(url)
                if cooldown:
                    errors.append({'url': url, **cooldown})
                    continue
                try:
                    wait = 'networkidle' if i == 0 else 'domcontentloaded'
                    response = page.goto(url, wait_until=wait, timeout=25_000)
                    page.wait_for_timeout(400)
                    final = page.url or url
                    status = response.status if response else None
                    headers = dict(response.headers) if response else {}
                    html = page.content() if status == 200 else ''
                    failure = response_error(status, headers, html)
                    if failure:
                        remember_cooldown(url, {'final_url': final, **failure})
                        errors.append({'url': url, **{
                            key: failure[key] for key in ('error', 'state', 'retry_at')
                        }})
                        continue
                    title = page.title()
                    text = page.inner_text('body') if page.query_selector('body') else _html_to_text(html)
                    if len(text) < 80:
                        text = _html_to_text(html) or text
                    links = _collect_links(page, final)
                    results.append({
                        'url': url,
                        'final_url': final,
                        'title': title,
                        'text': text,
                        'links': links,
                    })
                except Exception as e:
                    errors.append({'url': url, 'error': f'{type(e).__name__}: {e}'[:240]})
                    # Recover a stuck page navigation for the next URL.
                    try:
                        page.close()
                    except Exception:
                        pass
                    page = context.new_page()
                    page.route('**/*.{png,jpg,jpeg,svg,gif,webp,woff,woff2,ttf}', lambda route: route.abort())
            context.close()
            browser.close()
    except Exception as e:
        raise TinyFishError(
            f'Local scrape failed: {type(e).__name__}. Install Chromium with `uv run playwright install chromium`.',
            502,
        ) from e
    return results, errors
