"""TinyFish Fetch client for live property-page reads."""
import os

from tinyfish import TinyFish


class TinyFishError(Exception):
    def __init__(self, message, status=502):
        self.message, self.status = message, status
        super().__init__(message)


def configured():
    return bool(os.environ.get('TINYFISH_API_KEY', '').strip())


def fetch_pages(urls, *, purpose=None, ttl=0):
    """Fetch up to 10 URLs via TinyFish Fetch (JS-capable). Returns (results, errors)."""
    if not configured():
        raise TinyFishError('TinyFish is not connected yet. Add TINYFISH_API_KEY in environment settings.', 503)
    clean = []
    seen = set()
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
    client = TinyFish(api_key=os.environ['TINYFISH_API_KEY'].strip())
    try:
        response = client.fetch.get_contents(
            clean,
            format='markdown',
            links=True,
            image_links=False,
            ttl=ttl,
            purpose=purpose or 'Extract apartment availability, pricing, and unit or floorplan links for REXS matching.',
            per_url_timeout_ms=20_000,
        )
    except Exception as e:
        raise TinyFishError(f'TinyFish fetch failed: {type(e).__name__}. Check the key, network, and TinyFish status.', 502) from e
    results = []
    for page in response.results or []:
        results.append({
            'url': getattr(page, 'url', None),
            'final_url': getattr(page, 'final_url', None) or getattr(page, 'url', None),
            'title': getattr(page, 'title', None),
            'text': getattr(page, 'text', None) or '',
            'links': list(getattr(page, 'links', None) or []),
        })
    errors = []
    for err in response.errors or []:
        errors.append({
            'url': getattr(err, 'url', None),
            'error': str(getattr(err, 'error', None) or getattr(err, 'message', None) or err),
        })
    return results, errors
