"""Run the production scraper against named registry properties without modifying saved inventory."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rexs import property_memory, scrape_cache, scrape_engine
from rexs.registry import load_registry
from scripts.run_local import load_dotenv


async def sample(properties, workdir):
    original_memory = property_memory.MEMORY_DIR
    property_memory.MEMORY_DIR = workdir / 'memory'
    scrape_cache.CACHE_DIR = workdir / 'cache'

    def checksum(path):
        return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None

    try:
        for prop in properties:
            snapshot = property_memory._path(prop['id'])
            saved = original_memory / snapshot.name
            if saved.is_file():
                shutil.copyfile(saved, snapshot)
            before = checksum(snapshot)
            started = time.monotonic()
            result = await scrape_engine.scrape_property(prop)
            print(json.dumps({
                'property': prop['name'],
                'website': prop['website_url'],
                'elapsed_seconds': round(time.monotonic() - started, 3),
                'current_url': result['current_url'],
                'pages_attempted': result['pages_attempted'],
                'pages_readable': result['pages_readable'],
                'pages': result['pages'],
                'inventory_state': result['inventory_state'],
                'snapshot_complete': result['snapshot_complete'],
                'verified_empty': result.get('verified_empty', False),
                'prior_snapshot_preserved': checksum(snapshot) == before if before is not None else None,
                'unit_count': len(result['units']),
                'specials': result['specials'],
                'units': [
                    {key: unit.get(key) for key in ('unit_number', 'rent_min', 'availability', 'source_url', 'observed_at')}
                    for unit in result['units']
                ],
                'fetch_errors': result['fetch_errors'],
            }, ensure_ascii=False), flush=True)
    finally:
        await scrape_engine.shutdown_browser()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('properties', nargs='+', help='Exact property names from the registry')
    args = parser.parse_args()
    load_dotenv()
    registry = {prop['name'].casefold(): prop for prop in load_registry()['properties'] if prop['website_url']}
    missing = [name for name in args.properties if name.casefold() not in registry]
    if missing:
        parser.error('Unknown property or missing website: ' + ', '.join(missing))
    with TemporaryDirectory(prefix='rexs-inventory-sample-') as tmp:
        asyncio.run(sample([registry[name.casefold()] for name in args.properties], Path(tmp)))
