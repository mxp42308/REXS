"""Inventory page fetch dispatcher: local Playwright by default, TinyFish optional."""
import os

from . import local_fetch, tinyfish_client
from .tinyfish_client import TinyFishError

DEFAULT_BACKEND = 'local'


def backend_name():
    raw = (os.environ.get('INVENTORY_BACKEND') or DEFAULT_BACKEND).strip().casefold()
    if raw in {'tinyfish', 'tf', 'api'}:
        return 'tinyfish'
    return 'local'


def configured():
    if backend_name() == 'tinyfish':
        return tinyfish_client.configured()
    return local_fetch.configured()


def fetch_pages(urls, *, purpose=None, ttl=0):
    if backend_name() == 'tinyfish':
        if not tinyfish_client.configured():
            raise TinyFishError('TinyFish is not connected yet. Add TINYFISH_API_KEY or set INVENTORY_BACKEND=local.', 503)
        return tinyfish_client.fetch_pages(urls, purpose=purpose, ttl=ttl)
    return local_fetch.fetch_pages(urls, purpose=purpose, ttl=ttl)


def status():
    name = backend_name()
    return {
        'backend': name,
        'ready': configured(),
        'local_ready': local_fetch.configured(),
        'tinyfish_ready': tinyfish_client.configured(),
    }
