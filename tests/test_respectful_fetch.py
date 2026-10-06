from urllib.error import HTTPError

import pytest

from rexs.search import (
    RespectfulFetcher, RobotsDenied, RobotsUnavailable, _allowed_crawl_url,
)


class Headers(dict):
    def get_content_type(self):
        return self.get('Content-Type', 'text/html').split(';')[0]


class Response:
    def __init__(self, url, body, status=200, headers=None):
        self.url = url
        self.body = body.encode() if isinstance(body, str) else body
        self.status = status
        self.headers = Headers({'Content-Type': 'text/html', **(headers or {})})

    def read(self, limit=-1):
        return self.body if limit < 0 else self.body[:limit]

    def geturl(self):
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class Opener:
    def __init__(self, responses):
        self.responses = {url: list(items) for url, items in responses.items()}
        self.calls = []

    def __call__(self, request, **_kwargs):
        url = request.full_url
        self.calls.append((url, dict(request.header_items())))
        item = self.responses[url].pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def fetcher(opener, sleeper=lambda _seconds: None):
    return RespectfulFetcher(
        opener=opener, sleeper=sleeper, clock=lambda: 100,
        min_interval=0, cache_ttl=300, max_retries=1,
    )


def test_robots_denial_stops_before_the_property_request():
    opener = Opener({
        'https://example.test/robots.txt': [
            Response('https://example.test/robots.txt', 'User-agent: *\nDisallow: /private')
        ],
    })
    with pytest.raises(RobotsDenied):
        fetcher(opener)('https://example.test/private/inventory')
    assert [call[0] for call in opener.calls] == ['https://example.test/robots.txt']


@pytest.mark.parametrize('status', [404, 410])
def test_missing_robots_file_allows_the_property_request(status):
    robots_url = 'https://example.test/robots.txt'
    opener = Opener({
        robots_url: [
            HTTPError(robots_url, status, 'Not Found', {}, None),
        ],
        'https://example.test/floorplans': [
            Response('https://example.test/floorplans', '<html>Units</html>'),
        ],
    })
    result = fetcher(opener)('https://example.test/floorplans')
    assert result['http_status'] == 200
    assert [call[0] for call in opener.calls] == [
        robots_url,
        'https://example.test/floorplans',
    ]


def test_empty_robots_file_allows_the_property_request():
    opener = Opener({
        'https://example.test/robots.txt': [
            Response('https://example.test/robots.txt', ''),
        ],
        'https://example.test/floorplans': [
            Response('https://example.test/floorplans', '<html>Units</html>'),
        ],
    })
    result = fetcher(opener)('https://example.test/floorplans')
    assert result['http_status'] == 200


def test_unavailable_robots_file_is_not_reported_as_an_explicit_denial():
    robots_url = 'https://example.test/robots.txt'
    opener = Opener({
        robots_url: [
            HTTPError(robots_url, 503, 'Service Unavailable', {}, None),
        ],
    })
    with pytest.raises(RobotsUnavailable, match='http_503'):
        fetcher(opener)('https://example.test/floorplans')


def test_successful_response_is_cached_without_recontacting_the_site():
    opener = Opener({
        'https://example.test/robots.txt': [
            Response('https://example.test/robots.txt', 'User-agent: *\nAllow: /')
        ],
        'https://example.test/floorplans': [
            Response('https://example.test/floorplans', '<html>Units</html>', headers={'ETag': '"one"'})
        ],
    })
    respectful = fetcher(opener)
    first = respectful('https://example.test/floorplans')
    second = respectful('https://example.test/floorplans')
    assert first['cache_origin'] == 'live_http'
    assert second['cache_origin'] == 'memory_cache'
    assert [call[0] for call in opener.calls] == [
        'https://example.test/robots.txt',
        'https://example.test/floorplans',
    ]
    assert opener.calls[0][1]['User-agent'].startswith('REXSResearchBot/')


def test_retry_after_is_honored_once_then_request_succeeds():
    waits = []
    retry = HTTPError(
        'https://example.test/floorplans', 429, 'Too Many Requests',
        {'Retry-After': '2'}, None,
    )
    opener = Opener({
        'https://example.test/robots.txt': [
            Response('https://example.test/robots.txt', 'User-agent: *\nAllow: /')
        ],
        'https://example.test/floorplans': [
            retry,
            Response('https://example.test/floorplans', '<html>Units</html>'),
        ],
    })
    result = fetcher(opener, waits.append)('https://example.test/floorplans')
    assert result['http_status'] == 200
    assert waits == [2.0]


def test_external_crawl_is_limited_to_property_and_known_leasing_hosts():
    seed = 'https://www.example.test/'
    assert _allowed_crawl_url('https://example.test/floorplans', seed)
    assert _allowed_crawl_url('https://example.securecafe.com/onlineleasing', seed)
    assert not _allowed_crawl_url('https://analytics.example.net/features', seed)
