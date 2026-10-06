import os
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .interpret import interpret
from .jev import JevProvider, ProviderError
from .models import InterpretInput, ScoreInput, SearchCriteria, SearchRequest
from .search import search_inventory, select_sites
from .scoring import score_candidate
from .registry import load_registry,property_queue

STATIC=Path(__file__).with_name('static')
app=FastAPI(title='REXS',version='0.1.0',docs_url=None,redoc_url=None)
app.add_middleware(TrustedHostMiddleware,allowed_hosts=['localhost','127.0.0.1','testserver'])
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
            if total > 50000:
                return JSONResponse({'detail':'These notes are too long. Please shorten them.'},status_code=413)
            chunks.append(chunk)
        request._body=b''.join(chunks)
    response=await call_next(request)
    response.headers['Cache-Control']='no-store'
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['Referrer-Policy']='no-referrer'
    response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
    return response


@app.get('/')
def home(): return FileResponse(STATIC/'index.html')


@app.get('/api/health')
def health():
    return {'app':'ok','jev_key_configured':bool(os.environ.get('TYPESAFE_API_KEY','').strip()),'jev_live_verified':False}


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


@app.post('/api/search')
def inventory_search(data: SearchRequest):
    return search_inventory(
        data.criteria, registry_or_error(), limit=data.limit,
        offset=data.offset, mode=data.mode,
    )


@app.post('/api/search/plan')
def inventory_search_plan(data: SearchRequest):
    sites, missing_website = select_sites(registry_or_error(), data.criteria)
    return {
        'sites_in_location': len(sites),
        'sites_without_website': missing_website,
        'sites_nearby_location': sum(
            (item.get('location_match') or {}).get('type') == 'nearby_edge'
            for item in sites
        ),
        'sites_address_aligned': sum(
            (item.get('location_match') or {}).get('type') == 'address_in_requested_area'
            for item in sites
        ),
        'mode': data.mode,
    }


@app.post('/api/score')
def score(data: ScoreInput):
    try: return score_candidate(data)
    except ValueError as e: raise HTTPException(422,str(e)) from None


app.mount('/static',StaticFiles(directory=STATIC),name='static')
