"""Shared access-denial and cooldown policy for Playwright source reads."""
from threading import Lock
import time
from urllib.parse import urlsplit

from .property_http import challenge_reason, retry_after_seconds

_cooldowns = {}
_lock = Lock()


def host_key(url):
    return (urlsplit(url).hostname or '').removeprefix('www.')


def cooldown_for(url):
    host = host_key(url)
    with _lock:
        now = time.time()
        for key in [key for key, value in _cooldowns.items() if value['retry_at'] <= now]:
            del _cooldowns[key]
        failure = _cooldowns.get(host)
        return dict(failure, deferred=True) if failure else None


def remember_cooldown(url, failure):
    retry_at = failure.get('retry_at')
    if retry_at is None or failure.get('state') not in ('blocked', 'rate_limited'):
        return
    status = {key: failure.get(key) for key in ('state', 'error', 'retry_at', 'status')}
    status['origin_url'] = failure.get('final_url') or url
    with _lock:
        for host in {host_key(url), host_key(status['origin_url'])}:
            existing = _cooldowns.get(host)
            if host and (not existing or existing['retry_at'] <= retry_at):
                _cooldowns[host] = status


def response_error(status, headers, html):
    challenge = challenge_reason(headers, html)
    if not challenge and status == 200 and html:
        return None
    state = ('blocked' if challenge or status in (401, 403)
             else 'rate_limited' if status == 429 else 'failed')
    delay = retry_after_seconds(headers.get('retry-after'))
    if state == 'blocked':
        delay = max(delay or 0, 300.0)
    elif state == 'rate_limited' and delay is None:
        delay = 2.0
    return {
        'status': status, 'headers': headers,
        'error': challenge or (f'HTTP {status}' if status != 200 else 'Empty page content'),
        'state': state, 'retry_at': time.time() + delay if delay is not None else None,
    }


