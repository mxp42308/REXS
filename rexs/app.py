import asyncio
import json
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Query
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .export_excel import matches_to_xlsx
from .interpret import interpret
from .inventory import inventory_ready, scan_inventory
from .jev import JevProvider, ProviderError
from .locations_align import nearby_labels
from .neighborhood_map import neighborhood_geojson
from .geocode import geocode_many
from .models import ExportXlsxInput, GeocodeInput, InterpretInput, ScanInventoryInput, ScanJobInput, ScoreInput, SearchCriteria
from .page_fetch import status as fetch_status
from .scan_jobs import cancel_job, create_job, get_job, start_job_thread
from .scoring import score_candidate
from .registry import load_registry, property_queue
from .tinyfish_client import TinyFishError

from .parking import router as parking_router

STATIC=Path(__file__).with_name('static')
app=FastAPI(title='REXS',version='0.1.0',docs_url=None,redoc_url=None)
app.include_router(parking_router)
app.state.provider=JevProvider()


@app.middleware('http')
async def guard(request: Request, call_next):
    if request.method=='POST':
        origin=request.headers.get('origin')
        if origin and origin.rstrip('/') != str(request.base_url).rstrip('/'):
            return JSONResponse({'detail':'This request must come from the REXS app.'},status_code=403)
        if request.headers.get('x-rexs-client') != 'brief-ui':
            return JSONResponse({'detail':'Missing application request header.'},status_code=403)
        if request.headers.get('content-type','').split(';')[0] != 'application/json':
            return JSONResponse({'detail':'Use application/json.'},status_code=415)
        # Bound actual bytes, not just an untrusted Content-Length header.
        total=0; chunks=[]
        async for chunk in request.stream():
            total+=len(chunk)
            # Interpret notes stay tightly bound; scan/export payloads may be larger.
            path = request.url.path or ''
            limit = 400000 if path.startswith('/api/scan-') or path.startswith('/api/export-') else 50000
            if total > limit:
                return JSONResponse({'detail':'Request body too large.'},status_code=413)
            chunks.append(chunk)
        request._body=b''.join(chunks)
    response=await call_next(request)
    response.headers['Cache-Control']='no-store'
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['Referrer-Policy']='no-referrer'
    response.headers['Content-Security-Policy']=(
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "connect-src 'self'; "
        "img-src 'self' data: https://tile.openstreetmap.org https://*.tile.openstreetmap.org https://*.basemaps.cartocdn.com; "
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
    )
    if request.url.path == '/static/parking.html':
        response.headers['Content-Security-Policy'] += "; frame-src https://www.spotangels.com"
    return response


@app.get('/')
def home(): return FileResponse(STATIC/'index.html')


@app.get('/api/health')
def health():
    fetch=fetch_status()
    return {
        'app':'ok',
        'jev_key_configured':bool(os.environ.get('TYPESAFE_API_KEY','').strip()),
        'jev_live_verified':False,
        'inventory_backend':fetch['backend'],
        'inventory_ready':fetch['ready'],
        'scraper_configured':fetch['local_ready'],
        'tinyfish_configured':fetch['tinyfish_ready'],
        'carto_configured':bool(os.environ.get('CARTO_API_KEY','').strip()),
    }


@app.get('/api/map-config')
def map_config():
    """Basemap settings for the UI. CARTO keys are designed for client tile URLs."""
    key=os.environ.get('CARTO_API_KEY','').strip()
    if key:
        return {
            'provider':'carto',
            'url':'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png?key=' + key,
            'attribution':'&copy; <a href="https://www.openstreetmap.org/copyright">OSM</a> &copy; <a href="https://carto.com/">CARTO</a>',
            'subdomains':'abcd',
            'maxZoom':19,
            'dark_css':False,
        }
    return {
        'provider':'osm',
        'url':'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
        'attribution':'&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
        'subdomains':None,
        'maxZoom':19,
        'dark_css':True,
    }


def registry_or_error():
    try: return load_registry()
    except (OSError,ValueError,KeyError):
        raise HTTPException(503,'The property registry is unavailable. Your search brief is still usable; reload the registry before researching properties.') from None


@app.get('/api/registry')
def registry_summary():
    r=registry_or_error()
    return {'source':r['source']['filename'],'imported_at':r['imported_at'],'report':r['report']}


@app.get('/api/properties')
def property_list(focus: list[str]=Query(default=[]),offset: int=Query(default=0,ge=0),limit: int=Query(default=12,ge=1,le=100)):
    if len(focus)>20 or any(len(x)>200 for x in focus):
        raise HTTPException(422,'Too many or overly long location labels.')
    return property_queue(registry_or_error(),focus,offset,limit)


@app.get('/api/location-options')
def location_options(focus: list[str]=Query(default=[])):
    if len(focus)>40 or any(len(x)>200 for x in focus):
        raise HTTPException(422,'Too many or overly long location labels.')
    # Touch registry so missing data surfaces the same way as other endpoints.
    registry_or_error()
    return nearby_labels(focus)


@app.get('/api/neighborhood-map')
def neighborhood_map_data():
    """GeoJSON polygons for the refine clickable neighborhood map (Chicago only)."""
    registry_or_error()
    return neighborhood_geojson()


@app.post('/api/interpret',response_model=SearchCriteria)
def parse_brief(data: InterpretInput):
    if len(data.blurb.strip()) < 10:
        raise HTTPException(422,'Please enter at least 10 characters of client notes.')
    try:
        return interpret(data.blurb,app.state.provider)
    except ProviderError as e:
        raise HTTPException(e.status,e.message) from None
    except ValueError as e:
        # Only candidate-boundary errors are user-facing. Do not expose SDK bodies.
        raise HTTPException(422,'Could not safely interpret these notes. Shorten or clarify them and retry.') from None


@app.post('/api/score')
def score(data: ScoreInput):
    try: return score_candidate(data)
    except ValueError as e: raise HTTPException(422,str(e)) from None


@app.post('/api/scan-inventory')
def scan(data: ScanInventoryInput):
    try:
        return scan_inventory(
            data.criteria,
            property_limit=data.property_limit,
            property_offset=data.property_offset,
        )
    except TinyFishError as e:
        raise HTTPException(e.status, e.message) from None
    except (OSError, ValueError, KeyError):
        raise HTTPException(503, 'Inventory scan could not run against the property registry. Retry after reloading the registry.') from None


@app.post('/api/scan-jobs')
def start_scan_job(data: ScanJobInput):
    try:
        job = create_job(data.criteria, property_limit=data.property_limit)
        start_job_thread(job)
        return {
            'job_id': job['id'],
            'total': job['total'],
            'status': job['status'],
            'stream_url': f"/api/scan-jobs/{job['id']}/events",
        }
    except TinyFishError as e:
        raise HTTPException(e.status, e.message) from None
    except (OSError, ValueError, KeyError):
        raise HTTPException(503, 'Inventory scan could not start.') from None


@app.get('/api/scan-jobs/{job_id}')
def scan_job_status(job_id: str):
    job = get_job(job_id)
    if not job:
        raise HTTPException(404, 'Scan job not found.')
    return {
        'job_id': job['id'],
        'status': job['status'],
        'looked': job['looked'],
        'total': job['total'],
        'matches': job['matches'],
        'coverage': job['coverage'],
        'error': job.get('error'),
    }


@app.post('/api/scan-jobs/{job_id}/cancel')
def scan_job_cancel(job_id: str):
    if not cancel_job(job_id):
        raise HTTPException(404, 'Scan job not found.')
    return {'ok': True}


@app.get('/api/scan-jobs/{job_id}/events')
async def scan_job_events(job_id: str, request: Request):
    job = get_job(job_id)
    if not job:
        raise HTTPException(404, 'Scan job not found.')

    queue: asyncio.Queue = asyncio.Queue(maxsize=200)
    job.setdefault('subscribers', []).append(queue)

    async def gen():
        # Replay recent events so late subscribers catch up.
        for ev in list(job.get('events') or [])[-50:]:
            yield f"data: {json.dumps(ev, default=str)}\n\n"
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=1.0)
                except asyncio.TimeoutError:
                    # Heartbeat keeps proxies from closing the stream.
                    yield ": ping\n\n"
                    if job['status'] in ('done', 'cancelled', 'error') and queue.empty():
                        # Final snapshot if we missed the done event
                        if not job.get('events') or job['events'][-1].get('type') != 'done':
                            yield f"data: {json.dumps({'type': 'done', 'status': job['status'], 'matches': job['matches'], 'looked': job['looked'], 'total': job['total'], 'coverage': job['coverage']}, default=str)}\n\n"
                        break
                    continue
                yield f"data: {json.dumps(ev, default=str)}\n\n"
                if ev.get('type') in ('done', 'error'):
                    break
        finally:
            subs = job.get('subscribers') or []
            if queue in subs:
                subs.remove(queue)

    return StreamingResponse(gen(), media_type='text/event-stream', headers={
        'Cache-Control': 'no-store',
        'X-Accel-Buffering': 'no',
        'Connection': 'keep-alive',
    })


@app.get('/api/scan-jobs/{job_id}/export.xlsx')
def scan_job_excel(job_id: str):
    job = get_job(job_id)
    if not job:
        raise HTTPException(404, 'Scan job not found.')
    payload = matches_to_xlsx(job.get('matches') or [])
    return Response(
        content=payload,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition': f'attachment; filename="rexs-{job_id}.xlsx"'},
    )


@app.post('/api/export-xlsx')
def export_xlsx(data: ExportXlsxInput):
    """Build a real .xlsx from a matches array."""
    if len(data.matches) > 2000:
        raise HTTPException(422, 'Too many rows to export.')
    payload = matches_to_xlsx(data.matches)
    return Response(
        content=payload,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition': 'attachment; filename="rexs-units.xlsx"'},
    )


@app.post('/api/geocode')
def geocode(data: GeocodeInput):
    addrs = [a.strip() for a in data.addresses if isinstance(a, str) and a.strip()]
    if len(addrs) > 40 or any(len(a) > 300 for a in addrs):
        raise HTTPException(422, 'Too many or overly long addresses.')
    try:
        return {'results': geocode_many(addrs)}
    except OSError:
        raise HTTPException(503, 'Geocoder unavailable.') from None


app.mount('/static',StaticFiles(directory=STATIC),name='static')

if os.environ.get("REXS_HOST"):
    from .hosted import protect
    protect(app, os.environ["REXS_HOST"], os.environ["REXS_PASSWORD"])
else:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])
