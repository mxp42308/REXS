"""Background inventory scan jobs with SSE event fan-out."""
from __future__ import annotations

import asyncio
import threading
import time
import uuid
from typing import Any

from .inventory import inventory_ready, rank_units, shortlist_properties
from .page_fetch import backend_name
from .property_http import PropertyHTTPClient
from .scan_report import property_outcome
from .tinyfish_client import TinyFishError

# Keep sync TinyFish path available as fallback via inventory.scan_inventory_batch
from . import inventory as inventory_mod

_jobs: dict[str, dict] = {}
_lock = threading.Lock()
JOB_TTL_S = 3600
_worker_loop = None
_worker_client = None


def _local_worker_loop():
    global _worker_loop
    with _lock:
        if _worker_loop is None:
            _worker_loop = asyncio.new_event_loop()
            threading.Thread(target=_worker_loop.run_forever, name='rexs-inventory', daemon=True).start()
        return _worker_loop


def _prune():
    now = time.time()
    dead = [jid for jid, j in _jobs.items() if now - j.get('created_at', now) > JOB_TTL_S]
    for jid in dead:
        _jobs.pop(jid, None)


def get_job(job_id: str) -> dict | None:
    with _lock:
        return _jobs.get(job_id)


def create_job(criteria, *, property_limit: int | None = None) -> dict:
    if not inventory_ready():
        raise TinyFishError(
            'No inventory scraper is ready. Install Playwright Chromium (`uv run playwright install chromium`) '
            'or set INVENTORY_BACKEND=tinyfish with TINYFISH_API_KEY.',
            503,
        )
    all_props, focus, unmatched = shortlist_properties(criteria)
    # Belt-and-suspenders: never enqueue a site outside the enabled neighborhood set.
    from .registry import normalized
    focus_keys = {normalized(x) for x in focus}
    all_props = [p for p in all_props if normalized(p.get('location_label') or '') in focus_keys]
    limit = len(all_props) if property_limit is None else max(1, min(int(property_limit), len(all_props) or 1))
    props = all_props[:limit]
    job_id = uuid.uuid4().hex[:16]
    job = {
        'id': job_id,
        'created_at': time.time(),
        'status': 'queued',
        'cancel': False,
        'criteria': criteria,
        'props': props,
        'focus': focus,
        'unmatched': unmatched,
        'looked': 0,
        'total': len(props),
        'matches': [],
        'watch_count': 0,
        'events': [],  # list of dicts for SSE replay/tail
        'event_seq': 0,
        'coverage': {
            'focus_labels': focus,
            'unmatched_focus_labels': unmatched,
            'properties_shortlisted_total': len(all_props),
            'properties_selected': len(props),
            'pages_attempted': 0,
            'pages_readable': 0,
            'units_extracted': 0,
            'hard_hits': 0,
            'fetch_errors': [],
            'inventory_outcomes': [],
            'properties_with_specials': 0,
            'watch_emitted': 0,
            'backend': backend_name(),
            'limitations': [
                'Configured JSON feeds can verify complete inventory.',
                'Per-property timeout isolates hung sites from the rest of the scan.',
                'Browser scans read an availability listing and follow relevant floor-plan links when needed. Results can be partial.',
                'Yellow/watch markers are sparse — timeout/partial only, not empty guesses.',
                'Only inventory observed in the live scan is used for matches.',
            ],
        },
        'error': None,
        'subscribers': [],  # asyncio.Queue list — set from async side
    }
    with _lock:
        _prune()
        _jobs[job_id] = job
    return job


def cancel_job(job_id: str) -> bool:
    with _lock:
        job = _jobs.get(job_id)
        if not job:
            return False
        job['cancel'] = True
        return True


def _push(job: dict, event: dict):
    job['event_seq'] += 1
    event = {**event, 'seq': job['event_seq'], 'ts': time.time()}
    job['events'].append(event)
    # Cap event log
    if len(job['events']) > 2000:
        job['events'] = job['events'][-1000:]
    for q in list(job.get('subscribers') or []):
        try:
            q.put_nowait(event)
        except Exception:
            pass


def _merge_ranked(job: dict, ranked: list[dict], property_id: str | None = None, complete: bool = False):
    """Replace a unit in place. A finished empty snapshot drops that building; a timeout does not."""
    def key_of(m):
        return (m.get('property_id'), m.get('unit_number'), m.get('bedrooms'))

    existing = {key_of(m): m for m in job['matches']}
    if complete and property_id:
        incoming = {key_of(m) for m in ranked}
        existing = {k: v for k, v in existing.items() if k[0] != property_id or k in incoming}
    for m in ranked:
        existing[key_of(m)] = m
    job['matches'] = sorted(
        existing.values(),
        key=lambda x: (-(x.get('score') or 0), x.get('effective_rent') or x.get('rent_min') or 10**9),
    )
    job['coverage']['units_extracted'] = len(job['matches'])
    job['coverage']['hard_hits'] = sum(1 for m in job['matches'] if m.get('is_hard_hit'))


def _ingest_property_result(job: dict, res: dict, *, watch_budget: int):
    """Apply one scrape result to the job and push SSE progress immediately."""
    job['looked'] += 1
    cov = job['coverage']
    cov['pages_attempted'] += res.get('pages_attempted') or 0
    cov['pages_readable'] += res.get('pages_readable') or 0
    cov['fetch_errors'].extend(res.get('fetch_errors') or [])
    if res.get('skipped_over_budget'):
        cov['inventory_outcomes'].append(property_outcome(res, []))
        if res.get('snapshot_complete'):
            _merge_ranked(job, [], property_id=res.get('property_id'), complete=True)
        cov['skipped_over_budget'] = cov.get('skipped_over_budget', 0) + 1
        _push(job, {
            'type': 'progress',
            'looked': job['looked'],
            'total': job['total'],
            'skipped_over_budget': True,
            'timed_out': bool(res.get('timed_out')),
        })
        return

    if res.get('specials'):
        cov['properties_with_specials'] += 1

    units = res.get('units') or []
    specials = res.get('specials') or []
    for u in units:
        merged = list(u.get('specials') or [])
        seen = {s.casefold() for s in merged}
        for s in specials:
            if s.casefold() in seen:
                continue
            seen.add(s.casefold())
            merged.append(s)
        u['specials'] = merged[:8]
        if res.get('property', {}).get('lat') is not None:
            u['lat'] = res['property'].get('lat')
            u['lng'] = res['property'].get('lng')

    # Sparse watch card when hung/partial with no units
    if res.get('watch') and not units and job['watch_count'] < watch_budget:
        job['watch_count'] += 1
        cov['watch_emitted'] += 1
        units = [{
            'property_id': res['property_id'],
            'property_name': (res.get('property') or {}).get('name'),
            'location_label': (res.get('property') or {}).get('location_label'),
            'address': (res.get('property') or {}).get('address'),
            'city_from_address': (res.get('property') or {}).get('city_from_address'),
            'state_from_address': (res.get('property') or {}).get('state_from_address'),
            'floorplan': None,
            'unit_number': None,
            'bedrooms': None,
            'bathrooms': None,
            'sqft': None,
            'rent_min': None,
            'rent_max': None,
            'rent_confidence': 0.0,
            'availability': None,
            'specials': specials,
            'unit_url': (res.get('property') or {}).get('website_url'),
            'floorplan_url': (res.get('property') or {}).get('website_url'),
            'source_url': (res.get('property') or {}).get('website_url'),
            'website_url': (res.get('property') or {}).get('website_url'),
            'maps_url': (res.get('property') or {}).get('maps_url'),
            'extract_source': 'watch',
            'watch': True,
            'watch_reason': res.get('watch_reason'),
            'lat': (res.get('property') or {}).get('lat'),
            'lng': (res.get('property') or {}).get('lng'),
        }]

    ranked = rank_units(units, job['criteria'])
    cov['inventory_outcomes'].append(property_outcome(res, ranked))
    _merge_ranked(
        job,
        ranked,
        property_id=res.get('property_id'),
        complete=res.get('snapshot_complete', False),
    )
    if ranked:
        _push(job, {
            'type': 'matches',
            'looked': job['looked'],
            'total': job['total'],
            'matches': ranked,
            'hard_hits': cov['hard_hits'],
            'units_extracted': cov['units_extracted'],
            'from_cache': bool(res.get('from_cache')),
            'timed_out': bool(res.get('timed_out')),
        })
    else:
        _push(job, {
            'type': 'progress',
            'looked': job['looked'],
            'total': job['total'],
            'timed_out': bool(res.get('timed_out')),
            'name': (res.get('property') or {}).get('name'),
        })


def _record_unattempted(job, *, interrupted=()):
    outcomes = job['coverage']['inventory_outcomes']
    recorded = {outcome['property_id'] for outcome in outcomes}
    outcomes.extend(
        property_outcome({
            'property_id': prop['id'], 'property': prop,
            'inventory_state': 'interrupted' if prop['id'] in interrupted else 'not_attempted',
        }, [])
        for prop in job['props'] if prop['id'] not in recorded
    )


def _run_local_async(job: dict):
    criteria = job['criteria']
    props = job['props']
    watch_budget = max(1, min(3, len(props) // 25 or 1))  # sparse yellow

    async def runner():
        global _worker_client
        from .scrape_engine import scrape_property

        if _worker_client is None:
            _worker_client = await PropertyHTTPClient().__aenter__()

        job['status'] = 'running'
        _push(job, {'type': 'started', 'total': len(props)})

        # Small waves so cancel stays responsive; finishers update looked immediately.
        wave = 4
        interrupted = set()
        for i in range(0, len(props), wave):
            if job['cancel']:
                break
            batch = props[i:i + wave]
            _push(job, {
                'type': 'progress',
                'looked': job['looked'],
                'total': job['total'],
                'wave': i // wave + 1,
                'wave_size': len(batch),
                'scanning': [p.get('name') for p in batch],
            })

            def on_event(ev):
                if ev.get('type') == 'property_progress':
                    _push(job, {
                        'type': 'progress',
                        'looked': job['looked'],
                        'total': job['total'],
                        'waiting': True,
                        'scanning': [ev.get('name')],
                        'current_url': ev.get('url'),
                    })
                elif ev.get('type') == 'property_done':
                    _push(job, {
                        'type': 'property',
                        'property_id': ev.get('property_id'),
                        'name': ev.get('name'),
                        'units': ev.get('units'),
                        'watch': ev.get('watch'),
                        'timed_out': ev.get('timed_out'),
                        'from_cache': ev.get('from_cache'),
                        'current_url': ev.get('current_url'),
                        'inventory_state': ev.get('inventory_state'),
                        'retry_at': ev.get('retry_at'),
                        'verified_empty': ev.get('verified_empty'),
                        'looked': job['looked'],
                        'total': job['total'],
                    })

            tasks = {
                asyncio.create_task(scrape_property(p, criteria=criteria, on_event=on_event, http_client=_worker_client)): p
                for p in batch
            }
            pending = set(tasks)
            # Heartbeat while a sticky site holds the wave — UI must not look frozen.
            while pending:
                if job['cancel']:
                    interrupted.update(tasks[task]['id'] for task in pending)
                    for t in pending:
                        t.cancel()
                    await asyncio.gather(*pending, return_exceptions=True)
                    break
                done, pending = await asyncio.wait(
                    pending, timeout=8.0, return_when=asyncio.FIRST_COMPLETED,
                )
                if not done:
                    _push(job, {
                        'type': 'progress',
                        'looked': job['looked'],
                        'total': job['total'],
                        'waiting': True,
                        'scanning': [p.get('name') for p in batch],
                    })
                    continue
                for fut in done:
                    try:
                        res = fut.result()
                    except Exception as e:
                        res = {
                            'property_id': tasks[fut]['id'],
                            'property': tasks[fut],
                            'inventory_state': 'failed',
                            'units': [],
                            'specials': [],
                            'pages_attempted': 0,
                            'pages_readable': 0,
                            'fetch_errors': [{'url': '', 'error': f'{type(e).__name__}: {e}'[:240]}],
                            'watch': False,
                            'timed_out': False,
                            'from_cache': False,
                            'skipped_over_budget': False,
                        }
                    _ingest_property_result(job, res, watch_budget=watch_budget)

        job['status'] = 'cancelled' if job['cancel'] else 'done'
        _record_unattempted(job, interrupted=interrupted)
        _push(job, {
            'type': 'done',
            'status': job['status'],
            'looked': job['looked'],
            'total': job['total'],
            'matches': job['matches'],
            'coverage': job['coverage'],
        })

    try:
        asyncio.run_coroutine_threadsafe(runner(), _local_worker_loop()).result()
    except Exception as e:
        job['status'] = 'error'
        job['error'] = f'{type(e).__name__}: {e}'[:300]
        _record_unattempted(job)
        _push(job, {'type': 'error', 'error': job['error'], 'coverage': job['coverage']})


def _run_tinyfish_sync(job: dict):
    """Fallback: reuse batched sync scan for TinyFish backend."""
    criteria = job['criteria']
    props = job['props']
    job['status'] = 'running'
    _push(job, {'type': 'started', 'total': len(props)})
    offset = 0
    batch = 8
    while offset < len(props) and not job['cancel']:
        chunk = inventory_mod.scan_inventory(criteria, property_limit=min(batch, len(props) - offset), property_offset=offset)
        cov = chunk.get('coverage') or {}
        matches = chunk.get('matches') or []
        looked = (cov.get('property_offset') or 0) + (cov.get('properties_selected') or 0)
        job['looked'] = looked
        existing = {(m.get('property_id'), m.get('unit_number'), m.get('rent_min'), m.get('floorplan')): m for m in job['matches']}
        for m in matches:
            existing[(m.get('property_id'), m.get('unit_number'), m.get('rent_min'), m.get('floorplan'))] = m
        job['matches'] = sorted(existing.values(), key=lambda x: (-(x.get('score') or 0), x.get('rent_min') or 10**9))
        for field in ('pages_attempted', 'pages_readable', 'properties_with_specials'):
            job['coverage'][field] += cov.get(field, 0)
        job['coverage']['units_extracted'] = len(job['matches'])
        job['coverage']['hard_hits'] = sum(bool(unit.get('is_hard_hit')) for unit in job['matches'])
        job['coverage']['fetch_errors'].extend(cov.get('fetch_errors') or [])
        job['coverage']['inventory_outcomes'].extend(cov.get('inventory_outcomes') or [])
        _push(job, {
            'type': 'matches',
            'looked': job['looked'],
            'total': job['total'],
            'matches': matches,
            'hard_hits': job['coverage'].get('hard_hits'),
            'units_extracted': len(job['matches']),
        })
        if not cov.get('has_more') or cov.get('next_offset') is None:
            break
        offset = cov['next_offset']
    job['status'] = 'cancelled' if job['cancel'] else 'done'
    _record_unattempted(job)
    _push(job, {
        'type': 'done',
        'status': job['status'],
        'looked': job['looked'],
        'total': job['total'],
        'matches': job['matches'],
        'coverage': job['coverage'],
    })


def start_job_thread(job: dict):
    def target():
        try:
            if backend_name() == 'tinyfish':
                _run_tinyfish_sync(job)
            else:
                _run_local_async(job)
        except Exception as e:
            job['status'] = 'error'
            job['error'] = f'{type(e).__name__}: {e}'[:300]
            _record_unattempted(job)
            _push(job, {'type': 'error', 'error': job['error'], 'coverage': job['coverage']})

    t = threading.Thread(target=target, name=f'rexs-scan-{job["id"]}', daemon=True)
    t.start()
    job['thread'] = t
    return job
